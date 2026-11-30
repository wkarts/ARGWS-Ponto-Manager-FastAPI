import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import postgres


SCHEMA = """
CREATE TABLE IF NOT EXISTS company (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS account (
 username TEXT PRIMARY KEY, password_hash TEXT NOT NULL, administrator INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS membership (
 username TEXT NOT NULL REFERENCES account(username), company_id INTEGER NOT NULL REFERENCES company(id),
 role TEXT NOT NULL CHECK(role IN ('operator','viewer')), PRIMARY KEY(username, company_id)
);
CREATE TABLE IF NOT EXISTS device (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES company(id), name TEXT NOT NULL,
 connector_uuid TEXT UNIQUE, timezone TEXT NOT NULL, last_nsr INTEGER NOT NULL DEFAULT 0,
 interval_seconds INTEGER NOT NULL DEFAULT 0, next_run INTEGER NOT NULL DEFAULT 0,
 UNIQUE(company_id, name)
);
CREATE TABLE IF NOT EXISTS afd (
 id INTEGER PRIMARY KEY, device_id INTEGER NOT NULL REFERENCES device(id), sha256 TEXT NOT NULL,
 filename TEXT NOT NULL, original BLOB NOT NULL, origin TEXT NOT NULL, actor TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(device_id,sha256)
);
CREATE TABLE IF NOT EXISTS afd_receipt (
 afd_id INTEGER NOT NULL REFERENCES afd(id), origin TEXT NOT NULL CHECK(origin IN ('upload','connector')),
 actor TEXT NOT NULL, filename TEXT NOT NULL, received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(afd_id,origin));
INSERT OR IGNORE INTO afd_receipt(afd_id,origin,actor,filename,received_at)
 SELECT id,origin,actor,filename,created_at FROM afd;
CREATE TABLE IF NOT EXISTS register_record (
 device_id INTEGER NOT NULL REFERENCES device(id), nsr INTEGER NOT NULL, content_sha256 TEXT NOT NULL,
 PRIMARY KEY(device_id,nsr)
);
CREATE TABLE IF NOT EXISTS mark (
 device_id INTEGER NOT NULL REFERENCES device(id), nsr INTEGER NOT NULL, afd_id INTEGER NOT NULL REFERENCES afd(id),
 worker TEXT NOT NULL, occurred_at TEXT NOT NULL, local_day TEXT NOT NULL, raw_line BLOB NOT NULL,
 PRIMARY KEY(device_id,nsr)
);
CREATE INDEX IF NOT EXISTS mark_device_day ON mark(device_id,local_day,nsr);
CREATE TABLE IF NOT EXISTS review (
 id INTEGER PRIMARY KEY, device_id INTEGER NOT NULL, nsr INTEGER NOT NULL, decision TEXT NOT NULL,
 reason TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(device_id,nsr) REFERENCES mark(device_id,nsr)
);
CREATE TABLE IF NOT EXISTS job (
 id INTEGER PRIMARY KEY, device_id INTEGER NOT NULL REFERENCES device(id), actor TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','running','done','failed')), attempts INTEGER NOT NULL DEFAULT 0,
 available_at INTEGER NOT NULL, lease_until INTEGER, lease_id TEXT, error TEXT,
 afd_id INTEGER REFERENCES afd(id), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS job_open_device ON job(device_id) WHERE status IN ('pending','running');
CREATE INDEX IF NOT EXISTS job_ready ON job(status,available_at,id);
"""


@contextmanager
def connect(path: Path | postgres.PostgresTarget, *, readonly=False):
    if isinstance(path, postgres.PostgresTarget):
        with postgres.connect(path, readonly=readonly) as connection:
            yield connection
        return
    if readonly:
        path = path.resolve().as_uri() + "?mode=ro"

    connection = sqlite3.connect(path, timeout=5, uri=readonly)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize(path: Path | postgres.PostgresTarget):
    if isinstance(path, postgres.PostgresTarget):
        postgres.initialize(path)
        return
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with connect(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        from .web_session import SCHEMA as WEB_SESSION_SCHEMA
        db.executescript(WEB_SESSION_SCHEMA)
        from .timecard import TIME_SCHEMA
        db.executescript(TIME_SCHEMA)
        from .allowances import SCHEMA as ALLOWANCE_SCHEMA
        db.executescript(ALLOWANCE_SCHEMA)
        from .rep_export import REP_SCHEMA
        db.executescript(REP_SCHEMA)
        from .organization import SCHEMA as ORG_SCHEMA
        db.executescript(ORG_SCHEMA)
        from .manual import MANUAL_SCHEMA
        db.executescript(MANUAL_SCHEMA)
        from .punch_grid import SCHEMA as GRID_SCHEMA
        db.executescript(GRID_SCHEMA)
        from .admin import SCHEMA as ADMIN_SCHEMA
        db.executescript(ADMIN_SCHEMA)
        from .operational_permissions import SCHEMA as OPERATIONAL_SCHEMA
        db.executescript(OPERATIONAL_SCHEMA)
        from .timebank import BANK_SCHEMA
        db.executescript(BANK_SCHEMA)
        from .bank_batch import SCHEMA as BATCH_SCHEMA
        db.executescript(BATCH_SCHEMA)
        from .report_archive import SCHEMA as REPORT_ARCHIVE_SCHEMA
        db.executescript(REPORT_ARCHIVE_SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        if "notice" not in {r[1] for r in db.execute("PRAGMA table_info(job)")}:
            db.execute("ALTER TABLE job ADD COLUMN notice TEXT")
        from . import establishments
        establishments.initialize(db)
        from .push_receiver import SCHEMA as PUSH_SCHEMA
        db.executescript(PUSH_SCHEMA)
        from .push_commands import SCHEMA as COMMAND_SCHEMA
        db.executescript(COMMAND_SCHEMA)
        from .bridge_rep import SCHEMA as BRIDGE_SCHEMA
        db.executescript(BRIDGE_SCHEMA)
        from .company_bridge import SCHEMA as COMPANY_BRIDGE_SCHEMA
        db.executescript(COMPANY_BRIDGE_SCHEMA)
