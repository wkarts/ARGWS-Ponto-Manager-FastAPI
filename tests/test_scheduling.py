"""Synthetic contracts, no connector/network/live clock."""
from datetime import date
import pytest

from app.db import connect
from app.scheduling import rest_on
from test_web import setup, request, upload
from test_timecard import ROOT, EMP, enroll, punch


def create(c,admitted="2026-11-01",worker=EMP):
    r=request(c,"POST",ROOT+"/people",json={"identifier":worker,"name":"Sintética","admitted":admitted})
    assert r.status_code==201,r.text
    return ROOT+"/people/"+str(r.json()["id"])


def rule(c, path, mode, days, start="2026-11-01", **opts):
    return request(c,"POST",path+"/schedule-rules",json={
        "name":"Regra "+mode,"effective":start,"mode":mode,"days":[{"weekday":k,"times":v} for k,v in days.items()],**opts})


def read(c,path,month="2026-11"):
    result=request(c,"GET",path+"/card?month="+month)
    assert result.status_code==200,result.text
    return {int(d["day"][-2:]):d for d in result.json()["card"]["days"]}


def test_v1_golden_and_v2_history_delimiters(setup):
    _,c=setup;p,post=enroll(c);path=ROOT+p
    def sha():return request(c,"GET",path+"/card?month=2026-11").json()["sha256"]
    # Calculated separately against the original fixed-only implementation.
    assert sha()=="f6890d67c52ed9b971dce059358ec7786434e5f3dca24926bb9b5c6ae0eb4294"
    assert rule(c,path,"weekly",{1:["08:00","12:00"]},"2026-12-01").status_code==201
    assert sha()=="f6890d67c52ed9b971dce059358ec7786434e5f3dca24926bb9b5c6ae0eb4294"
    assert post(p+"/schedules",{"name":"Conflito","effective":"2026-12-01","days":[{"weekday":1,"times":["08:00","12:00"]}]}).status_code==409
    hist=request(c,"GET",path+"/schedule-history","view").json()
    assert [r["mode"] for r in hist["schedules"]]==["weekly","fixed"]
    assert read(c,path,"2026-12")[7]["expected"]==240


@pytest.mark.parametrize("rests,alt,expected",[(1,True,[2]),(2,True,[2,4]),(3,True,[1,3,5]),(4,True,[1,2,3,4]),(3,False,[1,2,3])])
def test_monthly_occurrences(rests,alt,expected):
    # November 2026 has five Mondays, including the 30th.
    assert [i for i in range(1,6) if rest_on(date(2026,11,2+7*(i-1)),{"rests":rests,"alternate":alt})]==expected


def test_monthly_holiday_attendance_and_review(setup):
    _,c=setup;p=create(c)
    r=rule(c,p,"monthly_rest",{1:["08:00","12:00"],2:["10:00","11:00"]},rest_weekday=1,rests=2,alternate=True)
    assert r.status_code==201,r.text
    request(c,"POST",ROOT+"/holidays",json={"name":"Feriado de teste","day":"2026-11-09"})
    days=read(c,p)
    assert [(days[d]["expected"],days[d]["label"]) for d in (2,9,23,30)]==[(240,"Jornada"),(0,"Folga mensal alternada"),(0,"Folga mensal alternada"),(240,"Jornada")]
    assert upload(c,punch(1,9,"08:00")+punch(2,9,"09:00")+punch(3,23,"08:00")+punch(4,23,"09:00")).status_code==201
    days=read(c,p)
    assert (days[9]["label"],days[9]["extra"])==("Feriado de teste",60)
    assert days[23]["balance"]==-180
    for nsr in [3,4]:
        request(c,"POST",f"/devices/1/marks/{nsr}/review",json={"decision":"ignore","reason":"Descartada pelo operador"})
    assert read(c,p)[23]["expected"]==0


def test_week_boundary_and_isolation(setup):
    cfg,c=setup; p=create(c,"2026-10-15")
    assert rule(c,p,"day_worker",{1:["08:00","12:00"],7:["08:00","12:00"]},"2026-10-15",weekly_limit=1).status_code==201
    assert read(c,p)[1]["expected"]==240
    # Candidate October 26 contributes to the week ending November 1; same NSR and identifier in another company cannot contribute.
    with connect(cfg.database) as db:
        db.execute("INSERT INTO membership VALUES ('write',2,'operator')")
        db.execute("INSERT INTO establishment_grant SELECT 'write',id,'operator' FROM establishment WHERE company_id=2 AND is_headquarters=1")
    raw=b"0000000013261020260800012345678901\r\n0000000023261020261200012345678901\r\n"
    assert upload(c,raw,device=2).status_code==201
    assert read(c,p)[1]["expected"]==240
    assert upload(c,raw).status_code==201
    assert read(c,p)[1]["expected"]==0
    assert request(c,"GET",p.replace("companies/1","companies/2")+"/schedule-history").status_code==404
    assert request(c,"POST",p+"/schedule-rules","view",json={"name":"Negada","mode":"weekly","effective":"2027-01-01","days":[{"weekday":1,"times":["08:00","12:00"]}]}).status_code==404


def test_fixed_diarista_not_erased_by_other_workday(setup):
    _,c=setup;p=create(c)
    assert rule(c,p,"day_worker",{1:["08:00","12:00"]},weekly_limit=1).status_code==201
    assert upload(c,punch(1,3,"08:00")+punch(2,3,"12:00")).status_code==201
    days=read(c,p)
    assert days[2]["balance"]==-240 and days[3]["balance"]==240


def test_notice_preserves_contract_credit_and_post_end(setup):
    _,c=setup;p=create(c); spec={i:["08:00","12:00","13:00","17:00"] for i in range(1,6)}
    assert rule(c,p,"weekly",spec).status_code==201
    notice=dict(start="2026-11-02",end="2026-11-06",work_through="2026-11-04",arrangement="reduce_end",reason="Regra sintética")
    url=p+"/schedule-notice"
    assert request(c,"POST",url,"view",json=notice).status_code==404
    assert request(c,"POST",url,json=notice).status_code==201
    assert request(c,"POST",url,json=notice).status_code==409
    assert request(c,"POST",ROOT+"/holidays",json={"name":"Feriado sintético","day":"2026-11-03"}).status_code==201
    assert upload(c,b"".join(punch(i,d,t) for i,(d,t) in enumerate([(2,"08:05"),(2,"12:00"),(2,"13:00"),(2,"14:54"),(5,"08:00"),(5,"10:00"),(9,"08:00"),(9,"10:00")],1))).status_code==201
    rows=read(c,p)
    # 349 worked + 120 credit - 480 = -11; endpoint is 15:00, outside tolerance by 6.
    assert [rows[2][k] for k in ("expected","worked","notice_credit","balance","late","early")]==[480,349,120,-11,0,6]
    assert rows[2]["planned"][-1]=="15:00" and rows[3]["notice_credit"]==0 and rows[3]["label"]=="Feriado sintético"
    assert [rows[5][k] for k in ("expected","worked","notice_credit","balance")]==[480,120,360,0]
    assert rows[6]["expected"]==rows[6]["notice_credit"]==480 and not rows[6]["planned"]
    assert rows[9]["expected"]==0 and rows[9]["issues"]


def test_notice_overlaps_interval_and_missing_pairs(setup):
    _,c=setup;p=create(c)
    schedule={1:["11:00","12:00","13:00","17:00"],2:["08:00","12:00","13:00","17:00"]}
    assert rule(c,p,"weekly",schedule).status_code==201
    assert request(c,"POST",p+"/schedule-notice",json=dict(start="2026-11-02",end="2026-11-27",work_through="2026-11-16",arrangement="reduce_start",reason="teste")).status_code==201
    assert request(c,"POST",p+"/absences",json={"kind":"vacation","start":"2026-11-04","end":"2026-11-05","reason":"teste"}).status_code==201
    assert upload(c,punch(1,3,"10:00")+punch(2,3,"17:00")).status_code==201
    rows=read(c,p)
    assert "cruza um intervalo" in rows[2]["issues"][0]
    assert rows[3]["planned"][0]=="10:00" and "Intervalo previsto" in rows[3]["issues"][0]
    assert rows[4]["label"]=="Férias" and "sobreposição" in rows[4]["issues"][0]
    preview=request(c,"GET",p+"/card?month=2026-11").json()
    assert request(c,"POST",p+"/close",json={"month":"2026-11","expected_hash":preview["sha256"]}).status_code==409


def test_unsupported_and_out_of_range_rejected(setup):
    _,c=setup;p=create(c)
    week={1:["08:00","17:00"]}
    for mode,days,opts in [("12x36",week,{}),("weekly",{1:["22:00","06:00"]},{}),("weekly",week,{"alternate":True}),
                           ("monthly_rest",week,{"rests":2,"rest_weekday":2}),("day_worker",week,{}),("weekly",week,{"tolerance_interval":5})]:
        assert rule(c,p,mode,days,**opts).status_code==422
    assert rule(c,p,"weekly",week,"2026-10-31").status_code==422
    notice=dict(start="2026-11-02",end="2026-11-03",work_through="2026-11-06",arrangement="worked",reason="Teste")
    assert request(c,"POST",p+"/schedule-notice",json=notice).status_code==422


def test_device_offset_and_time_zone_guard(setup):
    cfg,c=setup;p=create(c)
    assert rule(c,p,"weekly",{7:["00:30","03:30"]}).status_code==201
    with connect(cfg.database) as db:
        db.execute("UPDATE device SET timezone='America/New_York' WHERE id=1")
        db.execute("INSERT INTO device(id,company_id,name,timezone) VALUES (3,1,'Outro','America/Bahia')")
    assert upload(c,punch(1,1,"00:30")+punch(2,1,"03:30")).status_code==201
    assert any("deslocamento UTC" in s for s in read(c,p)[1]["issues"])
    assert upload(c,punch(1,1,"05:00"),device=3).status_code==201
    assert any("Fusos distintos" in s for s in read(c,p)[1]["issues"])


def test_partial_external_week_never_silently_settles(setup):
    _,c=setup;p=create(c,"2026-10-20")
    assert rule(c,p,"day_worker",{1:["08:00","12:00"],7:["08:00","12:00"]},"2026-10-20",weekly_limit=1).status_code==201
    assert upload(c,b"0000000013261020260800012345678901\r\n").status_code==201
    row=read(c,p)[1]
    assert row["expected"]==0 and any("dias de origem" in issue for issue in row["issues"])


def test_manual_pair_outside_month_is_scoped_and_reversible(setup):
    _,c=setup;p=create(c,"2026-10-20")
    assert rule(c,p,"day_worker",{1:["08:00","12:00"],7:["08:00","12:00"]},"2026-10-20",weekly_limit=1).status_code==201
    before=read(c,p)[1]
    assert before["expected"]==240
    changes=[dict(action="add",day="2026-10-26",time=t,timezone="America/Bahia",reason="Ensaio") for t in ["08:00","12:00"]]
    call=lambda key,ops:request(c,"POST",p+"/punch-amendments",json={"month":"2026-10","request_key":key,"changes":ops})
    assert call("jornada-cross-add-001",changes).status_code==200
    assert read(c,p)[1]["expected"]==0
    marks=read(c,p,"2026-10")[26]["punches"]
    assert all(set(m)=={"time","source","manual_id"} and m["source"]=="manual" for m in marks)
    assert call("jornada-cross-void-001",[dict(action="void",manual_id=m["manual_id"],reason="Retificação de teste") for m in marks]).status_code==200
    assert read(c,p)[1]==before
