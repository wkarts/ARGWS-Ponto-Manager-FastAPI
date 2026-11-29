from datetime import datetime, timezone

import pytest

from app import overnight, timebank
from app.db import connect
from test_scheduling import create, read
from test_timecard import ROOT
from test_web import setup, request, upload


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    stamp=datetime(2027,1,4,tzinfo=timezone.utc)
    monkeypatch.setattr(overnight,"now_utc",lambda:stamp)
    monkeypatch.setattr(timebank,"_now",lambda:stamp)


def night(c,path,day=6,start="2026-10-31",hours=None,offsets=None,zone="America/Bahia",margin=30,days=None):
    return request(c,"POST",path+"/schedule-rules",json={
        "mode":"overnight","name":"Turno de conferência","effective":start,"timezone":zone,"margin":margin,
        "days":days or [{"weekday":day,"times":hours or ["22:00","06:00"],"offsets":offsets or [0,1]}]})


def afd(i,day,hour,offset=None):
    stamp=f"{day}T{hour}:00{offset}" if offset else datetime.fromisoformat(day).strftime("%d%m%Y")+hour.replace(":","")
    return f"{i:09d}3{stamp}012345678901\r\n".encode()


def test_overnight_month_boundary_break_close_bank_and_report(setup):
    _,c=setup; p=create(c,"2026-10-26")
    assert night(c,p,start="2026-10-26",hours=["22:00","01:00","02:00","06:00"],offsets=[0,1,1,1]).status_code==201
    stamps=[("2026-10-31","22:06"),("2026-11-01","01:00"),("2026-11-01","02:00"),("2026-11-01","05:53")]
    assert upload(c,b"".join(afd(i,d,h) for i,(d,h) in enumerate(stamps,1))).status_code==201
    row=read(c,p,"2026-10")[31]
    assert [row[k] for k in ("expected","worked","balance","late","early")]==[420,407,-13,6,7]
    assert [x["local_day"] for x in row["punches"]]==[d for d,_ in stamps]
    assert [x["nsr"] for x in row["punches"]]==[1,2,3,4]
    assert row["planned_day_offsets"]==[0,1,1,1]
    assert not read(c,p)[1]["punches"]
    prev=request(c,"GET",p+"/card?month=2026-10").json()
    assert prev["card"]["version"]==3 and not prev["card"]["issues"]
    saved=request(c,"POST",p+"/close",json={"month":"2026-10","expected_hash":prev["sha256"]})
    assert saved.status_code==201,saved.text
    export=p+f"/closings/{saved.json()['id']}/csv"
    assert "2026-11-01 05:53" in request(c,"GET",export).content.decode("utf-8-sig")
    oct_bank=request(c,"GET",p+"/time-bank?month=2026-10&start=2026-10-31&end=2026-10-31").json()
    assert [(r["day"],r["minutes"]) for r in oct_bank["candidate"]]==[("2026-10-31",-13)]
    request(c,"POST","/devices/1/marks/4/review",json={"decision":"ignore","reason":"Teste de imutabilidade"})
    assert read(c,p,"2026-10")[31]["inconsistent"]
    assert "2026-11-01 05:53" in request(c,"GET",export).content.decode("utf-8-sig")


def test_manual_own_civil_month_different_company_and_anchor(setup):
    cfg,c=setup; p=create(c,"2026-10-31")
    assert night(c,p).status_code==201
    with connect(cfg.database) as db:
        db.execute("INSERT INTO membership VALUES ('write',2,'operator')")
        db.execute("INSERT INTO establishment_grant SELECT 'write',id,'operator' FROM establishment WHERE company_id=2 AND is_headquarters=1")
    assert upload(c,afd(1,"2026-11-01","06:00"),device=2).status_code==201
    assert upload(c,afd(1,"2026-10-31","22:00")).status_code==201
    assert read(c,p,"2026-10")[31]["worked"]==0
    m={"month":"2026-11","request_key":"overnight-cross-1234",
       "changes":[{"action":"add","day":"2026-11-01","time":"06:00","timezone":"America/Bahia","reason":"Teste entrada manual"}]}
    assert request(c,"POST",p+"/punch-amendments",json=m).status_code==200
    row=read(c,p,"2026-10")[31]
    assert row["worked"]==480 and row["punches"][1]["source"]=="manual" and "nsr" not in row["punches"][1]
    assert not read(c,p)[1]["punches"]


def test_week_boundary_treated_by_shift_and_new_daytime_assignment(setup):
    _,c=setup;p=create(c,"2026-11-29")
    assert night(c,p,7,"2026-11-29").status_code==201
    day={"name":"Expediente","effective":"2026-11-30","days":[{"weekday":1,"times":["10:00","15:00"]}]}
    assert request(c,"POST",p+"/schedules",json=day).status_code==201
    assert upload(c,b"".join(afd(i,d,h) for i,(d,h) in enumerate([
        ("2026-11-29","22:00"),("2026-11-30","06:00"),("2026-11-30","10:00"),("2026-11-30","15:00")],1))).status_code==201
    rows=read(c,p)
    assert rows[29]["worked"]==480 and rows[30]["worked"]==300
    assert not rows[29]["issues"] and not rows[30]["issues"]


def test_ambiguous_across_vigencias_is_not_counted_twice(setup):
    _,c=setup;p=create(c,"2026-10-31")
    assert night(c,p).status_code==201
    assert request(c,"POST",p+"/schedules",json={"name":"Mudança","effective":"2026-11-01","days":[{"weekday":7,"times":["06:00","13:00"]}]}).status_code==201
    assert upload(c,afd(1,"2026-10-31","22:00")+afd(2,"2026-11-01","06:00")).status_code==201
    a,b=read(c,p,"2026-10")[31],read(c,p)[1]
    assert not (a["worked"] or b["worked"])
    assert any("disputa" in s for s in a["issues"]) and any("disputa" in s for s in b["issues"])
    assert [u["nsr"] for u in b["unassigned_punches"]]==[2]
    assert [u["nsr"] for u in a["punches"]]==[1] and not b["punches"]


def test_outside_window_and_context_blocks(setup):
    _,c=setup;p=create(c,"2026-10-31")
    assert night(c,p).status_code==201
    assert upload(c,afd(1,"2026-10-31","22:00")+afd(2,"2026-11-01","06:31")).status_code==201
    a,b=read(c,p,"2026-10")[31],read(c,p)[1]
    assert not (a["worked"] or b["worked"])
    assert any("fora da janela" in s for s in a["issues"]) and b["unassigned_punches"][0]["nsr"]==2
    assert request(c,"POST",ROOT+"/holidays",json={"day":"2026-11-01","name":"Feriado sintético próximo dia"}).status_code==201
    assert any("cruza data" in s for s in read(c,p,"2026-10")[31]["issues"])


def test_real_minutes_at_dst_fall_and_block_implicit_ambiguous_record(setup):
    cfg,c=setup;p=create(c,"2026-10-31")
    with connect(cfg.database) as db:
        db.execute("UPDATE device SET timezone='America/New_York' WHERE id=1")
    assert night(c,p,zone="America/New_York").status_code==201
    assert upload(c,afd(1,"2026-10-31","22:00","-0400")+afd(2,"2026-11-01","06:00","-0500")).status_code==201
    row=read(c,p,"2026-10")[31]
    assert [row[k] for k in ("expected","worked","balance")]==[480,540,60]
    assert not row["issues"]
    for nsr in [2]:
        assert request(c,"POST",f"/devices/1/marks/{nsr}/review",json={"decision":"ignore","reason":"Trocar saída no teste"}).status_code==201
    assert upload(c,afd(3,"2026-11-01","01:30")).status_code==201
    row=read(c,p,"2026-10")[31]
    assert row["worked"]==0 and any("ambígua" in s for s in row["issues"])


def test_explicit_repeated_hm_two_distinct_instants(setup):
    cfg,c=setup;p=create(c,"2026-10-31")
    with connect(cfg.database) as db:
        db.execute("UPDATE device SET timezone='America/New_York' WHERE id=1")
    assert night(c,p,zone="America/New_York",hours=["22:00","00:30","02:30","06:00"],offsets=[0,1,1,1]).status_code==201
    tuples=[("2026-10-31","22:00","-0400"),("2026-11-01","01:30","-0400"),("2026-11-01","01:30","-0500"),("2026-11-01","06:00","-0500")]
    assert upload(c,b"".join(afd(i,d,h,z) for i,(d,h,z) in enumerate(tuples,1))).status_code==201
    row=read(c,p,"2026-10")[31]
    assert row["worked"]==480 and row["expected"]==360 and not row["issues"]
    assert row["punches"][1]["time"]==row["punches"][2]["time"]=="01:30"
    assert row["punches"][1]["utc"]!=row["punches"][2]["utc"]


def test_pending_window_blocks_close_and_bank_even_with_full_pairs(setup,monkeypatch):
    _,c=setup;p=create(c,"2026-10-31")
    assert night(c,p).status_code==201
    # 06:29 in Bahia; the 06:30 end-of-window has not occurred. October 31 is already yesterday for the bank.
    clock=datetime(2026,11,1,9,29,tzinfo=timezone.utc)
    monkeypatch.setattr(overnight,"now_utc",lambda:clock)
    monkeypatch.setattr(timebank,"_now",lambda:clock)
    assert upload(c,afd(1,"2026-10-31","22:00")+afd(2,"2026-11-01","06:00")).status_code==201
    prev=request(c,"GET",p+"/card?month=2026-10").json()
    assert any("ainda não terminou" in s for s in prev["card"]["issues"])
    assert request(c,"POST",p+"/close",json={"month":"2026-10","expected_hash":prev["sha256"]}).status_code==409
    assert request(c,"GET",p+"/time-bank?month=2026-10&start=2026-10-31&end=2026-10-31").json()["status"]=="blocked"
    monkeypatch.setattr(overnight,"now_utc",lambda:datetime(2026,11,1,9,31,tzinfo=timezone.utc))
    assert read(c,p,"2026-10")[31]["worked"]==480


def test_invalid_clock_face_overlap_guard_and_old_endpoint(setup):
    _,c=setup;p=create(c,"2026-10-31")
    assert night(c,p,zone="Não/Nenhum").status_code==422
    assert night(c,p,offsets=[1,0]).status_code==422
    assert night(c,p,hours=["08:00","10:00"],offsets=[0,1]).status_code==422
    assert night(c,p,days=[{"weekday":6,"times":["22:00","06:00"],"offsets":[0,1]},
                           {"weekday":7,"times":["06:00","08:00"],"offsets":[0,0]}]).status_code==422
    assert request(c,"POST",p+"/schedules",json={"name":"Inválida","effective":"2026-10-31","days":[
        {"weekday":6,"times":["22:00","06:00"],"offsets":[0,1]}]}).status_code==422


def test_nonexistent_planned_hour_and_incompatible_source_are_blocked(setup):
    cfg,c=setup;p=create(c,"2026-03-07")
    with connect(cfg.database) as db:
        db.execute("UPDATE device SET timezone='America/New_York' WHERE id=1")
        db.execute("INSERT INTO device(id,company_id,name,timezone) VALUES(3,1,'Outro fuso','America/Bahia')")
    assert night(c,p,start="2026-03-07",zone="America/New_York",hours=["22:00","02:30"]).status_code==201
    assert upload(c,afd(1,"2026-03-07","22:00","-0500")).status_code==201
    assert upload(c,afd(1,"2026-03-08","02:15"),device=3).status_code==201
    row=read(c,p,"2026-03")[7]
    assert row["worked"]==0
    assert any("inexistente" in s for s in row["issues"])
    assert any("fuso divergente" in s for s in row["issues"])
