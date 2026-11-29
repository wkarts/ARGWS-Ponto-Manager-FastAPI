import csv
import io

from app import period_hours
from app.db import connect
from test_timecard import enroll, punch
from test_web import request, setup, upload


def test_period_hours_spans_competencias_and_reuses_card(setup):
    cfg, c = setup
    person_path, _ = enroll(c)
    assert upload(c,punch(1,30,"08:00")+punch(2,30,"12:00")+punch(3,30,"13:00")).status_code==201
    root = "/companies/1"
    cards = {m:request(c,"GET",root+person_path+"/card?month="+m,"view").json()
             for m in ("2026-11","2026-12")}
    route = root+"/period-hours?start=2026-11-30&end=2026-12-01&employee_id=1"
    r = request(c,"GET",route,"view")
    assert r.status_code == 200, r.text
    row = r.json()["rows"][0]
    expected_days = [d for v in cards.values() for d in v["card"]["days"] if "2026-11-30"<=d["day"]<="2026-12-01"]
    assert len(expected_days)==2 and row["issue_days"]==1
    assert row["totals"]=={f:sum(d[f] for d in expected_days) for f in period_hours.FIELDS}==r.json()["page_totals"]
    assert row["source_months"]==[{"month":m,"sha256":item["sha256"]} for m,item in cards.items()]
    assert "identifier" not in row
    with connect(cfg.database) as db:
        db.execute("UPDATE employee SET name='@SÓ TEXTO' WHERE id=1")
        assert db.execute("SELECT count(*) FROM closing").fetchone()[0]==0
    out = request(c,"GET",route+"&format=csv","view")
    rows = list(csv.DictReader(io.StringIO(out.content.decode("utf-8-sig")),delimiter=";"))
    assert len(rows)==1 and rows[0]["Colaborador"]=="'@SÓ TEXTO" and rows[0]["Trabalhado (min)"]=="240"


def test_period_hours_filters_and_bounds_company_work(setup,monkeypatch):
    cfg, c = setup
    with connect(cfg.database) as db:
        db.executemany("INSERT INTO employee(id,company_id,identifier,name,admitted,dismissed) VALUES (?,?,?,?,?,?)",
                       [(1,1,"11111111111","Saiu","2026-10-01","2026-11-30"),
                        (2,1,"22222222222","Ativa","2026-10-01",None),
                        (3,2,"33333333333","De outra empresa","2026-10-01",None)])
    actual=period_hours.card
    scanned=[]
    def count(db,co,e,m):
        scanned.append((co["id"],e["id"],m))
        return actual(db,co,e,m)
    monkeypatch.setattr(period_hours,"card",count)
    prefix="/companies/1/period-hours"
    path=prefix+"?start=2026-11-28&end=2026-12-01"
    read=lambda suffix:request(c,"GET",path+suffix,"view").json()
    assert read("&limit=1")["next_after"]==1
    assert scanned==[(1,1,"2026-11"),(1,1,"2026-12")]
    assert read("&limit=1&after=1")["rows"][0]["employee_id"]==2
    assert [x["employee_id"] for x in read("&status=active")["rows"]]==[2]
    assert [x["employee_id"] for x in read("&status=inactive")["rows"]]==[1]
    assert request(c,"GET",path+"&employee_id=3","view").status_code==404
    assert request(c,"GET",path.replace("/1/","/2/"),"view").status_code==404
    assert c.get("/api/v1"+path).status_code==401
    for query in ("start=2026-01-01&end=2026-03-04", "start=2026-01-02&end=2026-01-01", "start=1888-01-01&end=1888-01-03", "start=2026-01-03&end=2026-01-08&limit=11"):
        assert request(c,"GET",prefix+"?"+query,"view").status_code==422
