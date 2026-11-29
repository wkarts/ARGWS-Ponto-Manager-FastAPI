from concurrent.futures import ThreadPoolExecutor
import json
from uuid import uuid4

from fastapi.testclient import TestClient

from app import push_receiver as receiver
from app.db import connect
from app.establishments import headquarters_id
from app.main import create_app
from test_web import UUID, connector_state, delivery, issue, line, push, setup, upload

BRANCH_REP = "00000000-0000-0000-0000-000000000032"
OUTSIDE_REP = "00000000-0000-0000-0000-000000000035"


def test_scope_idempotency_and_no_tenant_overrides(setup):
    config,c=setup
    with connect(config.database) as db:
        branch=db.execute("INSERT INTO establishment(company_id,name,is_headquarters) VALUES (1,'Filial',0)").lastrowid
        db.execute("""INSERT INTO device(company_id,establishment_id,name,connector_uuid,timezone)
            VALUES(1,?,'REP filial',?,'America/Bahia')""",(branch,BRANCH_REP))
        db.execute("UPDATE device SET connector_uuid=? WHERE id=2",(OUTSIDE_REP,))
    hq,local,foreign=issue(config),issue(config,establishment_id=branch),issue(config,company_id=2)
    first=delivery(line(1).encode())
    assert push(c,hq,first | {"company_id":2}).status_code==422
    assert push(c,hq,first | {"establishment_id":branch}).status_code==422
    assert push(c,local,first).status_code==403
    assert push(c,foreign,first).status_code==403
    assert connector_state(c,hq,BRANCH_REP).status_code==403
    assert connector_state(c,local,UUID).status_code==403
    assert connector_state(c,hq,OUTSIDE_REP).status_code==403
    assert push(c,hq, first).status_code==201
    assert push(c,hq, first).status_code==200
    assert push(c,hq, first | {"rep_id":BRANCH_REP}).status_code==409
    assert push(c,hq, first | {"filename":"outro.afd"}).status_code==409
    assert push(c,hq, delivery(line(2).encode(),delivery_id=first["delivery_id"])).status_code==409
    assert push(c,local,first | {"rep_id":BRANCH_REP}).status_code==201  # independent namespace
    assert push(c,foreign,delivery(line(1).encode(),rep_id=OUTSIDE_REP)).status_code==201
    for token,rep in ((hq,UUID),(local,BRANCH_REP),(foreign,OUTSIDE_REP)):
        assert connector_state(c,token,rep).json()["state"]=={"last_nsr":1,"next_nsr":2}
    with connect(config.database) as db:
        rows=db.execute("SELECT company_id,establishment_id FROM connector_push_delivery ORDER BY company_id,establishment_id").fetchall()
        assert [tuple(row) for row in rows]==[(1,headquarters_id(db,1)),(1,branch),(2,headquarters_id(db,2))]


def test_validation_tls_and_neutral_errors(setup):
    config,c=setup; token=issue(config); d=delivery(line(1).encode())
    header={"Authorization":"Bearer "+token}
    assert c.post(receiver.PUSH_PATH,json=d).status_code==401
    assert c.post(receiver.PUSH_PATH,auth=("write","a-basic-credential"),json=d).status_code==401
    assert push(c,"pmr_"+"X"*43,d).status_code==401
    assert c.post(receiver.PUSH_PATH+"?token="+token,json=d).status_code==401  # query never authenticates
    with TestClient(create_app(config),base_url="http://testserver") as plaintext:
        assert plaintext.post(receiver.PUSH_PATH,headers=header | {"X-Forwarded-Proto":"https"},json=d).status_code==403
        assert plaintext.get(receiver.PREFIX+"/state",headers=header,params={"rep_id":UUID}).status_code==403
    for change in [
        {"filename":"../privado.afd"}, {"filename":r"dir\privado.afd"}, {"filename":"secret\n.afd"},
        {"content_b64":"NOT-BASE64"}, {"sha256":"0"*64}, {"sha256":d["sha256"].upper()},
        {"rep_id":"invalid"}, {"delivery_id":"not-a-uuid"},
    ]:
        r=push(c,token,d | change)
        assert r.status_code==422,r.text
        assert d["content_b64"] not in r.text and token not in r.text
    dup=json.dumps(d)[:-1]+',"rep_id":"'+UUID+'"}'
    assert c.post(receiver.PUSH_PATH,headers=header | {"Content-Type":"application/json"},content=dup).status_code==422
    assert c.post(receiver.PUSH_PATH,headers=header | {"Content-Type":"text/plain"},content="not-json").status_code==415
    assert c.post(receiver.PUSH_PATH,headers=header | {"Content-Type":"application/json","Content-Length":str(receiver.PUSH_BODY_LIMIT+1)},
                  content="{}").status_code==413
    invalid_state=c.get(receiver.PREFIX+"/state",headers=header,params={"rep_id":"not a uuid"})
    assert invalid_state.status_code==422 and "not a uuid" not in invalid_state.text
    assert push(c,token,delivery(b"\x00invalid data")).status_code==422
    with connect(config.database) as db:
        assert db.execute("SELECT COUNT(*) FROM connector_push_delivery").fetchone()[0]==0


def test_lost_ack_concurrent_replay_and_source_provenance(setup):
    config,c=setup; token=issue(config); raw=line(1).encode()
    assert upload(c,raw).status_code==201
    d=delivery(raw,delivery_id=uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(lambda _:push(c,token,d),range(2)))
    assert sorted(r.status_code for r in responses)==[200,201]
    with TestClient(create_app(config),base_url="https://testserver") as restarted:
        assert push(restarted,token,d).json()["status"]=="duplicate"
        assert connector_state(restarted,token).json()["state"]["last_nsr"]==1
    with connect(config.database) as db:
        actual=db.execute("SELECT * FROM connector_push_delivery").fetchone()
        assert actual["byte_kind"]=="normalized_connector" and actual["sha256"]==d["sha256"]
        assert db.execute("SELECT original FROM afd WHERE id=?", (actual["afd_id"],)).fetchone()[0]==raw
        assert {row[0] for row in db.execute("SELECT origin FROM afd_receipt")}=={"upload","connector"}
        assert db.execute("SELECT COUNT(*) FROM mark").fetchone()[0]==1
        assert db.execute("SELECT COUNT(*) FROM connector_push_delivery").fetchone()[0]==1


def test_revoke_between_preflight_and_commit_is_enforced(setup,monkeypatch):
    config,c=setup
    token=issue(config)
    real=receiver._decode
    def changed(raw):
        value=real(raw)
        issue(config)  # Rotates secret after preflight, before the write transaction
        return value
    monkeypatch.setattr(receiver,"_decode",changed)
    assert push(c,token,delivery(line(1).encode())).status_code==401
    assert connector_state(c,token).status_code==401
    with connect(config.database) as db:
        assert db.execute("SELECT COUNT(*) FROM connector_push_delivery").fetchone()[0]==0
        assert db.execute("SELECT last_nsr FROM device WHERE id=1").fetchone()[0]==0


def test_status_is_scoped_opaque_and_does_not_advance_nsr(setup):
    config,c=setup; token=issue(config)
    path=receiver.PREFIX+"/status"
    headers={"Authorization":"Bearer "+token}
    assert c.post(path,json={"rep_id":UUID,"state":"no_marks"}).status_code==401
    assert c.post(path,headers=headers,json={"rep_id":OUTSIDE_REP,"state":"online"}).status_code==403
    assert c.post(path,headers=headers,json={"rep_id":UUID,"state":"detailed error secret"}).status_code==422
    assert c.post(path,headers=headers,json={"rep_id":UUID,"state":"no_marks","error":"secret data"}).status_code==422
    for invalid in ("no_marks","error","failed"):
        assert c.post(path,headers=headers,json={"rep_id":UUID,"state":invalid}).status_code==422
    for state in ("online","offline"):
        accepted=c.post(path,headers=headers,json={"rep_id":UUID,"state":state})
        assert accepted.status_code==200 and accepted.json()["state"]==state
    assert connector_state(c,token).json()["state"]=={"last_nsr":0,"next_nsr":1}
    with connect(config.database) as db:
        row=db.execute("SELECT * FROM connector_push_status").fetchone()
        assert row["rep_uid"]==UUID and row["state"]=="offline" and row["received_at"]
        assert db.execute("SELECT COUNT(*) FROM afd").fetchone()[0]==0
        assert db.execute("SELECT COUNT(*) FROM connector_push_delivery").fetchone()[0]==0
