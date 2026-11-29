"""Durable polling worker; the Rust Connector remains the REP transport."""
from contextlib import contextmanager
import os
from pathlib import Path
import ipaddress
import json
import time
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from .afd import LIMIT, InvalidAfd, persist
from .db import connect, initialize

LEASE = 120
MAX_ATTEMPTS = 3


class CollectionError(ValueError):
    pass


def download(config, device):
    url = urlsplit(config.connector_url)
    if not url.hostname or url.username or url.password or url.query or url.fragment or not config.connector_key:
        raise CollectionError("Conector não configurado no servidor")
    if url.scheme != "https":
        try:
            local = ipaddress.ip_address(url.hostname)
            private = local.is_loopback or any(local in ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
        except ValueError:
            private = False
        if url.scheme != "http" or not config.allow_local_http or not private:
            raise CollectionError("O Conector exige HTTPS; HTTP opcional apenas em IP privado explícito")
    nsr = device["last_nsr"]
    data = {"full": False, "nsr_start": nsr + 1} if nsr else {"full": True}
    try:
        with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client:
            with client.stream("POST", f"{config.connector_url.rstrip('/')}/api/devices/{device['connector_uuid']}/afd/download",
                               json=data, headers={"X-API-Key": config.connector_key}) as response:
                response.raise_for_status()
                document = bytearray()
                started = time.monotonic()
                for chunk in response.iter_bytes():
                    if len(document) + len(chunk) > 6 * LIMIT or time.monotonic() - started > 55:
                        raise CollectionError("Limite de tamanho ou tempo na resposta do Conector")
                    document.extend(chunk)
        envelope = json.loads(document)
        result = envelope.get("Ok") if isinstance(envelope, dict) else None
        if not isinstance(result, dict) or not isinstance(result.get("content"), str) or not isinstance(result.get("filename"), str):
            raise CollectionError("Conector não retornou um AFD válido")
        return result["filename"], result["content"].encode("utf-8")
    except (httpx.HTTPError, UnicodeError, json.JSONDecodeError) as exc:
        raise CollectionError("Falha ao acessar a API AFD do Conector") from exc


def enqueue(db, device_id, actor, now):
    db.execute("INSERT OR IGNORE INTO job(device_id,actor,status,available_at) VALUES (?,?,'pending',?)", (device_id, actor, now))
    return db.execute("SELECT id FROM job WHERE device_id=? AND status IN ('pending','running')", (device_id,)).fetchone()[0]


def claim(config, now):
    lease_id = uuid4().hex
    with connect(config.database) as db:
        db.execute("BEGIN IMMEDIATE")
        for device in db.execute("SELECT id FROM device WHERE interval_seconds>0 AND connector_uuid IS NOT NULL AND next_run<=? LIMIT 100", (now,)).fetchall():
            enqueue(db, device["id"], "scheduler", now)
            db.execute("UPDATE device SET next_run=?+interval_seconds WHERE id=?", (now, device["id"]))
        db.execute("""UPDATE job SET status=CASE WHEN attempts>=? THEN 'failed' ELSE 'pending' END,
                         error='Execução interrompida; concessão expirada',lease_id=NULL,lease_until=NULL
                      WHERE status='running' AND lease_until<=?""", (MAX_ATTEMPTS, now))
        job = db.execute("SELECT * FROM job WHERE status='pending' AND available_at<=? ORDER BY id LIMIT 1", (now,)).fetchone()
        if not job:
            return None
        db.execute("UPDATE job SET status='running',attempts=attempts+1,lease_id=?,lease_until=? WHERE id=?",
                   (lease_id, now + LEASE, job["id"]))
        device = db.execute("SELECT * FROM device WHERE id=?", (job["device_id"],)).fetchone()
    return job, device, lease_id


@contextmanager
def transport_lock(config, device):
    """An expired DB lease may not start overlapping physical requests on this host."""
    directory = config.database.parent / ".rep-locks"
    directory.mkdir(mode=0o700, exist_ok=True)
    # Device ID is local and immutable; UUID mappings are unique in this store.
    path = directory / f"dev-{int(device['id'])}.lock"
    with open(path, "a+b") as handle:
        if os.name == "nt":
            import msvcrt
            if not path.stat().st_size:
                handle.write(b"0"); handle.flush()
            handle.seek(0)
            lock = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            unlock = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            lock = lambda: fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            unlock = lambda: fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        try:
            lock()
        except (BlockingIOError, PermissionError):
            yield False
            return
        try:
            yield True
        finally:
            unlock()


def run_once(config, fetch=download, clock=time.time):
    work = claim(config, int(clock()))
    if work is None:
        return False
    job, device, lease_id = work
    try:
        with transport_lock(config, device) as acquired:
            if not acquired:
                with connect(config.database) as db:
                    db.execute("""UPDATE job SET status='pending',attempts=attempts-1,available_at=?,lease_id=NULL,lease_until=NULL
                                  WHERE id=? AND status='running' AND lease_id=?""", (int(clock())+15,job["id"],lease_id))
                return True
            filename, data = fetch(config, device)
            with connect(config.database) as db:
                db.execute("BEGIN IMMEDIATE")
                valid = db.execute("SELECT 1 FROM job WHERE id=? AND status='running' AND lease_id=? AND lease_until>?",
                                   (job["id"], lease_id, int(clock()))).fetchone()
                if not valid:
                    return True
                result = persist(db, device, filename, data, job["actor"], advance=True) if data.strip() else {}
                notice = None if result.get("marks_found") else "Nenhuma marcação encontrada no intervalo"
                db.execute("UPDATE job SET status='done',afd_id=?,notice=?,lease_id=NULL,lease_until=NULL,error=NULL WHERE id=?",
                           (result.get("afd_id"), notice, job["id"]))
    except (InvalidAfd, CollectionError, OSError) as exc:
        error = str(exc) if isinstance(exc, (InvalidAfd, CollectionError)) else "Falha no transporte"
        attempts = job["attempts"] + 1
        retry = attempts < MAX_ATTEMPTS and not isinstance(exc, InvalidAfd)
        with connect(config.database) as db:
            db.execute("""UPDATE job SET status=?,error=?,available_at=?,lease_id=NULL,lease_until=NULL
                          WHERE id=? AND status='running' AND lease_id=?""",
                       ("pending" if retry else "failed", error, int(clock()) + 15 * 2 ** (attempts-1), job["id"], lease_id))
    return True


def main():
    from .config import Config
    config = Config.from_env()
    initialize(config.database)
    marker = os.getenv("PONTO_WEB_WORKER_HEARTBEAT_FILE")
    while True:
        worked = run_once(config)
        if marker:
            Path(marker).touch(mode=0o600)
        if not worked:
            time.sleep(4)


if __name__ == "__main__":
    main()
