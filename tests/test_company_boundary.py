"""Company-bound payroll routes stay closed even when an account can operate a device."""
from app.auth import hash_password
from app.db import connect
from test_timecard import enroll,ROOT
from test_web import PASS, line, request, setup, upload


def test_company_data_requires_explicit_company_grant(setup):
    config,c=setup
    path,_=enroll(c)
    emp_id=int(path.split("/")[-1])
    with connect(config.database) as db:
        db.execute("INSERT INTO account(username,password_hash) VALUES (?,?)",("local",hash_password(PASS)))
        site=db.execute("INSERT INTO establishment(company_id,name) VALUES (1,'Unidade autorizada')").lastrowid
        matrix=db.execute("SELECT id FROM establishment WHERE company_id=1 AND is_headquarters=1").fetchone()[0]
        db.executemany("INSERT OR REPLACE INTO establishment_grant(username,establishment_id,role) VALUES (?,?,?)",
                       [("local",site,"operator"),("view",site,"operator"),("view",matrix,"viewer")])
        db.execute("UPDATE device SET establishment_id=? WHERE id=1",(site,))
        db.execute("INSERT INTO device(id,company_id,name,timezone) VALUES (3,1,'Outro estabelecimento','America/Bahia')")
    companies=request(c,"GET","/companies","local").json()["companies"]
    assert [item["id"] for item in companies]==[1] and companies[0]["whole_company"] is False
    assert request(c,"GET","/companies","view").json()["companies"][0]["whole_company"] is True
    units=request(c,"GET",ROOT+"/establishments","local").json()
    assert units["whole_company"] is False and [r["id"] for r in units["establishments"]]==[site]
    assert request(c,"GET",ROOT+"/devices","local").json()==[]
    assert request(c,"GET",ROOT+"/devices?establishment_id="+str(matrix),"local").status_code==404
    actual=request(c,"GET",ROOT+"/devices?establishment_id="+str(site),"local").json()
    assert [d["id"] for d in actual]==[1] and actual[0]["can_write"] is True
    combined={d["id"]:d["can_write"] for eid in (site,matrix)
              for d in request(c,"GET",ROOT+"/devices?establishment_id="+str(eid),"view").json()}
    assert combined=={1:True,3:False}
    assert request(c,"POST",ROOT+"/people","view",
                  json={"name":"Cadastro bloqueado","identifier":"101010201010","admitted":"2026-11-01"}).status_code==404
    assert upload(c,line(9).encode(),role="local").status_code==201
    assert request(c,"GET","/devices/1/marks","local").json()[0]["nsr"]==9
    assert request(c,"GET","/devices/1/jobs","local").status_code==200
    assert request(c,"POST","/devices/1/collect","local",json={}).status_code==409
    # Neither company ID nor device ID establish permission by themselves.
    for device in (2,3):
        for tail in ("marks","marks/9/review","afd","afd/1","jobs"):
            assert request(c,"GET",f"/devices/{device}/{tail}","local").status_code==404
        assert request(c,"POST",f"/devices/{device}/collect","local",json={}).status_code==404
        assert upload(c,line(9).encode(),device=device,role="local").status_code==404
    for path_suffix in (
        "/people", path+"/card?month=2026-11", path+"/schedule-history",
        path+"/punch-amendments?month=2026-11", path+"/allowances?month=2026-11",
        path+"/time-bank?month=2026-11", path+"/time-bank/history?month=2026-11",
        path+"/time-bank/compensations?day=2026-11-23", path+"/closings/1", path+"/closings/1/csv",
        "/organization",f"/organization/people/{emp_id}/assignments","/organization/holidays?month=2026-11",
        "/rep-export",f"/rep-export/employees/{emp_id}",
        "/reports/hours?month=2026-11","/reports/hours/1?month=2026-11&format=csv",
        "/reports/closings?month=2026-11&format=csv","/dashboard",
    ):
        response=request(c,"GET",ROOT+path_suffix,"local")
        assert response.status_code==404,(path_suffix,response.status_code,response.text)
        assert response.json()=={"detail":"Recurso indisponível"}
    for method, suffix, payload in (
        ("POST","/people",{"name":"Cadastro bloqueado","identifier":"101010201010","admitted":"2026-11-01"}),
        ("POST","/organization/catalog",{"name":"Área bloqueada","kind":"department"}),
        ("POST",path+"/allowances",{"kind":"day","day":"2026-11-23","reason":"Não autorizado"}),
        ("POST","/rep-export/henry/company",{}),
        ("PUT",f"/rep-export/employees/{emp_id}",{}),
    ):
        response=request(c,method,ROOT+suffix,"local",json=payload)
        assert response.status_code==404,(suffix,response.status_code,response.text)
    visible=request(c,"GET",ROOT+"/people","view").json()
    assert visible["whole_company"] is True and visible["can_write"] is False
    assert visible["people"][0]["id"]==emp_id
    assert request(c,"GET",ROOT+"/organization","view").json()["whole_company"] is True
    assert request(c,"GET",ROOT+"/rep-export","view").status_code==404
    assert request(c,"GET",ROOT+"/dashboard","view").status_code==200
    assert request(c,"GET","/companies/2/people","write").status_code==404
