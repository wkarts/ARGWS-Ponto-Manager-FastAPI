from test_web import setup, request, upload, line
from app.afd import persist
from app.db import connect
from app.timecard import calc

ROOT="/companies/1"
EMP="012345678901"


def punch(i,day,t,worker=EMP):
    return f"{i:09d}3{day:02d}112026{t.replace(':','')}{worker}\r\n".encode()


def enroll(client):
    def post(path,data,role="write"):return request(client,"POST",ROOT+path,role,json=data)
    emp={"identifier":EMP,"name":"Pessoa Sintética","admitted":"2026-11-23"}
    assert post("/people",emp,"view").status_code==404
    r=post("/people",emp)
    assert r.status_code==201,r.text
    assert post("/people",emp).status_code==409
    path="/people/"+str(r.json()["id"])
    schedule={"name":"Comercial","effective":"2026-11-23","days":[{"weekday":i,"times":["08:00","12:00","13:00","17:00"]} for i in range(1,6)]}
    assert post(path+"/schedules",schedule).status_code==201
    assert post(path+"/schedules",schedule).status_code==409
    return path,post


def test_real_month_fixed_absence_holiday_close_snapshot(setup):
    _,c=setup; emp,post=enroll(c)
    assert post("/holidays",{"name":"Feriado local de teste","day":"2026-11-24"}).status_code==201
    for day,kind in ((25,"vacation"),(26,"justified")):
        assert post(emp+"/absences",{"kind":kind,"reason":"Simulação","start":f"2026-11-{day}","end":f"2026-11-{day}"}).status_code==201
    stamps=[(23,"08:06"),(23,"12:00"),(23,"13:00"),(23,"16:54"),(24,"08:00"),(24,"09:00"),(25,"09:00"),(25,"12:00"),(26,"09:00"),(26,"12:00"),(27,"08:00")]
    assert upload(c,b"".join(punch(i,d,h) for i,(d,h) in enumerate(stamps,1))).status_code==201
    read=lambda:request(c,"GET",ROOT+emp+"/card?month=2026-11","view").json()
    before=read();card=before["card"]; days={r["day"]:r for r in card["days"]}
    mon=days["2026-11-23"];assert [mon[k] for k in ("expected","worked","balance","late","early")]==[480,468,-12,6,6]
    assert days["2026-11-24"]["extra"]==60
    assert days["2026-11-25"]["worked"]==0 and len(days["2026-11-25"]["punches"])==2
    assert days["2026-11-26"]["balance"]==0 and days["2026-11-26"]["worked"]==180
    assert days["2026-11-27"]["inconsistent"] and len(card["issues"])==1
    payload=lambda sha:{"month":"2026-11","expected_hash":sha}
    assert post(emp+"/close",payload(before["sha256"])).status_code==409
    assert upload(c,punch(12,27,"17:00")).status_code==201
    assert post(emp+"/close",payload(before["sha256"])).status_code==409
    ok=read();assert not ok["card"]["issues"]
    path=emp+"/close"
    assert post(path,payload(ok["sha256"]),"view").status_code==404
    saved=post(path,payload(ok["sha256"])).json(); assert saved["sha256"]==ok["sha256"]
    assert post(path,payload(ok["sha256"])).json()==saved
    endpoint=ROOT+emp+"/closings/"+str(saved["id"])
    assert request(c,"GET",endpoint.replace("companies/1","companies/2")).status_code==404
    assert request(c,"GET",endpoint+"/csv").content.startswith(b"\xef\xbb\xbfData;")
    assert request(c,"POST","/devices/1/marks/12/review",json={"decision":"ignore","reason":"Teste posterior"}).status_code==201
    assert read()["sha256"]!=saved["sha256"]
    assert request(c,"GET",endpoint).json()["card"]==ok["card"]


def test_missing_rule_and_schedule_validation(setup):
    _,c=setup;emp,post=enroll(c)
    for times in (["22:00","06:00"],["08:00","10:00","18:00"],["08:00","08:00"],["25:00","26:00"]):
        assert post(emp+"/schedules",{"name":"Inválida","effective":"2027-01-01","days":[{"weekday":1,"times":times}]}).status_code==422
    assert post(emp+"/absences",{"kind":"justified","start":"2026-10-10","end":"2026-10-08","reason":"Teste"}).status_code==422
    assert post(emp+"/absences",{"kind":"vacation","start":"2026-11-10","end":"2026-11-18","reason":"Teste"}).status_code==201
    assert post(emp+"/absences",{"kind":"justified","start":"2026-11-18","end":"2026-11-19","reason":"Teste"}).status_code==409
    assert upload(c,punch(1,20,"08:00")).status_code==201
    data=request(c,"GET",ROOT+emp+"/card?month=2026-11").json()["card"]
    assert any("fora do vínculo" in x for x in data["issues"])
    assert request(c,"GET",ROOT+emp+"/card?month=2026-13").status_code==422
    assert calc(["08:00","17:00"],["08:05","16:55"],5,5)["late"]==0
    assert calc(["08:00","17:00"],["08:05","16:55"],5,5)["early"]==0


def test_identical_bytes_keep_both_origins(setup):
    config,c=setup; body=line(1).encode()
    assert upload(c,body).status_code==201
    with connect(config.database) as db:
        dev=db.execute("SELECT * FROM device WHERE id=1").fetchone()
        persist(db,dev,"remoto.txt",body,"worker",advance=True)
    rows=request(c,"GET","/devices/1/afd").json()
    assert len(rows)==2 and {x["origin"] for x in rows}=={"upload","connector"}
    assert len({x["id"] for x in rows})==1


def test_worker_exclusive_transport_even_when_lease_reclaimed(setup):
    from app import worker
    config,c=setup
    with connect(config.database) as db:
        dev=db.execute("SELECT * FROM device WHERE id=1").fetchone()
        worker.enqueue(db,1,"test",100)
    with worker.transport_lock(config,dev) as first:
        assert first
        assert worker.run_once(config,fetch=lambda *_: __import__("pytest").fail("Coleta concorrente"),clock=lambda:100)
        assert request(c,"GET","/devices/1/jobs").json()[0]["status"]=="pending"
    assert worker.run_once(config,fetch=lambda *_:("synthetic.txt",b""),clock=lambda:120)
    assert request(c,"GET","/devices/1/jobs").json()[0]["status"]=="done"
