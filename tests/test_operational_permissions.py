from datetime import date

from app import close_batch, operational_permissions as op
from app.auth import hash_password
from app.db import connect
from app.establishments import headquarters_id
from test_timecard import enroll
from test_web import PASS, delivery, issue, line, push, request, setup, upload

MONTH="2026-11"
POLICY="/admin/operational-policy"
ROOT="/companies/1"
EMP=ROOT+"/people/1"


def admin(config):
    with connect(config.database) as db:
        db.execute("INSERT INTO account VALUES ('root',?,1)",(hash_password(PASS),))


def set_rules(c,rules,username="write",company_id=1):
    r=request(c,"POST",POLICY,"root",json={"username":username,"company_id":company_id,"rules":rules})
    assert r.status_code==200,r.text
    return r.json()["rules"]


def post(c,path,body):return request(c,"POST",path,json=body)
def get(c,path,role="write"):return request(c,"GET",path,role)
def roles(c,company=1,role="write"):return get(c,f"/companies/{company}/people",role).json()["operational_permissions"]
def mutation(c,role="write"):
    return request(c,"POST","/devices/1/marks/2/review",role,
                   json={"decision":"ignore","reason":"Correção sintética da bancada"})


def test_split_permissions_and_existing_roles(setup,monkeypatch):
    cfg,c=setup
    admin(cfg);enroll(c)
    monkeypatch.setattr(close_batch,"today",lambda *args:date(2026,12,2))
    assert roles(c)=={key:True for key in op.KEYS}  # no policy rows on upgrade
    assert roles(c,role="view")=={key:False for key in op.KEYS}
    token=issue(cfg)
    set_rules(c,[op.RECEIVE])
    devices=get(c,ROOT+"/devices").json()
    assert devices[0]["can_write"] and devices[0]["can_receive"] and not devices[0]["can_review"]
    assert upload(c,line(2).encode()).status_code==201
    assert post(c,"/devices/1/collect",{}).status_code==202
    assert mutation(c).status_code==404
    manual={"month":MONTH,"request_key":"amostra_abc123456","changes":[
        {"action":"add","day":"2026-11-23","time":"08:00","timezone":"America/Bahia","reason":"Bancada"},
        {"action":"add","day":"2026-11-23","time":"17:00","timezone":"America/Bahia","reason":"Bancada"}]}
    pulse=get(c,EMP+"/punch-grid?month="+MONTH).json()
    grid={"month":MONTH,"request_key":"amostra_grade1234","expected_hash":pulse["expected_hash"],
          "timezone":"America/Bahia","reason":"Correção sintética","edits":[{"day":"2026-11-23","slot":1,"time":"08:00"}]}
    allowance={"day":"2026-11-25","kind":"minutes","minutes":60,"reason":"Teste"}
    absence={"start":"2026-11-26","end":"2026-11-26","kind":"justified","reason":"Teste"}
    assert not pulse["can_write"]
    assert not get(c,EMP+"/punch-amendments?month="+MONTH).json()["can_write"]
    assert post(c,EMP+"/punch-amendments",manual).status_code==404
    assert post(c,EMP+"/punch-grid",grid).status_code==404
    assert post(c,EMP+"/allowances",allowance).status_code==404
    assert post(c,EMP+"/absences",absence).status_code==404
    card=get(c,EMP+"/card?month="+MONTH).json()
    assert not card["can_close"]
    assert post(c,EMP+"/close",{"month":MONTH,"expected_hash":card["sha256"]}).status_code==404
    plan={"month":MONTH,"employees":[1]}
    preview=post(c,ROOT+"/closing-batches/preview",plan).json()
    assert not preview["may_write"]
    assert post(c,ROOT+"/closing-batches",{**plan,"expected_hash":preview["expected_hash"]}).status_code==404

    set_rules(c,[op.TREAT])
    assert roles(c)=={op.RECEIVE:False,op.TREAT:True,op.CLOSE:False}
    assert upload(c,line(3).encode()).status_code==404
    assert post(c,"/devices/1/collect",{}).status_code==404
    assert mutation(c).status_code==201
    assert post(c,EMP+"/punch-amendments",manual).status_code==200
    assert post(c,EMP+"/absences",absence).status_code==201
    r=post(c,EMP+"/allowances",allowance)
    assert r.status_code==201,r.text
    allowance_id=r.json()["id"]
    assert get(c,EMP+"/punch-grid?month="+MONTH).json()["can_write"]
    assert post(c,EMP+"/close",{"month":MONTH,"expected_hash":"0"*64}).status_code==404

    set_rules(c,[op.CLOSE])
    assert mutation(c).status_code==404
    assert post(c,EMP+f"/allowances/{allowance_id}/void",{"reason":"Teste"}).status_code==404
    r=push(c,token,delivery(line(1,worker_id="11111111111").encode()))
    assert r.status_code==201,r.text   # Human restrictions do not touch the authenticated agent.
    card=get(c,EMP+"/card?month="+MONTH).json()
    assert card["can_close"]
    preview=post(c,ROOT+"/closing-batches/preview",plan).json()
    assert preview["can_close"] and preview["may_write"]
    r=post(c,ROOT+"/closing-batches",{**plan,"expected_hash":preview["expected_hash"]})
    assert r.status_code==200,r.text
    # Returned closing is still visible; after revocation even an exact replay cannot write.
    assert post(c,EMP+"/close",{"month":MONTH,"expected_hash":card["sha256"]}).status_code==201
    set_rules(c,[])
    assert post(c,EMP+"/close",{"month":MONTH,"expected_hash":card["sha256"]}).status_code==404
    assert get(c,EMP+"/card?month="+MONTH).json()["closing"]
    assert set_rules(c,None) is None
    assert roles(c)=={key:True for key in op.KEYS}


def test_denials_dont_leak_or_expand_unit_and_company_roles(setup):
    cfg,c=setup
    admin(cfg);enroll(c)
    with connect(cfg.database) as db:
        db.execute("INSERT INTO establishment_grant(username,establishment_id,role) VALUES ('write',?,'operator')",(headquarters_id(db,2),))
        db.execute("INSERT INTO account VALUES ('unit.only',?,0)",(hash_password(PASS),))
        db.execute("INSERT INTO establishment_grant(username,establishment_id,role) VALUES ('unit.only',?,'operator')",(headquarters_id(db,1),))
    set_rules(c,[])
    assert upload(c,line(1).encode(),device=2).status_code==201
    assert upload(c,line(2).encode(),device=1).status_code==404
    assert get(c,"/companies/2/people").status_code==404
    set_rules(c,list(op.KEYS),username="view")
    assert roles(c,role="view")=={key:False for key in op.KEYS}
    assert upload(c,line(3).encode(),role="view").status_code==404
    assert mutation(c,"view").status_code==404
    set_rules(c,[op.TREAT,op.CLOSE],username="unit.only")
    assert get(c,ROOT+"/people",role="unit.only").status_code==404
    assert get(c,"/companies/2/devices",role="unit.only").status_code==404
    assert request(c,"POST",EMP+"/close","unit.only",json={"month":MONTH,"expected_hash":"0"*64}).status_code==404
    assert upload(c,line(4).encode(),role="unit.only").status_code==404
    assert request(c,"POST",POLICY,json={"username":"write","company_id":1,"rules":None}).status_code==404
    for bad in (["unknown"],[op.CLOSE,op.CLOSE]):
        assert request(c,"POST",POLICY,"root",json={"username":"write","company_id":1,"rules":bad}).status_code==422
    assert request(c,"POST",POLICY,"root",json={"username":"root","company_id":1,"rules":[]}).status_code==422
    with connect(cfg.database) as db:
        db.execute("DELETE FROM membership WHERE username='write' AND company_id=1")
    assert upload(c,line(5).encode()).status_code==404  # removing membership is not a policy reset on its REP
    with connect(cfg.database) as db:
        assert db.execute("SELECT count(*) FROM configuration_audit WHERE action='operational_policy.set'").fetchone()[0]==3
