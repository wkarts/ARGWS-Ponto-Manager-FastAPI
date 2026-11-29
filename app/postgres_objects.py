"""Copy and verify only objects referenced by PostgreSQL; never overwrite or delete."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

import psycopg

from .config import Config
from .postgres import PostgresTarget, connect

_SQL = """
SELECT d.company_id, 'afd', a.sha256, a.object_key, a.object_size FROM afd a
JOIN device d ON d.id=a.device_id WHERE a.object_key IS NOT NULL
UNION
SELECT e.company_id, 'allowance', f.sha256, f.object_key, f.object_size FROM allowance_evidence f
JOIN daily_allowance a ON a.id=f.allowance_id JOIN employee e ON e.id=a.employee_id WHERE f.object_key IS NOT NULL
UNION
SELECT company_id, 'report', sha256, object_key, size FROM generated_report WHERE object_key IS NOT NULL
ORDER BY 1,2,3
"""


def _refs(target):
    if not isinstance(target, PostgresTarget) or not target.objects:
        raise ValueError("Esta operação exige PostgreSQL e MinIO configurados.")
    target.objects.check()
    with connect(target, readonly=True) as db:
        records = [dict(zip(("company_id","kind","sha256","key","size"), row))
                   for row in db.execute(_SQL)]
        return records


def _hidden_name(key):
    return sha256(key.encode("utf-8")).hexdigest()


def _write(path, raw):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _read_local(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("Arquivo de cópia inválido.")
        return source.read(limit)


def backup_objects(target, directory):
    records = _refs(target)
    directory.mkdir(mode=0o700)  # Existing output is refused.
    blobs = directory / "objetos"
    blobs.mkdir(mode=0o700)
    for r in records:
        raw = target.objects.get(r["company_id"], r["kind"], r["sha256"], r["key"], r["size"])
        _write(blobs / _hidden_name(r["key"]), raw)
    raw = json.dumps({"version":1, "objects":records}, sort_keys=True, separators=(",",":")).encode("utf-8")
    _write(directory / "manifesto.json", raw)  # Final marker; no manifest on a partial export.
    return {"files":len(records), "manifest_sha256":sha256(raw).hexdigest()}


def restore_objects(target, directory, expected_sha256):
    if re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None:
        raise ValueError("SHA-256 do manifesto inválido.")
    blobs = directory / "objetos"
    if directory.is_symlink() or not blobs.is_dir() or blobs.is_symlink():
        raise ValueError("Diretório de cópia inválido.")
    manifest = _read_local(directory / "manifesto.json", 32 * 1024 * 1024 + 1)
    if len(manifest) > 32 * 1024 * 1024 or sha256(manifest).hexdigest() != expected_sha256:
        raise ValueError("SHA-256 do manifesto divergente ou arquivo excede o limite.")
    records = _refs(target)
    if json.loads(manifest) != {"version":1,"objects":records}:
        raise ValueError("O inventário da cópia não corresponde ao PostgreSQL restaurado.")
    def verified(record):
        if record["key"] != target.objects.key(record["company_id"], record["kind"], record["sha256"]):
            raise ValueError("Escopo do objeto inválido.")
        size = record["size"]
        if not 0 < size <= 32 * 1024 * 1024:
            raise ValueError("Tamanho de objeto inválido.")
        data = _read_local(blobs / _hidden_name(record["key"]), size + 1)
        if len(data) != size or sha256(data).hexdigest() != record["sha256"]:
            raise ValueError("Objeto local com bytes divergentes.")
        return data
    # Validate the entire inventory before writing; replay is safe if a connection fails mid-restore.
    for item in records:
        verified(item)
    for item in records:
        target.objects.put(item["company_id"], item["kind"], item["sha256"], verified(item))
    return {"files":len(records), "manifest_sha256":expected_sha256}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cli = parser.add_subparsers(dest="command", required=True)
    cli.add_parser("export").add_argument("directory", type=Path)
    restore = cli.add_parser("restore")
    restore.add_argument("directory", type=Path)
    restore.add_argument("--expect-sha256", required=True)
    args = parser.parse_args()
    try:
        target = Config.from_env().database
        result = (backup_objects(target, args.directory) if args.command == "export"
                  else restore_objects(target, args.directory, args.expect_sha256))
        print(json.dumps(result))
    except (OSError, RuntimeError, ValueError, sqlite3.Error, psycopg.Error) as exc:
        message = str(exc) if type(exc) is ValueError else "Falha ao verificar ou transferir arquivo da cópia."
        parser.exit(1, message + "\n")


if __name__ == "__main__":
    main()
