from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import json

import pytest

from app.db import connect
from app import timebank
from test_web import setup, request, upload
from test_timecard import ROOT, EMP, enroll, punch

timebank_today = timebank.today


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(timebank, "today", lambda db, cid: date(2027, 1, 1))


def api(c, path, day1=23, day2=27, role="view"):
    return request(c,"GET",path+f"?month=2026-11&start=2026-11-{day1}&end=2026-11-{day2}",role)


def process(c,path,preview,role="write",replace=False):
    return request(c,"POST",path+"/reconcile",role,json={
        **{k:preview[k] for k in ("month","start","end","expected_hash")},
        "reason":"Cartão revisado", "replace":replace,
    })


def manual(c,path,day=23,minutes=-30,key=None,role="write"):
    return request(c,"POST",path+"/adjustments",role,json={
        "day":f"2026-11-{day}","minutes":minutes,"request_id":str(key or uuid4()),"reason":"Compensação conferida",
    })


def test_bank_signed_safe_reprocessing_and_audit(setup):
    config,c=setup; emp,_=enroll(c); path=ROOT+emp+"/time-bank"
    assert upload(c,b"".join(punch(i,23,t) for i,t in enumerate(["08:00","12:00","13:00","18:00"],1))).status_code==201
    p=api(c,path,23,24).json()
    assert p["status"] == "empty"
    assert [(r["minutes"],r["classification"]) for r in p["candidate"]] == [(60,"credit"),(-480,"debit")]
    assert process(c,path,p,"view").status_code==404
    written=process(c,path,p).json()
    assert written["changed"]==2 and written["status"]=="current"
    assert process(c,path,p).json()["changed"]==0

    key=uuid4()
    assert manual(c,path,key=key,role="view").status_code==404
    adjustment=manual(c,path,key=key).json()
    assert manual(c,path,key=key).json()==adjustment
    assert manual(c,path,key=key,minutes=31).status_code==409
    assert manual(c,path,minutes=20).status_code==201
    assert manual(c,path,minutes=0).json()["classification"]=="neutral"
    before=api(c,path,23,24).json()
    assert before["totals"]["manual"]=={"credit":20,"debit":30,"balance":-10}
    assert before["totals"]["combined"]=={"credit":80,"debit":510,"balance":-430}

    # Um par posterior muda somente 23/11. O método não recalcula nem remove
    # o automático fora do recorte selecionado.
    assert request(c,"POST","/devices/1/marks/4/review",json={"decision":"ignore","reason":"Duplicidade sintética"}).status_code==201
    assert process(c,path,before,replace=True).status_code==409
    assert upload(c,punch(5,23,"17:00")).status_code==201
    new=api(c,path,23,23).json()
    assert new["status"]=="outdated"
    assert process(c,path,new).status_code==409
    assert process(c,path,before,replace=True).status_code==409  # token antigo
    replaced=process(c,path,new,replace=True).json()
    assert replaced["changed"]==1
    assert api(c,path,23,24).json()["totals"]["combined"]=={"credit":20,"debit":510,"balance":-490}
    by_day={r["day"]:r for r in api(c,path,23,24).json()["entries"] if r["kind"]=="automatic"}
    assert by_day["2026-11-24"]["id"]==written["entries"][1]["id"]
    assert by_day["2026-11-23"]["classification"]=="neutral"
    assert [r for r in replaced["entries"] if r["id"]==adjustment["id"]][0]["reason"]==adjustment["reason"]
    with connect(config.database) as db:
        rows=db.execute("SELECT * FROM timebank_audit ORDER BY id").fetchall()
        assert [r["action"] for r in rows]==["reconcile","adjust","adjust","adjust","reconcile"]
        diff=json.loads(rows[-1]["changes"])
        assert len(diff)==1 and diff[0]["before"]["minutes"]==60 and diff[0]["after"]["minutes"]==0
        assert rows[-1]["actor"]=="write" and rows[-1]["reason"]=="Cartão revisado"


def test_scope_and_race_on_repeat_avoid_double_charging(setup):
    config,c=setup; emp,_=enroll(c); path=ROOT+emp+"/time-bank"
    with connect(config.database) as db:
        db.execute("INSERT INTO membership VALUES ('write',2,'operator')")
        other=db.execute("INSERT INTO employee(company_id,name,identifier,admitted) VALUES(2,'Outro',?,'2026-11-23')",(EMP,)).lastrowid
    wrong=path.replace("/companies/1","/companies/2")
    assert api(c,wrong,23,23,role="write").status_code==404
    p=api(c,path,23,23).json()
    assert process(c,wrong,p).status_code==404
    assert manual(c,wrong).status_code==404
    other_path=f"/companies/2/people/{other}/time-bank"
    assert manual(c,other_path,minutes=25).status_code==201

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(lambda _:process(c,path,p),range(2)))
    assert sorted(r.json()["changed"] for r in responses)==[0,1]
    key=uuid4()
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(lambda _:manual(c,path,key=key),range(2)))
    assert responses[0].json()==responses[1].json()
    assert api(c,path,23,23).json()["totals"]["combined"]["balance"]==-510
    assert api(c,other_path,23,23,role="write").json()["totals"]["combined"]["balance"]==25


def test_range_and_immutable_closing_and_cutoff(setup,monkeypatch):
    _,c=setup; emp,post=enroll(c); path=ROOT+emp+"/time-bank"
    assert api(c,path,18,21).json()["blocked_reason"]=="Intervalo sem dias de vínculo."
    assert api(c,path,24,23).status_code==422
    assert request(c,"GET",path+"?month=2026-11&start=2026-10-31&end=2026-11-24").status_code==422
    assert request(c,"GET",path+"?month=2026-11&start=2026-11-21").status_code==422
    assert manual(c,path,22).status_code==422
    assert manual(c,path,minutes="30").status_code==422
    with monkeypatch.context() as m:
        m.setattr(timebank,"today",lambda db, cid: date(2026,11,26))
        assert api(c,path,23,26).json()["status"]=="blocked"
        assert request(c,"GET",path+"?month=2026-11").json()["end"]=="2026-11-25"
        assert manual(c,path,26).status_code==422

    assert upload(c,punch(1,23,"08:00")).status_code==201
    p=api(c,path,23,24).json()
    assert "ímpar" in p["issues"][0] and process(c,path,p).status_code==409
    # A pendência em 23/11 não impede uma prévia e conciliação só de 24/11.
    assert process(c,path,api(c,path,24,24).json()).status_code==200
    assert upload(c,punch(2,23,"17:00")).status_code==201
    cp=ROOT+emp
    card=request(c,"GET",cp+"/card?month=2026-11").json()
    closed=post(emp+"/close",{"month":"2026-11","expected_hash":card["sha256"]})
    assert closed.status_code==201,closed.text
    cid=closed.json()["id"]
    p=api(c,path,23,23).json()
    assert p["closing"]=={"status":"matches","id":cid}
    assert process(c,path,p).status_code==200
    old=request(c,"GET",cp+f"/closings/{cid}").json()
    assert request(c,"POST","/devices/1/marks/2/review",json={"decision":"ignore","reason":"Revisão posterior"}).status_code==201
    assert api(c,path,24,24).json()["closing"]["status"]=="diverged"
    assert process(c,path,api(c,path,24,24).json(),replace=True).status_code==409
    assert manual(c,path,24,minutes=5).status_code==201
    assert request(c,"GET",cp+f"/closings/{cid}").json()==old



def test_skip_pure_days_off_but_keep_events_and_soonest_company_zone(setup,monkeypatch):
    config,c=setup; emp,post=enroll(c); path=ROOT+emp+"/time-bank"
    assert api(c,path,28,29).json()["blocked_reason"]=="Recorte sem jornada, batidas ou ocorrências."
    assert post("/holidays",{"name":"Folga","day":"2026-11-29"}).status_code==201
    preview=api(c,path,27,29).json()
    assert [x["day"] for x in preview["candidate"]]==["2026-11-27","2026-11-29"]
    assert preview["candidate"][1]["classification"]=="neutral"
    assert process(c,path,preview).json()["changed"]==2
    assert post(emp+"/absences",{"kind":"vacation","start":"2026-11-28","end":"2026-11-28",
                                 "reason":"Férias sintéticas"}).status_code==201
    assert api(c,path,28,28).json()["candidate"][0]["classification"]=="neutral"
    # Às 05:00 UTC, Salvador já virou o dia e Los Angeles ainda não.
    monkeypatch.setattr(timebank,"today",timebank_today)
    monkeypatch.setattr(timebank,"_now",lambda:datetime(2026,11,30,5,tzinfo=timezone.utc))
    with connect(config.database) as db:
        db.execute("INSERT INTO device(company_id,name,timezone) VALUES (1,'Fuso do REP','America/Los_Angeles')")
        assert timebank.today(db,1)==date(2026,11,29)
        assert timebank.today(db,2)==date(2026,11,30)
    assert api(c,path,29,29).json()["status"]=="blocked"
    assert manual(c,path,29).status_code==422
