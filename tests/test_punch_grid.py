from app.db import connect
from test_scheduling import create
from test_web import request, setup, upload


def get(c,path):
    return request(c,"GET",path+"/punch-grid?month=2026-11").json()


def edits(view,*records,nonce="grid-synthetic-key-1"):
    return {"month":"2026-11","request_key":nonce,"expected_hash":view["expected_hash"],
            "timezone":"America/Bahia","reason":"Tratamento sintético documentado",
            "edits":[{"day":d,"slot":s,"time":t} for d,s,t in records]}


def marks(c,day="2026-11-23",*hours,device=1):
    yy,mm,dd=day.split("-")
    return upload(c,b"".join(f"{i:09d}3{dd}{mm}{yy}{hm.replace(':','')}012345678901\r\n".encode()
                  for i,hm in enumerate(hours,1)),device=device)


def test_inline_swap_add_clear_and_same_retry_never_edits_original(setup):
    cfg,c=setup
    p=create(c,"2026-11-01")
    first=marks(c,"2026-11-23","08:01","12:00","13:00","17:02")
    assert first.status_code==201
    g=get(c,p)
    assert g["rows"][22]["marks"][0]["time"]=="08:01"
    command=edits(g,("2026-11-23",1,"08:00"),("2026-11-23",4,None),("2026-11-24",1,"09:30"))
    route=p+"/punch-grid"
    assert request(c,"POST",route,"view",json=command).status_code==404
    applied=request(c,"POST",route,json=command)
    assert applied.status_code==200,applied.text
    assert applied.json()["count"]==4
    assert request(c,"POST",route,json=command).json()==applied.json()
    assert request(c,"POST",route,json=dict(command,reason="Alteração do mesmo identificador")).status_code==409
    rows=get(c,p)["rows"]
    assert [(x["time"],x["source"]) for x in rows[22]["marks"]]==[("08:00","manual"),("12:00","afd"),("13:00","afd")]
    assert [(x["time"],x["source"]) for x in rows[23]["marks"]]==[("09:30","manual")]
    with connect(cfg.database) as db:
        assert [x[0] for x in db.execute("SELECT nsr FROM mark ORDER BY nsr")]==[1,2,3,4]
        assert db.execute("SELECT last_nsr FROM device WHERE id=1").fetchone()[0]==0
        assert db.execute("SELECT count(*) FROM punch_batch").fetchone()[0]==1
    history=request(c,"GET",p+"/punch-amendments?month=2026-11&day=2026-11-23").json()
    assert [x["action"] for x in history["history"][0]["changes"]]==["ignore","ignore","add","add"]


def test_stale_roster_overflow_reversal_and_closed_protection(setup):
    cfg,c=setup;p=create(c,"2026-11-20")
    g=get(c,p)
    assert not g["rows"][18]["active"]
    assert marks(c,"2026-11-23","01:00","02:00","03:00","04:00","05:00","06:00","07:00").status_code==201
    route=p+"/punch-grid"
    response=request(c,"POST",route,json=edits(g,("2026-11-22",1,"08:00")))
    assert response.status_code==409 and "grade mudou" in response.json()["detail"]
    g=get(c,p)
    assert g["rows"][22]["overflow"]==1 and len(g["rows"][22]["marks"])==6
    assert request(c,"POST",route,json=edits(g,("2026-11-22",1,"08:00"),("2026-11-23",1,"01:01"))).status_code==409
    assert request(c,"POST",route,json=edits(g,("2026-11-19",1,"08:00"))).status_code==409
    assert not get(c,p)["rows"][21]["marks"]
    with connect(cfg.database) as db:
        db.execute("INSERT INTO closing(employee_id,month,snapshot,sha256,actor) VALUES(1,'2026-11','{}',?,'fixture')",("e"*64,))
    g=get(c,p)
    assert g["closed"] and request(c,"POST",route,json=edits(g,("2026-11-22",1,"08:00"))).status_code==409
    with connect(cfg.database) as db:
        assert db.execute("SELECT count(*) FROM manual_punch").fetchone()[0]==0


def test_invalid_cell_same_time_conflict_rolls_all_and_no_cross_company_data(setup):
    cfg,c=setup
    p=create(c,"2026-11-01")
    with connect(cfg.database) as db:
        db.execute("INSERT INTO membership VALUES('write',2,'operator')")
        db.execute("INSERT INTO establishment_grant SELECT 'write',id,'operator' FROM establishment WHERE company_id=2")
    assert marks(c,"2026-11-23","04:00",device=2).status_code==201
    assert marks(c,"2026-11-23","08:00","12:00").status_code==201
    truth=get(c,p)
    assert [x["time"] for x in truth["rows"][22]["marks"]]==["08:00","12:00"]
    dest=p+"/punch-grid"
    assert request(c,"GET",dest.replace("/companies/1","/companies/2")+"?month=2026-11").status_code==404
    assert request(c,"POST",dest,json=edits(truth,("2026-11-23",1,"12:00"),("2026-11-23",4,"16:00"))).status_code==409
    assert get(c,p)==truth
    assert request(c,"POST",dest,json=edits(truth,("2026-11-23",1,"08:00"))).status_code==422
    assert request(c,"POST",dest,json=edits(truth,("2026-11-23",1,"07:55"),("2026-11-23",1,"07:50"))).status_code==422
    swap=request(c,"POST",dest,json=edits(truth,("2026-11-23",1,"12:00"),("2026-11-23",2,"08:00")))
    assert swap.status_code==200,swap.text
    assert [x["time"] for x in get(c,p)["rows"][22]["marks"]]==["08:00","12:00"]
