import csv
import io

import pytest

from app import reports
from app.db import connect
from test_timecard import enroll, punch
from test_web import setup, request, upload

ROOT = "/companies/1/reports/"
MO = "month=2026-11"


def get(client,path,company=1,role="view"):
    return request(client,"GET",f"/companies/{company}/reports/{path}",role)


def test_reports_reuse_card_and_never_recalculate_closing(setup,monkeypatch):
    cfg,c = setup
    emp,post = enroll(c)
    assert upload(c,punch(1,23,"08:00")+punch(2,23,"12:00")).status_code==201
    before = request(c,"GET","/companies/1"+emp+"/card?"+MO).json()
    saved = post(emp+"/close",{"month":"2026-11","expected_hash":before["sha256"]}).json()
    # Agora há valor/quantidade divergente da versão lacrada.
    assert upload(c,punch(3,23,"13:00")).status_code==201
    current = request(c,"GET","/companies/1"+emp+"/card?"+MO).json()
    row = get(c,"hours?"+MO).json()["rows"][0]
    assert row["totals"]==current["card"]["totals"] and row["sha256"]==current["sha256"]
    assert row["issue_count"]==1 and "identifier" not in row
    issues = get(c,"issues?"+MO).json()["rows"]
    assert len(issues)==1 and issues[0]["employee_id"]==row["employee_id"]
    d = get(c,f'issues/{row["key"]}?'+MO).json()["item"]["days"]
    assert len(d)==1 and d[0]["day"]=="2026-11-23" and d[0]["punches"]==["08:00","12:00","13:00"]
    monkeypatch.setattr(reports,"card", lambda *a: pytest.fail("arquivo não pode recalcular"))
    closed = get(c,"closings?"+MO).json()["rows"][0]
    assert closed["closing_id"]==saved["id"] and closed["source"]=="Retrato fechado"
    assert closed["sha256"]==before["sha256"]!=row["sha256"] and closed["totals"]==before["card"]["totals"]
    path = f'closings/{closed["closing_id"]}?'
    assert get(c,path+"month=2026-12").status_code==404
    detail = get(c,path+MO).json()["item"]
    assert detail["days"][0]["punches"]==["08:00","12:00"]
    with connect(cfg.database) as db:
        db.execute("UPDATE closing SET snapshot=replace(snapshot,'Pessoa Sintética','Outro') WHERE id=?", (saved["id"],))
    assert get(c,path+MO).status_code==get(c,"closings?"+MO+"&format=csv").status_code==409


def test_reports_bound_work_even_when_no_issues_on_page(setup,monkeypatch):
    cfg,c = setup
    with connect(cfg.database) as db:
        db.executemany("INSERT INTO employee(company_id,identifier,name,admitted) VALUES (1,?,?,?)",
                       [(str(i).zfill(11),f"Fictício {i}","2027-01-01" if i<3 else "2026-01-01") for i in range(1,5)])
    calls=[]; orig=reports.card
    def counted(db,co,emp,month):
        calls.append(emp["id"]); return orig(db,co,emp,month)
    monkeypatch.setattr(reports,"card",counted)
    first=get(c,"issues?"+MO+"&limit=2").json()
    assert first["rows"]==[] and first["scanned"]==2 and calls==[1,2] and first["next_after"]==2
    second=get(c,"issues?"+MO+"&limit=2&after=2").json()
    assert [r["key"] for r in second["rows"]]==[3,4] and second["next_after"] is None and calls==[1,2,3,4]
    for bad in ("limit=26","limit=0","after=-1","after=9999999999999999999999999999","format=x"):
        assert get(c,"hours?"+MO+"&"+bad).status_code==422


def test_reports_csv_same_scope_neutralizes_text_not_signed_minutes(setup):
    cfg,c=setup
    emp,post=enroll(c)
    with connect(cfg.database) as db:
        db.execute("UPDATE employee SET name=? WHERE id=1", ("\t＝1+1;\nNome",))
        db.execute("UPDATE company SET name=? WHERE id=1", ("@SUM(1+1)",))
        db.execute("INSERT INTO employee(id,company_id,identifier,name,admitted) VALUES(9,2,'00000000000','Privado','2026-01-01')")
    out=get(c,"hours?"+MO+"&format=csv")
    records=list(csv.DictReader(io.StringIO(out.content.decode("utf-8-sig")),delimiter=";"))
    assert len(records)==1
    assert records[0]["Empresa"].startswith("'@") and records[0]["Colaborador"].startswith("'")
    assert int(records[0]["Saldo (min)"]) < 0
    assert "Privado" not in out.text and "012345678901" not in out.text
    assert "text/csv" in out.headers["content-type"]
    for k in ("hours","issues","closings"):
        for suffix in ("", "/9"):
            for fmt in ("json","csv"):
                assert get(c,k+suffix+"?"+MO+"&format="+fmt,2).status_code==404
                assert get(c,k+suffix+"?"+MO+"&format="+fmt,9999).status_code==404
        assert get(c,k+"/9?"+MO).status_code==404
    assert c.get("/api/v1"+ROOT+"hours?"+MO).status_code==401


def test_report_html_ui_does_not_accept_raw_html_from_db():
    # Proteção adicional; o navegador também usa interpolação de texto do Vue.
    assert reports._safe_cell(" \u200b\t@texto").startswith("'")
    assert reports._safe_cell("2026-11-23")=="2026-11-23"
    assert reports._safe_cell(-22)==-22
