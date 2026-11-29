"""Standalone probes: never collect from a device, change the DB or expose credentials."""
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.request import ProxyHandler, build_opener


def check(service):
    if service == "worker":
        # Private to this container, refreshed only when the read-only database probe succeeds.
        age = time.time() - Path(os.environ["PONTO_WEB_WORKER_HEARTBEAT_FILE"]).stat().st_mtime
        if not 0 <= age <= 150:
            raise ValueError("diagnóstico passivo sem leitura recente")
    elif service == "web":
        client = build_opener(ProxyHandler({}))
        with client.open("http://127.0.0.1:8000/health/live", timeout=3) as response:
            if json.load(response).get("status") != "ok":
                raise ValueError("liveness indisponível")
        if not Path("app/static/index.html").is_file():
            raise ValueError("frontend ausente")
    else:
        raise ValueError("serviço inválido")
    db = Path(os.environ["PONTO_WEB_DATABASE"])
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as connection:
        connection.execute("SELECT id FROM company LIMIT 1").fetchone()


if __name__ == "__main__":
    try:
        check(sys.argv[1])
    except (ValueError, OSError, sqlite3.Error, KeyError) as error:
        sys.exit(f"health: {type(error).__name__}")
