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
    from test_company_bridge import admin, send

    path = tmp_path / "source.sqlite"
    legacy = Config(path)
    raw = line(1).encode()
    local_identity = str(uuid4())
    legacy_company_delivery = delivery(line(3).encode())
    with TestClient(create_app(legacy), base_url="https://testserver") as client:
        with connect(path) as db:
            a = db.execute("INSERT INTO company(name) VALUES ('Matriz antiga')").lastrowid
            db.execute("INSERT INTO account(username,password_hash,administrator) VALUES (?,?,?)",
                       ("write", hash_password(PASS), 1))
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
        inventory = request(client, "PUT", f"/admin/devices/{first}/connector-identity",
                            json={"company_id":a,"establishment_id":sid,"connector_device_id":local_identity})
        assert inventory.status_code == 200, inventory.text
        bridge_token = admin(client, a, "/token").json()["token"]
        bridge_catalog = send(client, "/reps", bridge_token).json()
        assert bridge_catalog["reps"][0]["connector_device_id"] == local_identity
        accepted = send(client, "/afd", bridge_token, legacy_company_delivery)
        assert accepted.status_code == 201, accepted.text
    with path.open("rb") as src:
        digest = file_digest(src, "sha256").hexdigest()
    with pytest.raises(ValueError, match="Hash divergente"):
        import_sqlite(path, "0" * 64, pg.database)
    counts = import_sqlite(path, digest, pg.database)
    assert counts["afd"] == 3
    assert counts["connector_push_delivery"] == counts["connector_command_delivery_ordinal"] == 2
    assert all(counts[name] == 1 for name in (
        "company_bridge_identity", "company_bridge_receiver",
        "company_bridge_delivery", "connector_device_identity",
    ))
    with path.open("rb") as src:
        assert file_digest(src, "sha256").hexdigest() == digest
    with TestClient(create_app(pg), base_url="https://testserver") as client:
        assert request(client,"GET",f"/devices/{first}/afd/{ident}").content == raw
        assert request(client,"GET","/companies").json()["companies"][0]["id"] == a
        assert send(client, "/reps", bridge_token).json() == bridge_catalog
        assert send(client, "/afd", bridge_token, legacy_company_delivery).json()["status"] == "duplicate"
        assert send(client, "/reps", token).status_code == 401
        assert send(client, "/state?rep_id="+local_identity, bridge_token).status_code == 403
        with connect(pg.database) as db:
            b = db.execute("INSERT INTO company(name) VALUES ('Nova')").lastrowid
            assert b > a
            assert headquarters_id(db,b) != sid
        foreign_token = admin(client, b, "/token").json()["token"]
        assert send(client, "/reps", foreign_token).json()["reps"] == []
        assert send(client, "/afd", foreign_token, legacy_company_delivery).status_code == 403
        # A direct FK violation cannot bind another company's receipt, even
        # if the establishment and delivery UUID exist.
        import sqlite3
        with pytest.raises(sqlite3.IntegrityError), connect(pg.database) as db:
            db.execute("INSERT INTO company_bridge_delivery VALUES(?,?,?)",
                       (b, legacy_company_delivery["delivery_id"], sid))
        received = send(client, "/afd", bridge_token, delivery(line(4).encode()))
        assert received.status_code == 201, received.text
        assert send(client, "/state?rep_id="+UUID, bridge_token).json()["state"]["next_nsr"] == 5
        rotated = admin(client, a, "/token").json()["token"]
        assert send(client, "/reps", bridge_token).status_code == 401
        assert send(client, "/reps", rotated).json() == bridge_catalog
    with pytest.raises(ValueError, match="sem dados"):
        import_sqlite(path, digest, pg.database)


def test_pg_dump_restore_retains_authorized_afd_and_company_bridge(pg, tmp_path):
    import shutil
    import subprocess
    from pathlib import Path
    from psycopg.conninfo import conninfo_to_dict
    from app.postgres_admin import import_sqlite
    from test_company_bridge import admin, send

    pgbin = Path(os.environ["PM_PG_TEST_BIN"]) if os.getenv("PM_PG_TEST_BIN") else None
    dump, restore = ((str(pgbin / cmd) if pgbin else shutil.which(cmd)) for cmd in ("pg_dump", "pg_restore"))
    if not dump or not restore:
        pytest.skip("Instale pg_dump e pg_restore da versão do servidor")
    path = tmp_path / "original.sqlite"
    raw = line(1).encode()
    legacy = Config(path)
    with TestClient(create_app(legacy), base_url="https://testserver") as client:
        with connect(path) as db:
            a = db.execute("INSERT INTO company(name) VALUES ('Restauração')").lastrowid
            db.execute("INSERT INTO account(username,password_hash,administrator) VALUES (?,?,?)",
                       ("write", hash_password(PASS), 1))
            db.execute("INSERT INTO membership VALUES (?,?,?)", ("write",a,"operator"))
            sid = headquarters_id(db,a)
            db.execute("INSERT INTO establishment_grant VALUES (?,?,?)",("write",sid,"operator"))
            first = db.execute("INSERT INTO device(company_id,name,timezone,connector_uuid) VALUES (?,?,?,?)",
                               (a,"REP 1","America/Bahia",UUID)).lastrowid
        ident = upload(client,raw,device=first).json()["afd_id"]
        token = admin(client, a, "/token").json()["token"]
        catalog = send(client, "/reps", token).json()
        original_delivery = delivery(raw)
        assert send(client, "/afd", token, original_delivery).status_code == 201
    from hashlib import sha256
    import_sqlite(path, sha256(path.read_bytes()).hexdigest(), pg.database)
    name = conninfo_to_dict(pg.database.dsn)["options"].removeprefix("-csearch_path=")
    archive = tmp_path / "backup.pgdump"
    # Disposable integration role; no production secrets are needed for these subprocesses.
    parts = conninfo_to_dict(pg.database.dsn)
    env = dict(os.environ, PGHOST=parts["host"], PGPORT=parts["port"], PGUSER=parts["user"],
               PGDATABASE=parts["dbname"], PGPASSWORD=parts.get("password", ""))
    subprocess.run([dump,"-Fc","--no-owner","--no-privileges","--schema",name,"-f",str(archive)],check=True,env=env)
    expected = sha256(archive.read_bytes()).hexdigest()
    with psycopg.connect(os.environ["PM_PG_TEST_DSN"], autocommit=True) as admin:
        other = "ponto_restore_" + uuid4().hex
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(other)))
        try:
            restored = Config(PostgresTarget(make_conninfo(pg.database.dsn, dbname=other)))
            assert sha256(archive.read_bytes()).hexdigest() == expected
            subprocess.run([restore,"--single-transaction","--exit-on-error","--no-owner","--no-privileges",
                            "-d",other,str(archive)],check=True, env=env)
            with TestClient(create_app(restored), base_url="https://testserver") as client:
                assert request(client,"GET",f"/devices/{first}/afd/{ident}").content == raw
                assert request(client,"GET","/companies").json()["companies"][0]["id"] == a
                assert send(client, "/reps", token).json() == catalog
                assert send(client, "/afd", token, original_delivery).json()["status"] == "duplicate"
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(other)))


@pytest.mark.parametrize("backend", ["simulated", "minio"])
def test_operational_objects_roundtrip(pg, backend, monkeypatch, tmp_path):
    from base64 import b64decode
    from io import BytesIO

    from botocore.exceptions import ClientError
    from app import object_store
    from test_allowances import PNG_FIXTURE, create_allowance, fixture
    from test_generated_reports import PATH, selected

    simulated = {}
    if backend == "minio":
        if not os.environ.get("PM_S3_TEST_ENDPOINT"):
            pytest.skip("Informe PM_S3_TEST_ENDPOINT de um bucket MinIO descartável")
        store = object_store.ObjectStore(
            os.environ["PM_S3_TEST_ENDPOINT"], os.environ["PM_S3_TEST_BUCKET"],
            os.environ["PM_S3_TEST_ACCESS_KEY"], os.environ["PM_S3_TEST_SECRET_KEY"],
        )
    else:
        store = object_store.ObjectStore("http://127.0.0.1", "disposable", "user-test", "secret-test")
        class ObjectBackend:
            def head_bucket(self, **request):
                assert request["Bucket"] == "disposable"

            def put_object(self, **request):
                assert request["IfNoneMatch"] == "*"
                if request["Key"] in simulated:
                    raise ClientError({"ResponseMetadata":{"HTTPStatusCode":412}}, "PutObject")
                simulated[request["Key"]] = request["Body"]

            def get_object(self, **request):
                raw = simulated[request["Key"]]
                return {"ContentLength":len(raw), "Body":BytesIO(raw)}

        monkeypatch.setattr(object_store, "_client", lambda config: ObjectBackend())
    target = PostgresTarget(pg.database.dsn, store)
    with TestClient(create_app(Config(target)), base_url="https://testserver") as client:
        with connect(target) as db:
            a = db.execute("INSERT INTO company(name) VALUES ('Arquivos')").lastrowid
            assert a == 1
            db.execute("INSERT INTO account(username,password_hash,administrator) VALUES (?,?,?)",
                       ("write",hash_password(PASS),0))
            db.execute("INSERT INTO membership VALUES (?,?,?)",("write",a,"operator"))
            sid = headquarters_id(db,a)
            db.execute("INSERT INTO establishment_grant VALUES (?,?,?)",("write",sid,"operator"))
            first = db.execute("INSERT INTO device(company_id,name,timezone) VALUES (?,?,?)",
                               (a,"REP 1","America/Bahia")).lastrowid
        check_store(target)
        raw = line(1).encode()
        sent = upload(client,raw,device=first)
        assert sent.status_code == 201, sent.text
        ident = sent.json()["afd_id"]
        assert upload(client,raw,device=first).json()["afd_id"] == ident
        assert request(client,"GET",f"/devices/{first}/afd/{ident}").content == raw
        person = fixture(client)
        proof={"filename":"Comprovante sintetico.png","content_b64":PNG_FIXTURE}
        allowance = create_allowance(client,person,23,evidence=proof)
        assert allowance.status_code == 201, allowance.text
        allowance_path = f"{person}/allowances/{allowance.json()['id']}/evidence"
        assert request(client,"GET",allowance_path).content == b64decode(PNG_FIXTURE)
        result = request(client,"GET",person+"/allowances?month=2026-11")
        assert result.json()["allowances"][0]["evidence"]["bytes"] == len(b64decode(PNG_FIXTURE))
        endpoint,data = selected(client)
        expected = request(client,"GET",endpoint+"&format=csv").content
        report = request(client,"POST",PATH,json=data)
        assert report.status_code == 201, report.text
        assert expected and request(client,"GET",f"{PATH}/{report.json()['id']}/download").content == expected
        with connect(target, readonly=True) as db:
            for table, column, kind in (
                ("afd","original","afd"), ("allowance_evidence","content","allowance"),
                ("generated_report","content","report"),
            ):
                legacy, key, digest = db.execute(f"SELECT {column},object_key,sha256 FROM {table}").fetchone()
                assert legacy is None and key == store.key(a,kind,digest)
        # Cross-account metadata can never choose a different tenant's object namespace.
        with pytest.raises(object_store.ObjectIntegrityError):
            store.get(a+1, "report", digest, key, len(expected))
        from app.postgres_objects import backup_objects, restore_objects
        folder = tmp_path / "dados"
        exported = backup_objects(target, folder)
        assert exported["files"] == 3
        with pytest.raises(ValueError, match="manifesto divergente"):
            restore_objects(target, folder, "0" * 64)
        if backend == "simulated":
            simulated.clear()
        assert restore_objects(target, folder, exported["manifest_sha256"]) == exported
        assert request(client,"GET",f"{PATH}/{report.json()['id']}/download").content == expected
        if backend == "simulated":
            simulated[key] = b"x" * len(expected)
            assert request(client,"GET",f"{PATH}/{report.json()['id']}/download").status_code == 409


def test_deployment_does_not_fall_back_when_postgres_or_s3_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("PONTO_WEB_REQUIRE_POSTGRES", "1")
    monkeypatch.setenv("PONTO_WEB_REQUIRE_S3", "1")
    monkeypatch.setenv("PONTO_WEB_DATABASE", str(tmp_path / "legacy.sqlite"))
    monkeypatch.delenv("PONTO_WEB_POSTGRES_DSN_FILE", raising=False)
    monkeypatch.setenv("PONTO_WEB_POSTGRES_DSN", "postgresql://ponto@postgres/ponto")
    for name in ("ENDPOINT", "BUCKET", "ACCESS_KEY_FILE", "SECRET_KEY_FILE"):
        monkeypatch.delenv("PONTO_WEB_S3_" + name, raising=False)
    with pytest.raises(ValueError, match="MinIO/S3 obrigatório"):
        Config.from_env()

    user = tmp_path / "minio.user"
    key = tmp_path / "minio.key"
    user.write_text("sintetico")
    key.write_text("credencial-sintetica")
    for name, value in {"ENDPOINT":"http://objects:9000","BUCKET":"ponto-arquivos",
                        "ACCESS_KEY_FILE":str(user),"SECRET_KEY_FILE":str(key)}.items():
        monkeypatch.setenv("PONTO_WEB_S3_" + name, value)
    target = Config.from_env().database
    assert isinstance(target, PostgresTarget)
    assert target.objects.bucket == "ponto-arquivos"
    assert "credencial-sintetica" not in repr(target)
    monkeypatch.delenv("PONTO_WEB_POSTGRES_DSN")
    with pytest.raises(ValueError, match="exige PostgreSQL"):
        Config.from_env()
    assert not (tmp_path / "legacy.sqlite").exists()
