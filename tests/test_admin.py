from test_web import setup,request,PASS
from app.db import connect


def test_setup_then_manage_company_people_device_permissions_without_source_cli(setup):
    cfg,c=setup
    with connect(cfg.database) as db:db.execute("UPDATE account SET administrator=1 WHERE username='write'")
    assert request(c,"GET","/admin/configuration","view").status_code==404
    who=lambda route,payload:request(c,"POST","/admin"+route,json=payload)
    assert who("/companies",{"name":"Nova instalação"}).status_code==201
    assert who("/companies",{"name":"Nova instalação"}).status_code==409
    assert who("/users",{"username":"operador","password":"curta"}).status_code==422
    assert who("/users",{"username":"operador","password":PASS}).status_code==201
    cfginfo=request(c,"GET","/admin/configuration").json()
    assert "password_hash" not in str(cfginfo) and PASS not in str(cfginfo)
    cid=next(x["id"] for x in cfginfo["companies"] if x["name"]=="Nova instalação")
    assert who("/grants",{"username":"operador","company_id":cid,"role":"operator"}).status_code==200
    assert [x["id"] for x in request(c,"GET","/companies","operador").json()["companies"]]==[cid]
    eid=next(row["id"] for row in request(c,"GET","/admin/establishments").json()["establishments"] if row["company_id"]==cid and row["is_headquarters"])
    assert who(f"/establishments/{eid}/grants",{"username":"operador","role":"operator"}).status_code==200
    device={"company_id":cid,"establishment_id":eid,"name":"Relógio de bancada","timezone":"America/Bahia"}
    assert who("/devices",dict(device,timezone="../oops")).status_code==422
    created=who("/devices",device)
    assert created.status_code==201
    id_=created.json()["id"]
    assert who(f"/devices/{id_}/interval",{"interval_seconds":300}).status_code==422
    assert who("/devices",dict(device,name="Simulado",connector_uuid="00000000-0000-0000-0000-000000000099")).status_code==201
    devices=request(c,"GET",f"/companies/{cid}/devices","operador").json()
    assert len(devices)==2 and all(d["establishment_id"]==eid for d in devices)
    mid=next(r["id"] for r in devices if r["name"]=="Simulado")
    assert who(f"/devices/{mid}/interval",{"interval_seconds":15}).status_code==422
    assert who(f"/devices/{mid}/interval",{"interval_seconds":300}).status_code==410
    assert who(f"/devices/{mid}/interval",{"interval_seconds":0}).status_code==200
    assert who("/grants",{"username":"operador","company_id":cid,"role":"none"}).status_code==200
    assert len(request(c,"GET",f"/companies/{cid}/devices","operador").json())==2
    assert who(f"/establishments/{eid}/grants",{"username":"operador","role":"none"}).status_code==200
    assert request(c,"GET",f"/companies/{cid}/devices","operador").status_code==404
    assert who("/users/operador/password",{"password":"SegundaSenhaSintetica123!"}).status_code==200
    assert request(c,"GET","/companies","operador").status_code==401
    with connect(cfg.database) as db:
        logs=" ".join(r["details"] for r in db.execute("SELECT details FROM configuration_audit"))
        assert PASS not in logs and "SegundaSenha" not in logs
        assert db.execute("SELECT COUNT(*) FROM job").fetchone()[0]==0
