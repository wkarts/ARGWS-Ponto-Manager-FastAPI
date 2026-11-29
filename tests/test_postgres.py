"""Integration against a real PostgreSQL server, in a fresh schema per case."""
import os
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest
from fastapi.testclient import TestClient

from app.auth import hash_password
from app.config import Config
from app.db import connect, initialize
from app.establishments import headquarters_id, issue_receiver_token
from app.main import create_app
from app.postgres import PostgresTarget
from app.worker import check_store
from test_web import PASS, UUID, line, upload, request, delivery, push


@pytest.fixture
def pg():
    dsn = os.getenv("PM_PG_TEST_DSN")
    if not dsn:
        pytest.skip("Forneça PM_PG_TEST_DSN de um PostgreSQL descartável")
    name = "ponto_test_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        config = Config(PostgresTarget(make_conninfo(dsn, options=f"-csearch_path={name}")))
        try:
            yield config
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))


def test_configuration_requires_postgresql_without_exposing_dsn(monkeypatch, tmp_path):
    monkeypatch.setenv("PONTO_WEB_REQUIRE_POSTGRES", "1")
    monkeypatch.delenv("PONTO_WEB_POSTGRES_DSN", raising=False)
    monkeypatch.delenv("PONTO_WEB_POSTGRES_DSN_FILE", raising=False)
    with pytest.raises(ValueError, match="PostgreSQL obrigatório"):
        Config.from_env()
    path = tmp_path / "secret"
    path.write_text("postgresql://ponto:nao-exiba@postgres/ponto\n")
    monkeypatch.setenv("PONTO_WEB_POSTGRES_DSN_FILE", str(path))
    assert isinstance(Config.from_env().database, PostgresTarget)
    assert "nao-exiba" not in repr(Config.from_env())
    monkeypatch.setenv("PONTO_WEB_POSTGRES_DSN", "postgresql://outro@postgres/ponto")
    with pytest.raises(ValueError, match="uma origem"):
        Config.from_env()


def test_boot_worker_original_afd_and_tenant_isolation(pg):
    with TestClient(create_app(pg), base_url="https://testserver") as client:
        assert client.get("/health/live").status_code == 200
        check_store(pg.database)
        with connect(pg.database) as db:
            a = db.execute("INSERT INTO company(name) VALUES (?)", ("Teste",)).lastrowid
            b = db.execute("INSERT INTO company(name) VALUES (?)", ("Isolada",)).lastrowid
            row = db.execute("SELECT current_setting('server_version_num')").fetchone()
            assert int(row[0]) >= 170000
            db.execute("INSERT INTO account(username,password_hash,administrator) VALUES (?,?,?)",
                       ("write", hash_password(PASS), 0))
            db.execute("INSERT INTO membership VALUES (?,?,?)", ("write",a,"operator"))
            sid = headquarters_id(db,a)
            db.execute("INSERT INTO establishment_grant VALUES (?,?,?)",("write",sid,"operator"))
            first = db.execute("INSERT INTO device(company_id,name,connector_uuid,timezone) VALUES (?,?,?,?)",
                               (a,"REP 1",UUID,"America/Bahia")).lastrowid
            second = db.execute("INSERT INTO device(company_id,name,timezone) VALUES (?,?,?)",
                                (b,"REP 2","America/Bahia")).lastrowid
            token = issue_receiver_token(db,sid)[0]
        assert request(client,"GET","/companies").json()["companies"][0]["id"] == a
        raw = line(1).encode()
        original = upload(client, raw, device=first)
        assert original.status_code == 201, original.text
        ident = original.json()["afd_id"]
        assert upload(client,raw,device=first).json()["afd_id"] == ident
        assert upload(client,raw,device=second).status_code == 404
        assert request(client,"GET",f"/devices/{first}/afd/{ident}").content == raw
        assert request(client,"GET",f"/devices/{first}/marks?day=2026-11-29").json()[0]["nsr"] == 1
        received = push(client, token, delivery((line(1) + line(2)).encode()))
        assert received.status_code in {200, 201}, received.text
    initialize(pg.database)
    with connect(pg.database, readonly=True) as db:
        assert db.execute("SELECT count(*) FROM afd").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM ponto_schema_migration").fetchone()[0] >= 2


def test_migrations_scope_guard(pg):
    import sqlite3
    initialize(pg.database)
    with connect(pg.database) as db:
        a = db.execute("INSERT INTO company(name) VALUES (?)", ("A",)).lastrowid
        b = db.execute("INSERT INTO company(name) VALUES (?)", ("B",)).lastrowid
        sid = headquarters_id(db,a)
    with pytest.raises(sqlite3.IntegrityError), connect(pg.database) as db:
        db.execute("INSERT INTO device(company_id,establishment_id,name,timezone) VALUES (?,?,?,?)",
                   (b,sid,"Negado","America/Bahia"))
    with connect(pg.database, readonly=True) as db:
        assert db.execute("SELECT count(*) FROM device").fetchone()[0] == 0


def test_snapshot_migrates_content_and_sequence_without_sqlite_as_destination(pg, tmp_path):
    from hashlib import file_digest
    from app.postgres_admin import import_sqlite

    path = tmp_path / "source.sqlite"
    legacy = Config(path)
    raw = line(1).encode()
    with TestClient(create_app(legacy), base_url="https://testserver") as client:
        with connect(path) as db:
            a = db.execute("INSERT INTO company(name) VALUES ('Matriz antiga')").lastrowid
            db.execute("INSERT INTO account(username,password_hash,administrator) VALUES (?,?,?)",
                       ("write", hash_password(PASS), 0))
            db.execute("INSERT INTO membership VALUES (?,?,?)", ("write",a,"operator"))
            sid = headquarters_id(db,a)
            db.execute("INSERT INTO establishment_grant VALUES (?,?,?)",("write",sid,"operator"))
            first = db.execute("INSERT INTO device(company_id,name,connector_uuid,timezone) VALUES (?,?,?,?)",
                               (a,"REP 1",UUID,"America/Bahia")).lastrowid
            token = issue_receiver_token(db,sid)[0]
        result = upload(client, raw, device=first)
        assert result.status_code == 201, result.text
        ident = result.json()["afd_id"]
        pushed = push(client, token, delivery((line(1)+line(2)).encode()))
        assert pushed.status_code in {200, 201}, pushed.text
    with path.open("rb") as src:
        digest = file_digest(src, "sha256").hexdigest()
    with pytest.raises(ValueError, match="Hash divergente"):
        import_sqlite(path, "0" * 64, pg.database)
    counts = import_sqlite(path, digest, pg.database)
    assert counts["afd"] == 2
    assert counts["connector_push_delivery"] == counts["connector_command_delivery_ordinal"] == 1
    with path.open("rb") as src:
        assert file_digest(src, "sha256").hexdigest() == digest
    with TestClient(create_app(pg), base_url="https://testserver") as client:
        assert request(client,"GET",f"/devices/{first}/afd/{ident}").content == raw
        assert request(client,"GET","/companies").json()["companies"][0]["id"] == a
        with connect(pg.database) as db:
            b = db.execute("INSERT INTO company(name) VALUES ('Nova')").lastrowid
            assert b > a
            assert headquarters_id(db,b) != sid
    with pytest.raises(ValueError, match="sem dados"):
        import_sqlite(path, digest, pg.database)
