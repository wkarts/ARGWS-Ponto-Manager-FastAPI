from datetime import datetime, timezone
from uuid import uuid4

from app import timebank
from app.db import connect
from test_timecard import enroll, punch
from test_web import request, setup, upload

BASE="/companies/1/time-bank-batches"
SELECT={"month":"2026-11","start":"2026-11-23","end":"2026-11-23","employees":[1,2]}


def second(client):
    p="/companies/1/people"
    reply=request(client,"POST",p,"write",json={"identifier":"12345678901","name":"Z Pessoa 2","admitted":"2026-11-23"})
    assert reply.status_code==201 and reply.json()["id"]==2
    plan={"name":"Segunda","effective":"2026-11-23","days":[{"weekday":1,"times":["08:00","12:00","13:00","17:00"]}]}
    assert request(client,"POST",p+"/2/schedules","write",json=plan).status_code==201


def call(c,plan,suffix="",role="write"):
    return request(c,"POST",BASE+suffix,role,json=plan)


def inspect(c,plan=SELECT):
    r=call(c,plan,"/preview","view")
    assert r.status_code==200,r.text
    return r.json()


def approved(p,plan=SELECT,**kwargs):
    return {**plan,"expected_hash":p["expected_hash"],"reason":"Conciliação autorizada no teste","request_id":str(uuid4()),**kwargs}


def test_batch_replay_permissions_and_company_boundaries(setup,monkeypatch):
    cfg,c=setup
    monkeypatch.setattr(timebank,"_now",lambda:datetime(2026,11,27,tzinfo=timezone.utc))
    enroll(c);second(c)
    with connect(cfg.database) as db:
        db.execute("INSERT INTO employee(id,company_id,identifier,name,admitted) VALUES(3,2,'11111111111','Outra empresa','2026-01-01')")
        db.execute("""INSERT INTO timebank_entry(company_id,employee_id,day,kind,minutes,source_hash,actor,reason)
             VALUES(2,3,'2026-11-23','automatic',99,'origem','write','controle externo')""")
    assert call(c,{**SELECT,"employees":[1,3]},"/preview").status_code==404
    assert call(c,{**SELECT,"employees":[1,1]},"/preview").status_code==422
    plan=inspect(c)
    assert not plan["may_write"] and plan["can_apply"]
    assert [r["planned"]["balance"] for r in plan["rows"]]==[-480,-480]
    req=approved(plan)
    assert call(c,req,role="view").status_code==404
    result=call(c,req)
    assert result.status_code==200 and result.json()["changed_days"]==2
    assert call(c,{**req,"employees":[2,1]}).json()==result.json()
    assert call(c,{**req,"reason":"Tentativa diferente"}).status_code==409
    assert all(r["status"]=="current" for r in inspect(c)["rows"])
    with connect(cfg.database) as db:
        assert [tuple(x) for x in db.execute("SELECT company_id,employee_id,minutes FROM timebank_entry ORDER BY company_id,employee_id")]==[(1,1,-480),(1,2,-480),(2,3,99)]
        assert db.execute("SELECT count(*) FROM timebank_audit").fetchone()[0]==2
        assert db.execute("SELECT count(*) FROM timebank_batch_receipt").fetchone()[0]==1


def test_blocked_or_changed_preview_never_partially_writes(setup,monkeypatch):
    cfg,c=setup
    monkeypatch.setattr(timebank,"_now",lambda:datetime(2026,11,27,tzinfo=timezone.utc))
    enroll(c);second(c)
    fresh=approved(inspect(c))
    assert upload(c,punch(1,23,"08:00","12345678901")).status_code==201
    assert call(c,fresh).status_code==409
    blocked=inspect(c)
    assert not blocked["can_apply"] and blocked["rows"][1]["status"]=="blocked"
    assert call(c,approved(blocked)).status_code==409
    with connect(cfg.database) as db:
        assert db.execute("SELECT count(*) FROM timebank_entry").fetchone()[0]==0
        assert db.execute("SELECT count(*) FROM timebank_batch_receipt").fetchone()[0]==0


def test_replacement_requires_confirmation_and_cannot_leave_compensation_unbacked(setup,monkeypatch):
    cfg,c=setup
    monkeypatch.setattr(timebank,"_now",lambda:datetime(2026,11,27,tzinfo=timezone.utc))
    enroll(c);second(c)
    with connect(cfg.database) as db:
        db.execute("""INSERT INTO timebank_entry(company_id,employee_id,day,kind,minutes,source_hash,actor,reason)
                    VALUES(1,2,'2026-11-23','automatic',-600,'antigo','write','bancada')""")
        db.execute("""INSERT INTO timebank_compensation(company_id,employee_id,day,operation,minutes,balance_before,
           balance_after,source_hash,request_id,reason,actor) VALUES(1,2,'2026-11-24','cover_debit',590,-600,-10,'antigo','1','bancada','write')""")
    dates=SELECT
    plan=inspect(c,dates)
    assert plan["requires_replace"] and plan["can_apply"]
    assert call(c,approved(plan,dates)).status_code==409
    result=call(c,approved(plan,dates,replace=True))
    assert result.status_code==409 and "lastro" in result.json()["detail"]
    with connect(cfg.database) as db:
        assert [tuple(x) for x in db.execute("SELECT employee_id,minutes FROM timebank_entry")]==[(2,-600)]
        assert db.execute("SELECT count(*) FROM timebank_automatic_history").fetchone()[0]==0
        assert db.execute("SELECT count(*) FROM timebank_audit").fetchone()[0]==0


def test_confirmed_replacement_preserves_manual_and_historical_rows(setup,monkeypatch):
    cfg,c=setup
    monkeypatch.setattr(timebank,"_now",lambda:datetime(2026,11,27,tzinfo=timezone.utc))
    enroll(c);second(c)
    with connect(cfg.database) as db:
        db.execute("""INSERT INTO timebank_entry(company_id,employee_id,day,kind,minutes,source_hash,actor,reason)
                    VALUES(1,2,'2026-11-23','automatic',-600,'antigo','write','bancada')""")
        db.execute("""INSERT INTO timebank_entry(company_id,employee_id,day,kind,minutes,request_id,actor,reason)
                    VALUES(1,2,'2026-11-23','manual',35,'teste-manual','write','Ajuste preservado')""")
    r=call(c,approved(inspect(c),replace=True))
    assert r.status_code==200 and r.json()["changed_employees"]==2
    with connect(cfg.database) as db:
        assert [tuple(x) for x in db.execute("SELECT kind,minutes FROM timebank_entry WHERE employee_id=2 ORDER BY kind")]==[("automatic",-480),("manual",35)]
        history=db.execute("SELECT employee_id,minutes,source_hash,actor,replacement_id FROM timebank_automatic_history").fetchall()
        assert len(history)==1 and tuple(history[0])[:4]==(2,-600,"antigo","write") and history[0]["replacement_id"] is not None
