"""Controlled, host-side, digest-only cutover for an enrolled homolog stack."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import signal
import sqlite3
import subprocess
import sys
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener


PIN = re.compile(
    r"ghcr\.io/wkarts/argws-ponto-manager-fastapi(?:-homolog)?@sha256:[0-9a-f]{64}\Z"
)
DB = "ponto-web.sqlite3"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def checked_pin(value):
    if not isinstance(value, str) or not PIN.fullmatch(value):
        raise ValueError("Use um digest homolog permitido, nunca uma tag.")
    return value


def gate(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("A sonda de manutenção deve usar HTTPS configurado pelo administrador.")
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(url, timeout=10):
            pass
    except HTTPError as error:
        with error:
            if (error.code == 503 and error.headers is not None
                    and error.headers.get("X-Ponto-Rollout-Maintenance") == "homologacao"):
                return
        raise RuntimeError("O proxy não comprovou a janela de manutenção habilitada.") from None
    raise RuntimeError("O proxy não comprovou a janela de manutenção habilitada.")


def atomic_json(path, data):
    fd, raw = tempfile.mkstemp(prefix="state-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as file:
            json.dump(data, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(raw, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(raw).unlink(missing_ok=True)


def schema(path):
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("pragma trusted_schema=off")
        rows = db.execute("select type,name,sql from sqlite_master order by type,name").fetchall()
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


class Host:
    def __init__(self, root, config, run=subprocess.run, probe=gate):
        self.root = root.resolve(strict=True)
        self.run = run
        self.probe = probe
        self.config = config
        self.active = self.root / "active.json"
        self.pending = self.root / "pending.json"
        self.volumes = (self.root / "volumes").resolve(strict=True)
        self.compose = self.root / "compose.image.yaml"
        self.secrets = (self.root / "secrets").resolve(strict=True)
        self.project = config["project"]
        if not re.fullmatch(r"ponto-homolog-[a-z0-9_-]+", self.project):
            raise ValueError("Projeto Compose reservado para homologação.")
        self.port = int(config["port"])
        if not 1024 <= self.port <= 65535:
            raise ValueError("Porta local inválida.")

    def command(self, args, env=None, capture=False):
        result = self.run(args, env=env, check=True, timeout=180, text=True,
                          stdout=subprocess.PIPE if capture else None)
        return result.stdout.strip() if capture else None

    def data(self, record):
        volume = record["volume"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", volume):
            raise ValueError("Nome de volume inválido.")
        folder = self.volumes / volume
        if not folder.is_dir() or folder.is_symlink() or not (folder / DB).is_file() or (folder / DB).is_symlink():
            raise ValueError("Volume SQLite enrolado não encontrado.")
        return folder

    def compose_call(self, record, *args, capture=False):
        repo, digest = checked_pin(record["pin"]).split("@sha256:")
        env = {**os.environ, "COMPOSE_PROFILES": "",
               "PONTO_WEB_IMAGE_REPO": repo, "PONTO_WEB_IMAGE_SHA256": digest,
               "PONTO_WEB_PORT": str(self.port), "PONTO_WEB_DATA_DIR": str(self.data(record)),
               "PONTO_WEB_SECRETS_DIR": str(self.secrets), "PONTO_WEB_BOOTSTRAP_TOKEN": "",
               "PONTO_WEB_BOOTSTRAP_TOKEN_FILE": "", "PONTO_WEB_BOOTSTRAP_ORIGIN": "",
               "PONTO_WEB_PROXY_IPS": self.config["proxy_peer"]}
        return self.command(["docker", "compose", "--env-file", "/dev/null", "-p", self.project,
                             "-f", str(self.compose), "--profile", "worker", *args], env=env, capture=capture)

    def verify_active(self, record):
        running = self.compose_call(record, "ps", "--services", "--status", "running", capture=True)
        if running.splitlines() != ["web"]:
            raise RuntimeError("A stack deve ter apenas o web ativo; pare o worker antes da janela.")
        current = self.compose_call(record, "ps", "-q", "web", capture=True)
        actual, = json.loads(self.command(["docker", "inspect", current], capture=True))
        mounts = [mount["Source"] for mount in actual["Mounts"] if mount["Destination"] == "/data"]
        if actual["Config"]["Image"] != record["pin"] or mounts != [str(self.data(record))]:
            raise RuntimeError("O contêiner real diverge do digest ou volume registrado; interrompido.")

    def boot(self, record):
        self.compose_call(record, "up", "-d", "--no-build", "--pull", "never", "--wait",
                          "--wait-timeout", "80", "web")
        self.verify_active(record)
        self.compose_call(record, "exec", "-T", "web", "python", "/usr/local/bin/ponto-health", "web")

    def backup(self, old, target):
        source = self.data(old)
        # The old service is stopped before this read-only snapshot.
        self.command(["docker", "run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL",
                      "--security-opt", "no-new-privileges", "--user", "10001:10001",
                      "--mount", f"type=bind,src={source},dst=/data,readonly",
                      "--mount", f"type=bind,src={target},dst=/next", old["pin"],
                      "python", "-m", "app.backup", "create", f"/data/{DB}", f"/next/{DB}"])

    def pull_candidate(self, pin):
        self.command(["docker", "pull", pin])
        image, = json.loads(self.command(["docker", "image", "inspect", pin], capture=True))
        labels = image.get("Config", {}).get("Labels") or {}
        source = (labels.get("org.opencontainers.image.source") or "").lower()
        version = labels.get("org.opencontainers.image.version") or ""
        if (source != "https://github.com/wkarts/argws-ponto-manager-fastapi"
                or not re.fullmatch(r"(?:[0-9]+\.[0-9]+\.[0-9]+-dev\.[0-9]+\.g[0-9a-f]{12}|pr-1-[a-f0-9]{40})", version)):
            raise RuntimeError("Somente imagens candidatas ou pré-release deste repositório entram na homologação.")

    def apply(self, action, expected, requested):
        current = json.loads(self.active.read_text())
        old = current["active"]
        if checked_pin(old["pin"]) != checked_pin(expected):
            raise RuntimeError("Digest ativo mudou; revise o destino e reautorize a operação.")
        target_pin = checked_pin(requested)
        if old["pin"] == target_pin:
            raise RuntimeError("O digest solicitado já está ativo.")
        self.probe(self.config["maintenance_url"])
        self.verify_active(old)
        self.pull_candidate(target_pin)
        # Forced SSH user and app UID 10001 are intentionally the same mapped account.
        path = Path(tempfile.mkdtemp(prefix="rollback-" if action == "rollback" else "rollout-", dir=self.volumes))
        if os.geteuid() == 0:
            os.chown(path, 10001, 10001)  # Rootful console/runner; SSH normally runs with the mapped UID.
        next_state = {"pin": target_pin, "volume": path.name}
        atomic_json(self.pending, {"from": old, "candidate": next_state})
        try:
            self.compose_call(old, "stop", "web")
            self.backup(old, path)
            baseline = schema(path / DB)
            if action == "rollback":
                previous = current.get("previous")
                if not previous or previous["pin"] != target_pin or schema(self.data(previous) / DB) != baseline:
                    raise RuntimeError("Rollback automático bloqueado: digest anterior ou schema incompatível.")
            self.boot(next_state)
            if action == "rollback" and schema(path / DB) != baseline:
                raise RuntimeError("Imagem anterior mudou o schema da cópia; rollback bloqueado.")
            self.probe(self.config["maintenance_url"])
            atomic_json(self.active, {"active": next_state, "previous": old})
            print(json.dumps({"result": action, "active": target_pin, "previous": old["pin"],
                              "traffic": "maintenance remains enabled"}))
        finally:
            # An interruption can happen just after atomic replacement or during fsync.
            # Durable observed state, not a flag in memory, decides which container stays.
            observed = json.loads(self.active.read_text())["active"]
            if observed == old:
                print("Mudança não confirmada; religando imagem e volume anteriores.", file=sys.stderr)
                self.boot(old)
            elif observed != next_state:
                raise RuntimeError("Recibo ativo inconclusivo; mantenha a janela e confira pending.json.")
            self.pending.unlink(missing_ok=True)

    def execute(self, action, expected, requested):
        if action not in {"deploy", "rollback"}:
            raise ValueError("Operação não permitida.")
        with (self.root / "rollout.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if self.pending.exists():
                raise RuntimeError("Transação anterior incompleta; use o runbook antes de retomar.")
            return self.apply(action, expected, requested)


def main():
    # For a forced-command key, only three literal SSH_ORIGINAL_COMMAND tokens are accepted.
    # Config, compose and destination paths never come from SSH input.
    root = Path(os.getenv("PONTO_ROLLOUT_ROOT", "/opt/ponto-homolog-rollout"))
    args = shlex.split(os.environ["SSH_ORIGINAL_COMMAND"]) if "SSH_ORIGINAL_COMMAND" in os.environ else sys.argv[1:]
    if len(args) != 3:
        raise ValueError("Use: deploy|rollback DIGEST_ATIVO DIGEST_DESTINO")
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(InterruptedError("Operação interrompida.")))
    Host(root, json.loads((root / "config.json").read_text())).execute(*args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f"Homologação: {error}", file=sys.stderr)
        sys.exit(2)
