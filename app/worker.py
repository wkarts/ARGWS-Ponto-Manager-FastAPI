"""Optional read-only diagnostics companion. Never dials a Connector or dequeues device work."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import time

from .config import Config


def check_store(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("SELECT id FROM company LIMIT 1").fetchone()
        db.execute("SELECT created_at FROM job ORDER BY id DESC LIMIT 1").fetchone()


def main():
    marker=os.getenv("PONTO_WEB_WORKER_HEARTBEAT_FILE")
    config=Config.from_env()
    while True:
        try:
            check_store(config.database)
        except (OSError,sqlite3.Error):
            pass  # No fresh successful probe. Container health detects a stale/missing marker.
        else:
            if marker:
                Path(marker).touch(mode=0o600)
        time.sleep(30)


if __name__ == "__main__":
    main()
