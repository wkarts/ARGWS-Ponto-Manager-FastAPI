from hashlib import sha256
from pathlib import Path
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import establishments as sites
from app.auth import hash_password
from app.config import Config
from app.db import SCHEMA, connect, initialize
from app.main import create_app

PASS="ficticio-comprido-123"
REP="00000000-0000-0000-0000-000000000012"
ROOT="/api/v1/admin/establishments"


def test_legacy_database_one_way_migration_keeps_originals(tmp_path,monkeypatch):
    database=tmp_path/"legacy.sqlite3"
    with connect(database) as db:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO company VALUES(100,'Legado')")
        db.execute("INSERT INTO account VALUES('leitor','nao-serve-para-login',0)")
        db.execute("INSERT INTO membership VALUES('leitor',100,'viewer')")
        db.execute("""INSERT INTO device(id,company_id,name,timezone,connector_uuid,last_nsr,interval_seconds,next_run)
                      VALUES(701,100,'REP','UTC',?,45,90,303)""",(REP,))
        db.execute("""INSERT INTO afd(id,device_id,sha256,filename,original,origin,actor)
                      VALUES(11,701,'sha-fixture','teste.txt',X'010200','upload','fixture')""")
        db.execute("INSERT INTO register_record VALUES(701,45,'fixture')")
        db.execute("""INSERT INTO mark(device_id,nsr,afd_id,worker,occurred_at,local_day,raw_line)
                      VALUES(701,45,11,'00000000001','2026-11-29T08:00:00+00:00','2026-11-29',X'010200')""")
        db.execute("INSERT INTO job(id,device_id,actor,status,available_at,afd_id) VALUES(42,701,'fixture','done',1,11)")
        db.execute("INSERT INTO job(id,device_id,actor,status,available_at,lease_id,lease_until) VALUES(43,701,'fixture','running',1,'lease',2)")
    monkeypatch.setenv("PONTO_WEB_CONNECTOR_URL","https://nao-migrar.invalid")
    monkeypatch.setenv("PONTO_WEB_CONNECTOR_KEY","segredo-global-sintetico")
    initialize(database)
    with connect(database) as db:
        eid=sites.headquarters_id(db,100)
        assert tuple(db.execute("SELECT id,company_id,establishment_id,connector_uuid,last_nsr,interval_seconds,next_run FROM device").fetchone())==(701,100,eid,REP,45,0,0)
        assert tuple(db.execute("SELECT id,device_id,original FROM afd").fetchone())==(11,701,bytes([1,2,0]))
        assert tuple(db.execute("SELECT device_id,nsr FROM mark").fetchone())==(701,45)
        assert tuple(db.execute("SELECT status,afd_id FROM job WHERE id=42").fetchone())==("done",11)
        assert tuple(db.execute("SELECT status,lease_id,lease_until FROM job WHERE id=43").fetchone())==("failed",None,None)
        assert not sites.receiver_enabled(db,eid)
        assert db.execute("SELECT count(*) FROM establishment_receiver").fetchone()[0] == 0
        assert tuple(db.execute("SELECT username,establishment_id,role FROM establishment_grant").fetchone())==("leitor",eid,"viewer")
        db.execute("DELETE FROM establishment_grant WHERE username='leitor'")
    initialize(database)
    with connect(database) as db:
        assert db.execute("SELECT count(*) FROM establishment_grant").fetchone()[0]==0
        assert db.execute("PRAGMA foreign_key_check").fetchall()==[]


@pytest.fixture
def setup(tmp_path):
    config=Config(database=tmp_path/"ponto.sqlite3")
    initialize(config.database)
    with connect(config.database) as db:
        db.executemany("INSERT INTO company VALUES(?,?)",[(1,"Empresa de teste"),(2,"Empresa separada")])
        db.executemany("INSERT INTO account VALUES(?,?,?)",
                       [(u,hash_password(PASS),int(u=="admin")) for u in ("admin","local","gestor")])
        db.execute("INSERT INTO membership VALUES('gestor',1,'operator')")
    with TestClient(create_app(config),base_url="https://ponto.test") as c:
        yield config,c


def test_issue_rotate_revoke_by_admin_only_and_never_read_back(setup):
    config,c=setup
    auth=("admin",PASS)
    initial=c.get(ROOT,auth=auth).json()
    eid=next(x["id"] for x in initial["establishments"] if x["company_id"]==1)
    other=next(x["id"] for x in initial["establishments"] if x["company_id"]==2)
    generate=lambda sid: f"{ROOT}/{sid}/receiver/token"
    revoke=lambda sid: f"{ROOT}/{sid}/receiver/revoke"
    assert c.post(generate(eid),auth=("local",PASS),json={}).status_code==404
    assert c.post(revoke(eid),auth=("gestor",PASS),json={}).status_code==404
    assert c.get(ROOT,auth=("gestor",PASS)).status_code==404
    for x in initial["establishments"]: assert x["receiver_enabled"] is False and x["receiver_token_issued_at"] is None
    assert c.post("http://ponto.test"+generate(eid),auth=auth,json={}).status_code==403
    first=c.post("http://127.0.0.1"+generate(eid),auth=auth,json={})
    assert first.status_code==200 and first.headers["Cache-Control"]=="no-store"
    old=first.json()["token"]
    assert re.fullmatch(r"pmr_[A-Za-z0-9_-]{43}",old)
    sibling=c.post(generate(other),auth=auth,json={}).json()["token"]
    rotated=c.post(generate(eid),auth=auth,json={}).json()["token"]
    assert len({old,sibling,rotated})==3
    with connect(config.database) as db:
        assert not sites.verify_receiver_token(db,eid,old)
        assert sites.resolve_receiver_token(db,rotated)==eid
        assert not sites.verify_receiver_token(db,other,rotated)
        assert sites.verify_receiver_token(db,other,sibling)
        token_hash=db.execute("SELECT token_hash FROM establishment_receiver WHERE establishment_id=?",(eid,)).fetchone()[0]
        assert token_hash==sha256(rotated.encode()).digest()
        assert not sites.resolve_receiver_token(db,token_hash.hex())
        assert all(t not in "\n".join(db.iterdump()) for t in (old,rotated,sibling))
    read=c.get(ROOT,auth=auth)
    assert all(t not in read.text for t in (old,rotated,sibling,token_hash.hex()))
    r=c.post(revoke(eid),auth=auth,json={}).json()
    assert not r["receiver_enabled"] and not r["receiver_configured"] and "token" not in r
    with connect(config.database) as db:
        assert sites.resolve_receiver_token(db,rotated) is None
        assert sites.resolve_receiver_token(db,sibling)==other
        audit=[x[0] for x in db.execute("SELECT action FROM configuration_audit ORDER BY id")]
        assert audit==["establishment.receiver.issue","establishment.receiver.issue","establishment.receiver.rotate","establishment.receiver.revoke"]
    for location in (config.database,Path(str(config.database)+"-wal")):
        if location.exists():
            assert all(t.encode() not in location.read_bytes() for t in (old,rotated,sibling))


def test_explicit_scope_not_inherited_and_sql_guards(setup):
    cfg,c=setup
    auth=("admin",PASS)
    branch=c.post(ROOT,auth=auth,json={"company_id":1,"name":"Filial Teste"}).json()["id"]
    assert c.post(ROOT,auth=auth,json={"company_id":1,"name":"filial teste"}).status_code==409
    assert c.post(ROOT,auth=auth,json={"company_id":991,"name":"Não existe"}).status_code==404
    assert c.post(f"{ROOT}/{branch}/grants",auth=auth,json={"username":"local","role":"viewer"}).status_code==200
    assert c.post(f"{ROOT}/{branch}/grants",auth=("gestor",PASS),json={"username":"gestor","role":"operator"}).status_code==404
    with connect(cfg.database) as db:
        first=sites.headquarters_id(db,1)
        second=sites.headquarters_id(db,2)
        assert {x["id"] for x in sites.permitted_establishments(db,{"username":"local","administrator":0},1)} == {branch}
        assert not sites.device_allowed(db,{"username":"local","administrator":0},branch,True)
        assert sites.device_allowed(db,{"username":"local","administrator":0},branch)
        assert not sites.permitted_establishments(db,{"username":"gestor","administrator":0},1)
        assert not sites.device_allowed(db,{"username":"local","administrator":0},first)
        assert not sites.permitted_establishments(db,{"username":"local","administrator":0},2)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO device(company_id,name,timezone,establishment_id) VALUES(2,'errado','UTC',?)",(branch,))
        dev=db.execute("INSERT INTO device(company_id,name,timezone) VALUES(1,'matriz legado','UTC')").lastrowid
        assert db.execute("SELECT establishment_id FROM device WHERE id=?",(dev,)).fetchone()[0]==first
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE device SET establishment_id=? WHERE id=?",(second,dev))
    assert c.post(f"{ROOT}/{branch}/grants",auth=auth,json={"username":"local","role":"none"}).status_code==200
    with connect(cfg.database) as db:
        assert not sites.permitted_establishments(db,{"username":"local","administrator":0},1)
