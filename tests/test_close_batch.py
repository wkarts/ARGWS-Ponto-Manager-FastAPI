from datetime import date

from app import close_batch
from app.db import connect
from test_scheduling import create
from test_web import request, setup, upload

ROOT = "/companies/1/closing-batches"


def populate(c, ident="012345678901", *, schedule=True):
    path=create(c, "2026-11-01", ident)
    number=int(path.split("/")[-1])
    if schedule:
        data={"name":"Horário sintético","effective":"2026-11-01",
              "days":[{"weekday":1,"times":["08:00","12:00"]}]}
        assert request(c,"POST",path+"/schedules",json=data).status_code==201
    return path,number


def body(ids, **kw):
    return dict(month="2026-11",employees=ids,**kw)


def test_preview_commit_replay_and_reports_use_same_snapshot(setup,monkeypatch):
    cfg,c=setup
    monkeypatch.setattr(close_batch,"today",lambda *_:date(2026,12,1))
    a,x=populate(c)
    b,y=populate(c,"012345678902")
    expected=request(c,"GET",a+"/card?month=2026-11").json()["sha256"]
    read=request(c,"POST",ROOT+"/preview","view",json=body([y,x])).json()
    assert [r["employee_id"] for r in read["rows"]]==[x,y] and not read["may_write"]
    assert request(c,"POST",ROOT,"view",json=body([x,y],expected_hash=read["expected_hash"])).status_code==404
    check=request(c,"POST",ROOT+"/preview",json=body([x,y])).json()
    assert check["can_close"] and check["expected_hash"]==read["expected_hash"]
    assert [r["status"] for r in check["rows"]]==["pronto","pronto"]
    first=request(c,"POST",ROOT,json=body([y,x],expected_hash=check["expected_hash"]))
    assert first.status_code==200,first.text
    assert first.json()["created"]==2
    repeat=request(c,"POST",ROOT,json=body([x,y],expected_hash=check["expected_hash"])).json()
    assert repeat["created"]==0
    assert repeat["rows"]==first.json()["rows"]
    with connect(cfg.database) as db:
        count,digest=db.execute("SELECT count(*),min(sha256) FROM closing WHERE employee_id=?",(x,)).fetchone()
        assert count==1 and digest==expected
    report=request(c,"GET","/companies/1/reports/closings?month=2026-11").json()
    assert {r["employee_id"] for r in report["rows"]}=={x,y}


def test_stale_preview_and_one_pending_halt_all_writes(setup,monkeypatch):
    cfg,c=setup
    monkeypatch.setattr(close_batch,"today",lambda *_:date(2026,12,1))
    a,x=populate(c)
    b,y=populate(c,"012345678902",schedule=False)
    prior=request(c,"POST",ROOT+"/preview",json=body([x,y])).json()
    assert not prior["can_close"] and prior["rows"][1]["status"]=="pendencias"
    assert request(c,"POST",ROOT,json=body([x,y],expected_hash=prior["expected_hash"])).status_code==409
    assert not request(c,"POST",ROOT+"/preview",json=body([x])).json()["rows"][0]["issues"]
    okay=request(c,"POST",ROOT+"/preview",json=body([x])).json()
    assert upload(c,b"0000000013021120260800012345678901\r\n").status_code==201
    stale=request(c,"POST",ROOT,json=body([x],expected_hash=okay["expected_hash"]))
    assert stale.status_code==409 and "mudou" in stale.json()["detail"]
    with connect(cfg.database) as db:
        assert db.execute("SELECT count(*) FROM closing").fetchone()[0]==0


def test_company_tampering_future_and_closed_divergence(setup,monkeypatch):
    cfg,c=setup
    a,x=populate(c)
    monkeypatch.setattr(close_batch,"today",lambda *_:date(2026,11,30))
    assert request(c,"POST",ROOT+"/preview",json=body([x])).json()["rows"][0]["status"]=="em_andamento"
    assert request(c,"POST",ROOT+"/preview",json=body([x,x])).status_code==422
    with connect(cfg.database) as db:
        db.execute("INSERT INTO employee(id,company_id,name,identifier,admitted) VALUES(301,2,'Outra','012345678903','2026-11-01')")
    assert request(c,"POST",ROOT+"/preview",json=body([x,301])).status_code==404
    monkeypatch.setattr(close_batch,"today",lambda *_:date(2026,12,1))
    first=request(c,"POST",ROOT+"/preview",json=body([x])).json()
    assert request(c,"POST",ROOT,json=body([x],expected_hash=first["expected_hash"])).status_code==200
    assert upload(c,b"0000000013021120260800012345678901\r\n").status_code==201
    changed=request(c,"POST",ROOT+"/preview",json=body([x])).json()
    assert changed["rows"][0]["status"]=="divergente" and not changed["can_close"]
    with connect(cfg.database) as db:
        db.execute("UPDATE closing SET snapshot='{}' WHERE employee_id=?",(x,))
    integrity=request(c,"POST",ROOT+"/preview",json=body([x])).json()
    assert integrity["rows"][0]["status"]=="integridade" and not integrity["can_close"]
