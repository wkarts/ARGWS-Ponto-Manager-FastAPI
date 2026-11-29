from concurrent.futures import ThreadPoolExecutor
from datetime import date
from uuid import uuid4

import pytest

from app import timebank
from app.db import connect
from test_timecard import ROOT, enroll, punch
from test_web import request, setup, upload


@pytest.fixture(autouse=True)
def finished_days(monkeypatch):
    monkeypatch.setattr(timebank,"today",lambda db, cid:date(2027,2,1))


def invoke(client,path,data=None,role="write"):
    return request(client,"GET" if data is None else "POST",path,role,json=data)


def preview(c,path,day,role="write"):
    return invoke(c,path+"/compensations?day="+day,role=role).json()


def manual(c,path,day,minutes):
    return invoke(c,path+"/adjustments",{"request_id":str(uuid4()),"day":day,"minutes":minutes,"reason":"Ajuste sintético"})


def settlement_data(p,amount=120,**changes):
    return {"request_id":str(uuid4()),"day":p["day"],"operation":p["operation"] or "cover_debit",
            "amount":amount,"expected_hash":p["expected_hash"],"reason":"Compensação conferida"} | changes


def comp(c,path,payload,role="write"):
    return invoke(c,path+"/compensations",payload,role=role)


def ledger(c,path,month="2026-12",suffix=""):
    return invoke(c,path+"?month="+month+suffix,role="view").json()


def do_reconcile(c,path,day,replace=False):
    p=ledger(c,path,"2026-11",f"&start={day}&end={day}")
    return invoke(c,path+"/reconcile",{"start":day,"end":day,"month":"2026-11","expected_hash":p["expected_hash"],
                                       "replace":replace,"reason":"Conferência sintética"})


def test_balance_carry_scope_partial_credit_and_replay(setup):
    config,c=setup; emp,_=enroll(c); path=ROOT+emp+"/time-bank"
    with connect(config.database) as db:
        db.execute("INSERT INTO membership VALUES ('write',2,'operator')")
        other=db.execute("""INSERT INTO employee(company_id,identifier,name,admitted)
                        VALUES(2,'012345678901','Outro vínculo','2026-11-23')""").lastrowid
    second=f"/companies/2/people/{other}/time-bank"
    assert manual(c,second,"2026-11-30",900).status_code==201
    assert manual(c,path,"2026-11-30",180).status_code==201
    assert manual(c,path,"2026-12-08",-10).status_code==201
    dec=ledger(c,path)
    assert dec["carry"]=={"opening":180,"movement":-10,"closing":170,"compensation_conflicts":[]}
    p=preview(c,path,"2026-12-04")
    assert p["balance"]==180 and p["operation"]=="consume_credit" and p["max_amount"]==180
    payload=settlement_data(p,60)
    assert comp(c,path,payload,"view").status_code==404
    assert comp(c,second,payload).status_code==409  # token/saldo pertence ao primeiro vínculo
    assert comp(c,path,payload | {"amount": 181}).status_code==409
    assert comp(c,path,payload | {"amount": 0}).status_code==422
    assert comp(c,path,payload | {"amount": -10}).status_code==422
    assert comp(c,path,payload | {"operation":"cover_debit"}).status_code==409

    applied=comp(c,path,payload)
    assert applied.status_code==201, applied.text
    assert applied.json()["minutes"]==-60 and applied.json()["balance_before"]==180 and applied.json()["balance_after"]==120
    assert comp(c,path,payload).json()==applied.json()
    assert comp(c,path,payload | {"reason":"Mudança de motivo"}).status_code==409
    assert ledger(c,path)["carry"]["closing"]==110
    assert ledger(c,path,"2027-01")["carry"]["opening"]==110
    assert ledger(c,path,"2026-12","&start=2026-12-05&end=2026-12-10")["carry"]["opening"]==120
    assert comp(c,path,settlement_data(preview(c,path,"2026-12-02"),10)).status_code==409
    assert comp(c,path,settlement_data(preview(c,path,"2027-02-01"),10)).status_code==422
    assert comp(c,path,settlement_data(preview(c,path,"2026-11-22"),10)).status_code==422


def test_retroactive_recalc_keeps_full_archive_and_settlement_then_reverse(setup):
    config,c=setup; emp,_=enroll(c); path=ROOT+emp+"/time-bank"; day="2026-11-23"
    original=do_reconcile(c,path,day).json()["entries"][0]
    p=preview(c,path,day)
    assert p["balance"]==-480 and p["operation"]=="cover_debit"
    saved=comp(c,path,settlement_data(p,200)).json()
    assert saved["minutes"]==200 and saved["balance_after"]==-280
    assert upload(c,b"".join(punch(i,23,t) for i,t in enumerate(["08:00","12:00","13:00","17:00"],1))).status_code==201
    rec=do_reconcile(c,path,day,replace=True).json()
    assert rec["carry"]=={"opening":0,"movement":200,"closing":200,"compensation_conflicts":[{"id":saved["id"],"day":day}]}
    assert do_reconcile(c,path,day,replace=True).json()["changed"]==0
    assert ledger(c,path)["carry"]["opening"]==200
    archive=invoke(c,path+"/history?month=2026-11",role="view").json()
    assert len(archive)==1
    a=archive[0]
    assert a["original_id"]==original["id"] and a["minutes"]==-480 and a["source_hash"]==original["source_hash"]
    assert a["actor"]==original["actor"] and a["created_at"]==original["created_at"]
    assert a["replacement_id"]!=original["id"] and a["replaced_by"]=="write"
    assert next(e for e in rec["entries"] if e["kind"]=="compensation")==saved
    p_new=preview(c,path,day)
    assert "perderam lastro" in p_new["blocked_reason"]
    assert comp(c,path,settlement_data(p_new,15)).status_code==409

    reverses=path+f"/compensations/{saved['id']}/reverse"
    revert={"day":day,"expected_hash":p_new["expected_hash"],"request_id":str(uuid4()),"reason":"Estorno auditável"}
    assert invoke(c,reverses,revert | {"day":"2026-11-24"}).status_code==422
    reply=invoke(c,reverses,revert)
    assert reply.status_code==201, reply.text
    assert reply.json()["minutes"]==-200 and reply.json()["reverses_id"]==saved["id"]
    assert invoke(c,reverses,revert).json()==reply.json()
    assert invoke(c,reverses,revert | {"request_id":str(uuid4())}).status_code==409
    no_saldo=preview(c,path,day)
    assert no_saldo["balance"]==0 and "Não há saldo" in no_saldo["blocked_reason"]
    assert ledger(c,path)["carry"]["opening"]==0
    with connect(config.database) as db:
        records=db.execute("SELECT * FROM timebank_compensation ORDER BY id").fetchall()
        assert len(records)==2 and records[0]["id"]==records[1]["reverses_id"]
        assert records[0]["reason"]=="Compensação conferida" and records[1]["reason"]=="Estorno auditável"


def test_compensation_concurrency_and_closed_divergence(setup):
    _,c=setup; emp,post=enroll(c); path=ROOT+emp+"/time-bank"
    day="2026-11-23"
    assert manual(c,path,day,100).status_code==201
    p=preview(c,path,day)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:comp(c,path,settlement_data(p,80)),range(2)))
    assert sorted(x.status_code for x in results)==[201,409]
    first=next(r.json() for r in results if r.status_code==201)
    cp=ROOT+emp
    card=invoke(c,cp+"/card?month=2026-11").json()
    closed=post(emp+"/close",{"month":"2026-11","expected_hash":card["sha256"]}).json()
    assert upload(c,punch(1,23,"08:00")).status_code==201
    peek=preview(c,path,day)
    assert peek["closing_status"]=="diverged" and peek["balance"]==20
    assert comp(c,path,settlement_data(peek,20)).status_code==409
    r=invoke(c,path+f"/compensations/{first['id']}/reverse",
      {"expected_hash":peek["expected_hash"],"request_id":str(uuid4()),"reason":"Corrigir lançamento","day":day})
    assert r.status_code==201
    assert invoke(c,cp+f"/closings/{closed['id']}").json()["card"]==card["card"]
