import importlib.util
import os
from pathlib import Path
import sqlite3
import time

import pytest

probe_path = Path(__file__).resolve().parents[1]/"scripts/deploy/health.py"
spec = importlib.util.spec_from_file_location("ponto_health_probe", probe_path)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def test_worker_health_is_local_fresh_and_requires_readable_schema(tmp_path, monkeypatch):
    db = tmp_path/"fixture.sqlite"
    marker = tmp_path/"heartbeat"
    monkeypatch.setenv("PONTO_WEB_DATABASE", str(db))
    monkeypatch.setenv("PONTO_WEB_WORKER_HEARTBEAT_FILE", str(marker))
    with pytest.raises(FileNotFoundError):
        probe.check("worker")
    marker.touch()
    with pytest.raises(sqlite3.OperationalError):
        probe.check("worker")
    assert not db.exists()  # Probe não inicializa nem repara bancos.
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE company(id INTEGER)")
    probe.check("worker")
    old = time.time()-151
    os.utime(marker,(old,old))
    with pytest.raises(ValueError):
        probe.check("worker")
