"""Desktop-derived rule: explicit daily load overrides elapsed planned hours, not the clock."""
import pytest

from test_scheduling import create,read
from test_timecard import ROOT,punch
from test_web import request,setup,upload


def slot(weekday, nominal, hours=None):
    return {"weekday":weekday,"times":hours or ["08:00","12:00"],"nominal_minutes":nominal}


def write(c,p,days,mode="weekly",**extra):
    payload={"name":"Grade sintética","effective":"2026-11-01","mode":mode,"days":days}|extra
    return request(c,"POST",p+"/schedule-rules",json=payload)


def test_nominal_minutes_not_attendance_clock_and_history(setup):
    _,c=setup;p=create(c)
    assert write(c,p,[slot(1,210),slot(2,0),{"weekday":3,"times":["08:00","12:30"]}]).status_code==201
    assert upload(c,punch(1,2,"08:06")+punch(2,2,"11:54")).status_code==201
    rows=read(c,p)
    assert rows[2]["planned"]==["08:00","12:00"]
    assert [rows[2][x] for x in ("expected","worked","balance","extra","late","early")]==[210,228,18,18,6,6]
    assert [rows[i]["expected"] for i in (3,4,9)]==[240,270,210]
    hist=request(c,"GET",p+"/schedule-history","view").json()["schedules"][0]["days"]
    assert hist==[slot(1,210),slot(2,0),{"weekday":3,"times":["08:00","12:30"]}]


def test_holiday_and_monthly_rest_and_vacation_take_precedence(setup):
    _,c=setup;p=create(c)
    assert write(c,p,[slot(1,210),slot(2,225),slot(3,150)],"monthly_rest",
                 rest_weekday=1,rests=2,alternate=True).status_code==201
    assert request(c,"POST",ROOT+"/holidays",json={"day":"2026-11-03","name":"Feriado sintético"}).status_code==201
    assert request(c,"POST",p+"/absences",json={"start":"2026-11-04","end":"2026-11-04","kind":"vacation","reason":"Teste"}).status_code==201
    assert upload(c,punch(1,3,"08:00")+punch(2,3,"09:00")+punch(3,23,"08:00")+punch(4,23,"12:00")).status_code==201
    rows=read(c,p)
    assert [(rows[i]["label"],rows[i]["expected"]) for i in (3,4,9,23)]==[
        ("Feriado sintético",0),("Férias",0),("Folga mensal alternada",0),("Jornada",210)]
    assert rows[3]["extra"]==60 and rows[23]["extra"]==30


def test_credit_from_notice_uses_nominal_not_shifted_endpoints(setup):
    _,c=setup;p=create(c)
    assert write(c,p,[slot(1,450,["08:00","16:00"])]).status_code==201
    assert request(c,"POST",p+"/schedule-notice",json={"start":"2026-11-02","end":"2026-11-02",
        "work_through":"2026-11-02","arrangement":"reduce_end","reason":"Teste sintético"}).status_code==201
    assert upload(c,punch(1,2,"08:00")+punch(2,2,"14:00")).status_code==201
    row=read(c,p)[2]
    assert row["planned"]==["08:00","14:00"]
    assert [row[k] for k in ("expected","worked","notice_credit","balance","late","early")]==[450,360,90,0,0,0]
    assert read(c,p)[9]["expected"]==0


def test_diarista_removes_nominal_only_when_relevant_and_abono_applies_to_nominal(setup):
    _,c=setup;p=create(c)
    assert write(c,p,[slot(1,210),slot(2,220)],"day_worker",weekly_limit=1).status_code==201
    assert upload(c,punch(1,2,"08:00")+punch(2,2,"12:00")).status_code==201
    r=request(c,"POST",p+"/allowances",json={"kind":"minutes","day":"2026-11-09","minutes":100,"reason":"Fictício"})
    assert r.status_code==201,r.text
    rows=read(c,p)
    assert rows[3]["expected"]==0 and "limite semanal" in rows[3]["label"]
    assert rows[9]["expected"]==210 and rows[9]["balance"]==-110
    assert rows[9]["allowance"]["applied_minutes"]==100


@pytest.mark.parametrize("invalid",[-1,1441,30.5,"180",True])
def test_invalid_daily_nominal_values(setup,invalid):
    _,c=setup;p=create(c)
    assert write(c,p,[slot(1,invalid)]).status_code==422


def test_nominal_excluded_from_fixed_overnight_and_rotation(setup):
    _,c=setup;p=create(c)
    assert request(c,"POST",p+"/schedules",json={"name":"Fixa","effective":"2026-11-01","days":[slot(1,210)]}).status_code==422
    assert write(c,p,[slot(1,210,["22:00","06:00"])|{"offsets":[0,1]}],"overnight",
                 timezone="America/Bahia",margin=30).status_code==422
    assert write(c,p,[],"rotation_12x36",timezone="America/Bahia",margin=30,anchor="2026-11-01",
                 rotation={"times":["19:00","07:00"],"offsets":[0,1],"nominal_minutes":710}).status_code==422
