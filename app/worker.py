"""Optional read-only diagnostics companion. Never dials a Connector or dequeues device work."""
import os
from pathlib import Path
import sqlite3
import time

from .config import Config
from .db import connect
from .object_store import ObjectUnavailable


def check_store(path):
    with connect(path, readonly=True) as db:
        db.execute("SELECT id FROM company LIMIT 1").fetchone()
        db.execute("SELECT created_at FROM job ORDER BY id DESC LIMIT 1").fetchone()
    objects = getattr(path, "objects", None)
    if objects:
        objects.check()


def main():
    marker=os.getenv("PONTO_WEB_WORKER_HEARTBEAT_FILE")
    config=Config.from_env()
    while True:
        try:
            check_store(config.database)
        except (OSError,sqlite3.Error,ObjectUnavailable):
            pass  # No fresh successful probe. Container health detects a stale/missing marker.
        else:
            if marker:
                Path(marker).touch(mode=0o600)
        time.sleep(30)


if __name__ == "__main__":
    main()
