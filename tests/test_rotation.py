"""Synthetic 12×36 cases by civil start date; no legal/payroll assertions."""
from datetime import datetime, timezone

import pytest

from app import overnight, timebank
from app.db import connect
from test_overnight import afd
from test_scheduling import create, read
from test_timecard import ROOT
from test_web import request, setup, upload


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    clock=datetime(2027,2,1,tzinfo=timezone.utc)
    monkeypatch.setattr(overnight,"now_utc",lambda:clock)
    monkeypatch.setattr(timebank,"_now",lambda:clock)


def spec(**changes):
    return dict({"mode":"rotation_12x36","name":"Equipe sintética A","effective":"2026-10-31",
                 "anchor":"2026-10-31","timezone":"America/Bahia","margin":30,
                 "rotation":{"times":["19:00","07:00"],"offsets":[0,1]}},**changes)


def post(c,path,role="write",**changes):
    return request(c,"POST",path+"/schedule-rules",role,json=spec(**changes))


def import_marks(c,*stamps,device=1):
    return upload(c,b"".join(afd(i,*stamp) for i,stamp in enumerate(stamps,1)),device=device)


def test_real_night_sequence_across_month_week_with_break_close_and_bank(setup):
    cfg,c=setup;p=create(c,"2026-10-30")
    # The cycle starts before the rule is entered. Friday's existing schedule is preserved.
    assert request(c,"POST",p+"/schedules",json={"name":"Expediente","effective":"2026-10-30",
                    "days":[{"weekday":5,"times":["10:00","12:00"]}]}).status_code==201
    assert post(c,p,rotation={"times":["19:00","01:00","02:00","07:00"],"offsets":[0,1,1,1]}).status_code==201
    stamps=[("2026-10-31","19:06"),("2026-11-01","01:00"),("2026-11-01","02:00"),("2026-11-01","07:00"),
            ("2026-11-02","19:00"),("2026-11-03","01:00"),("2026-11-03","02:00"),("2026-11-03","07:00")]
    assert import_marks(c,*stamps).status_code==201
    oct=read(c,p,"2026-10");nov=read(c,p)
    assert oct[30]["expected"]==120 and "rotation_day" not in oct[30]
    night=oct[31]
    assert [night[k] for k in ("expected","worked","balance","late")]==[660,654,-6,6]
    assert night["rotation_day"]=="plantao" and night["rotation_anchor"]=="2026-10-31"
    assert [x["local_day"] for x in night["punches"]]==[d for d,_ in stamps[:4]]
    assert [nov[i]["rotation_day"] for i in (1,2,3,4)]==["folga","plantao","folga","plantao"]
    assert not nov[1]["punches"] and not nov[3]["punches"]
    assert nov[2]["worked"]==660
    assert nov[4]["expected"]==660 and nov[4]["worked"]==0
    card=request(c,"GET",p+"/card?month=2026-10").json()
    assert card["card"]["version"]==5 and not card["card"]["issues"]
    saved=request(c,"POST",p+"/close",json={"month":"2026-10","expected_hash":card["sha256"]})
    assert saved.status_code==201,saved.text
    assert "2026-11-01 07:00" in request(c,"GET",p+f"/closings/{saved.json()['id']}/csv").content.decode("utf-8-sig")
    bank=request(c,"GET",p+"/time-bank?month=2026-10&start=2026-10-31&end=2026-10-31").json()
    assert [(r["day"],r["minutes"]) for r in bank["candidate"]]==[("2026-10-31",-6)]
    with connect(cfg.database) as db:
        assert db.execute("SELECT count(*) FROM mark").fetchone()[0]==8
        assert db.execute("SELECT last_nsr FROM device WHERE id=1").fetchone()[0]==0


def test_daytime_cycle_anchor_previous_month_then_change_vigency(setup):
    _,c=setup;p=create(c,"2026-10-01")
    day={"times":["07:00","19:00"],"offsets":[0,0]}
    assert post(c,p,effective="2026-11-01",anchor="2026-10-30",rotation=day).status_code==201
    assert post(c,p,effective="2026-11-03",anchor="2026-11-02",rotation=day).status_code==201
    assert import_marks(c,("2026-11-01","07:00"),("2026-11-01","19:00")).status_code==201
    nov=read(c,p)
    assert nov[1]["worked"]==720 and nov[1]["planned_day_offsets"]==[0,0]
    assert [nov[i]["rotation_day"] for i in range(1,5)]==["plantao","folga","folga","plantao"]
    assert nov[2]["rotation_anchor"]=="2026-10-30" and nov[3]["rotation_anchor"]=="2026-11-02"
    history=request(c,"GET",p+"/schedule-history","view").json()["schedules"]
    assert history[1]["rotation"]==day and history[1]["days"]==[]
    assert request(c,"GET",p.replace("/companies/1","/companies/2")+"/schedule-history").status_code==404
    assert post(c,p,"view",effective="2027-02-01").status_code==404


def test_off_day_unassigned_without_poisoning_previous_shift_and_isolation(setup):
    cfg,c=setup;p=create(c,"2026-10-31")
    assert post(c,p).status_code==201
    with connect(cfg.database) as db:
        db.execute("INSERT INTO membership VALUES('write',2,'operator')")
        db.execute("INSERT INTO establishment_grant SELECT 'write',id,'operator' FROM establishment WHERE company_id=2 AND is_headquarters=1")
    assert import_marks(c,("2026-11-01","07:00"),device=2).status_code==201
    assert import_marks(c,("2026-10-31","19:00"),("2026-11-01","07:00"),("2026-11-01","13:00"),
                       ("2026-11-01","14:00")).status_code==201
    start=read(c,p,"2026-10")[31];rest=read(c,p)[1]
    assert start["worked"]==720 and not start["issues"] and [x["device"] for x in start["punches"]]==[1,1]
    assert rest["inconsistent"] and rest["worked"]==0 and rest["expected"]==0 and not rest["punches"]
    assert [x["nsr"] for x in rest["unassigned_punches"]]==[3,4]
    assert "Batida em folga" in rest["issues"][0]
    nov=request(c,"GET",p+"/card?month=2026-11").json()
    assert request(c,"POST",p+"/close",json={"month":"2026-11","expected_hash":nov["sha256"]}).status_code==409


def test_wait_for_window_and_hold_holidays_and_notice(setup,monkeypatch):
    _,c=setup;p=create(c,"2026-10-31")
    assert post(c,p).status_code==201
    assert import_marks(c,("2026-10-31","19:00"),("2026-11-01","07:00")).status_code==201
    clock=datetime(2026,11,1,10,30,tzinfo=timezone.utc)
    monkeypatch.setattr(overnight,"now_utc",lambda:clock)
    a=read(c,p,"2026-10")[31]
    assert a["inconsistent"] and "Janela de registro do turno ainda não terminou" in a["issues"]
    monkeypatch.setattr(overnight,"now_utc",lambda:datetime(2026,11,1,10,31,tzinfo=timezone.utc))
    assert read(c,p,"2026-10")[31]["worked"]==720
    assert request(c,"POST",ROOT+"/holidays",json={"day":"2026-10-31","name":"Feriado sintético"}).status_code==201
    a=read(c,p,"2026-10")[31]
    assert a["inconsistent"] and any("feriado" in x for x in a["issues"]) and not a["worked"]
    assert request(c,"POST",p+"/schedule-notice",json={
        "start":"2026-11-02","end":"2026-11-20","work_through":None,
        "arrangement":"paid_release","reason":"Teste afastamento"}).status_code==201
    assert any("Aviso prévio" in x for x in read(c,p)[2]["issues"])


def test_nominal_hours_not_elapsed_when_timezone_changes(setup):
    cfg,c=setup;p=create(c,"2026-10-31")
    with connect(cfg.database) as db:
        db.execute("UPDATE device SET timezone='America/New_York' WHERE id=1")
    assert post(c,p,timezone="America/New_York").status_code==201
    assert import_marks(c,("2026-10-31","19:00","-0400"),("2026-11-01","07:00","-0500")).status_code==201
    row=read(c,p,"2026-10")[31]
    assert [row[k] for k in ("expected","worked","balance")]==[720,780,60]
    assert not row["issues"]


@pytest.mark.parametrize("invalid",[
    {"anchor":None},{"anchor":"2026-11-01"},{"timezone":"UTC/No"},
    {"days":[{"weekday":6,"times":["07:00","19:00"]}]},
    {"rotation":{"times":["19:00","06:00"],"offsets":[0,1]}},
    {"rotation":{"times":["19:00","07:00"],"offsets":[0,0]}},
    {"rotation":{"times":["07:00","12:00","12:00","19:00"],"offsets":[0,0,0,0]}},
    {"rotation":{"times":["07:00","19:00"],"offsets":[0,"0"]}},
    {"weekly_limit":2},
])
def test_incomplete_or_ambiguous_rotation_is_not_saved(setup,invalid):
    _,c=setup;p=create(c,"2026-10-31")
    assert post(c,p,**invalid).status_code==422
    assert not request(c,"GET",p+"/schedule-history").json()["schedules"]
