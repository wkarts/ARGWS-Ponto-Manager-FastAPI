from datetime import datetime, timezone
from base64 import b64decode, b64encode
from hashlib import sha256

from app import timebank
from app.db import connect
from test_scheduling import create,read
from test_timecard import punch,ROOT
from test_web import setup,request,upload


def fixture(client):
    path=create(client,"2026-11-23")
    schedule={"name":"Semana de teste","effective":"2026-11-23",
              "days":[{"weekday":i,"times":["08:00","12:00","13:00","17:00"]} for i in range(1,6)]}
    assert request(client,"POST",path+"/schedules",json=schedule).status_code==201
    return path


def create_allowance(c,path,day,kind="minutes",minutes=30,role="write",**extra):
    return request(c,"POST",path+"/allowances",role,json={
        "day":f"2026-11-{day:02d}","kind":kind,
        **({"minutes":minutes} if kind=="minutes" or minutes is not None else {}),
        "reason":"Conferência sintética",**extra})


def test_partial_integral_and_no_invented_hours_or_credit(setup,monkeypatch):
    _,c=setup; p=fixture(c)
    monkeypatch.setattr(timebank,"_now",lambda:datetime(2026,12,1,5,tzinfo=timezone.utc))
    stamps=[(23,"08:20"),(23,"12:00"),(23,"13:00"),(23,"16:20"),
            (24,"08:20"),(24,"12:00"),(24,"13:00"),(24,"16:20"),
            (26,"07:50"),(26,"12:00"),(26,"13:00"),(26,"17:15")]
    assert upload(c,b"".join(punch(i,d,t) for i,(d,t) in enumerate(stamps,1))).status_code==201
    for d,kind,minutes in [(23,"minutes",30),(24,"minutes",100),(25,"day",None),(26,"day",None),(28,"minutes",40)]:
        r=create_allowance(c,p,d,kind,minutes);assert r.status_code==201,r.text
    rows=read(c,p)
    assert [rows[23][k] for k in ("expected","worked","balance","late","early","extra")]==[480,420,-30,20,40,0]
    assert rows[23]["allowance"]["accounted_worked"]==450
    assert rows[24]["worked"]==420 and rows[24]["balance"]==rows[24]["late"]==rows[24]["early"]==0
    assert rows[24]["allowance"]["applied_minutes"]==60
    assert rows[25]["worked"]==0 and not rows[25]["punches"] and rows[25]["allowance"]["applied_minutes"]==480
    assert rows[26]["extra"]==25 and rows[26]["allowance"]["state"]=="no_deficit"
    assert rows[28]["allowance"]["state"]=="no_deficit" and not rows[28]["expected"]
    bank=request(c,"GET",p+"/time-bank?month=2026-11&start=2026-11-23&end=2026-11-23").json()
    assert bank["candidate"][0]["minutes"]==-30


def test_no_stacking_and_odd_marks_still_block(setup):
    _,c=setup;p=fixture(c)
    absence=lambda day,kind:request(c,"POST",p+"/absences",json={"kind":kind,"start":day,"end":day,"reason":"Teste"})
    assert absence("2026-11-23","justified").status_code==201
    assert create_allowance(c,p,23).status_code==409
    assert create_allowance(c,p,24).status_code==201
    assert absence("2026-11-24","vacation").status_code==201
    assert create_allowance(c,p,25,"day",None).status_code==201
    assert upload(c,punch(1,25,"08:00")).status_code==201
    rows=read(c,p)
    assert rows[24]["allowance"]["state"]=="blocked" and rows[24]["allowance"]["applied_minutes"]==0
    assert rows[25]["allowance"]["state"]=="blocked" and rows[25]["issues"]
    assert rows[25]["balance"]==-480
    snapshot=request(c,"GET",p+"/card?month=2026-11").json()
    assert request(c,"POST",p+"/close",json={"month":"2026-11","expected_hash":snapshot["sha256"]}).status_code==409


def test_void_history_duplicate_scope_and_immutable_closing(setup):
    cfg,c=setup;p=fixture(c)
    h=lambda:request(c,"GET",p+"/allowances?month=2026-11","view").json()
    card=lambda:request(c,"GET",p+"/card?month=2026-11","view").json()
    original=card()["sha256"]
    r=create_allowance(c,p,23)
    ident=r.json()["id"]
    with connect(cfg.database) as db:
        db.execute("INSERT INTO membership VALUES ('write',2,'operator')")
    assert request(c,"GET",p.replace("companies/1","companies/2")+"/allowances?month=2026-11").status_code==404
    assert create_allowance(c,p,23).status_code==409
    assert create_allowance(c,p,24,role="view").status_code==404
    void=p+f"/allowances/{ident}/void"
    assert request(c,"POST",void,json={"reason":"Dia corrigido"}).status_code==200
    assert card()["sha256"]==original and h()["allowances"][0]["void_reason"]=="Dia corrigido"
    assert h()["allowances"][0]["void_actor"]=="write"
    assert request(c,"POST",void,json={"reason":"Reenvio"}).status_code==409
    new=create_allowance(c,p,23,"day",None).json()["id"]
    snapshot=card()
    assert snapshot["card"]["version"]==4 and snapshot["sha256"]!=original
    r=request(c,"POST",p+"/close",json={"month":"2026-11","expected_hash":snapshot["sha256"]})
    assert r.status_code==201,r.text
    assert h()["closed"]
    csv=request(c,"GET",p+f"/closings/{r.json()['id']}/csv").content.decode("utf-8-sig")
    assert "Abonado (min)" in csv.splitlines()[0]
    assert next(row for row in csv.splitlines() if row.startswith("2026-11-23;")).endswith(";480")
    assert create_allowance(c,p,24).status_code==409
    assert request(c,"POST",p+f"/allowances/{new}/void",json={"reason":"Fechado"}).status_code==409
    assert card()["sha256"]==snapshot["sha256"]


def test_reject_period_zero_or_substitute_time(setup):
    _,c=setup;p=fixture(c)
    for kind,minutes in (("minutes",0),("minutes",1441),("minutes",True),("minutes","20"),("day",20),("minutes",None)):
        assert create_allowance(c,p,23,kind,minutes).status_code==422
    assert create_allowance(c,p,22).status_code==422
    assert create_allowance(c,p,23,end="2026-11-24").status_code==422
    assert create_allowance(c,p,23,reason="   ").status_code==422


def test_overnight_allowance_uses_start_day_not_next_competence(setup,monkeypatch):
    from app import overnight
    from test_overnight import afd,night
    _,c=setup;p=create(c,"2026-10-31")
    monkeypatch.setattr(overnight,"now_utc",lambda:datetime(2026,12,1,5,tzinfo=timezone.utc))
    assert night(c,p).status_code==201
    assert upload(c,afd(1,"2026-10-31","22:00")+afd(2,"2026-11-01","05:30")).status_code==201
    assert create_allowance(c,p,1,"day",None).status_code==201
    assert read(c,p)[1]["allowance"]["state"]=="no_deficit"
    assert read(c,p,"2026-10")[31]["balance"]==-30
    r=request(c,"POST",p+"/allowances",json={"day":"2026-10-31","kind":"day","reason":"Teste"})
    assert r.status_code==201
    row=read(c,p,"2026-10")[31]
    assert row["worked"]==450 and row["balance"]==0 and row["allowance"]["applied_minutes"]==30
    assert not read(c,p)[1]["punches"]


PNG_FIXTURE="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a2ioAAAAASUVORK5CYII="


def test_evidence_is_private_append_only_and_not_in_card(setup):
    cfg,c=setup;p=fixture(c)
    proof={"filename":"Comprovante sintético.png","content_b64":PNG_FIXTURE}
    raw=b64decode(PNG_FIXTURE)
    saved=create_allowance(c,p,23,evidence=proof)
    assert saved.status_code==201,saved.text
    id_=saved.json()["id"]
    path=f"{p}/allowances/{id_}/evidence"
    # Another employee of the same company, and a grant to a different company, cannot open this file.
    other=create(c,"2026-11-23","012345678902")
    with connect(cfg.database) as db:
        db.execute("INSERT INTO membership VALUES ('write',2,'operator')")
    for attempt,role in ((path,"view"),(path.replace(p,other),"write"),(path.replace("/companies/1","/companies/2"),"write")):
        assert request(c,"GET",attempt,role).status_code==404
    assert "evidence" not in request(c,"GET",p+"/allowances?month=2026-11","view").json()["allowances"][0]
    summary=request(c,"GET",p+"/allowances?month=2026-11").json()["allowances"][0]["evidence"]
    assert summary=={"filename":proof["filename"],"media_type":"image/png","bytes":len(raw),"sha256":sha256(raw).hexdigest()}
    response=request(c,"GET",path)
    assert response.status_code==200 and response.content==raw
    assert response.headers["content-type"]=="application/octet-stream"
    assert "attachment;" in response.headers["content-disposition"] and "%C3%A9" in response.headers["content-disposition"]
    assert response.headers["cache-control"]=="no-store" and response.headers["x-content-type-options"]=="nosniff"
    with connect(cfg.database) as db:
        assert db.execute("SELECT actor FROM allowance_evidence_access").fetchone()["actor"]=="write"
        assert db.execute("SELECT count(*) FROM allowance_evidence_access").fetchone()[0]==1
    assert request(c,"POST",f"{p}/allowances/{id_}/void",json={"reason":"Ajuste de bancada"}).status_code==200
    assert request(c,"GET",path).content==raw
    card=request(c,"GET",p+"/card?month=2026-11").json()
    assert proof["filename"] not in str(card) and PNG_FIXTURE not in str(card)
    with connect(cfg.database) as db:
        db.execute("UPDATE allowance_evidence SET content=x'0102' WHERE allowance_id=?",(id_,))
    assert request(c,"GET",path).status_code==409


def test_invalid_evidence_rejects_entire_allowance(setup):
    cfg,c=setup;p=fixture(c)
    for name,proof in [("../teste.png",PNG_FIXTURE),("controle\n.png",PNG_FIXTURE),("falso.pdf",PNG_FIXTURE),
        ("vazio.png",""),("invalido.png","?¿"),("grande.png",b64encode(b"x"*(2*1024*1024+1)).decode())]:
        r=create_allowance(c,p,23,evidence={"filename":name,"content_b64":proof})
        assert r.status_code==422,r.text
        assert proof not in r.text if proof else True
    with connect(cfg.database) as db:
        assert db.execute("SELECT count(*) FROM daily_allowance").fetchone()[0]==0
        assert db.execute("SELECT count(*) FROM allowance_evidence").fetchone()[0]==0
