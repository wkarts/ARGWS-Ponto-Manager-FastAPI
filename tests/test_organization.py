import json

from app.auth import hash_password
from app.db import connect
from app.organization import holidays_for
from test_timecard import ROOT, enroll
from test_web import PASS, request, setup

ORG = ROOT+"/organization"
GLOBAL = "/organization/global-holidays"


def call(c, path, data=None, role="write", method=None):
    return request(c, method or ("POST" if data is not None else "GET"), path, role, json=data)


def make(c, kind, name, org=ORG):
    out=call(c,org+"/catalog",{"kind":kind,"name":name})
    assert out.status_code==201,out.text
    return out.json()["id"]


def holiday(c, scope, name, day="2026-11-24", department_id=None, org=ORG, role="write"):
    out=call(c,GLOBAL if scope=="global" else org+"/holidays",
             {"day":day,"name":name,"scope":scope,"department_id":department_id},role)
    assert out.status_code==201,out.text
    return out.json()["id"]


def test_catalog_assignments_scope_and_audit(setup):
    config,c=setup; emp,_=enroll(c); route=ORG+emp+"/assignments"
    with connect(config.database) as db:
        db.execute("INSERT INTO membership VALUES ('write',2,'operator')")
    other=make(c,"department","Outra divisão","/companies/2/organization")
    dp=make(c,"department","Operação")
    fn=make(c,"function","Assistente")
    cc=make(c,"cost_center","CC-X")
    payload={"effective":"2026-11-23","department_id":dp,"function_id":fn,"cost_center_id":cc}
    assert call(c,ORG+"/catalog",{"kind":"department","name":"Visor"},"view").status_code==404
    assert call(c,route,payload,"view").status_code==404
    assert call(c,route,payload|{"department_id":other}).status_code==404
    assert call(c,route,payload|{"department_id":fn}).status_code==404
    assert call(c,route,payload|{"effective":"2026-11-22"}).status_code==422
    assert call(c,route,payload).status_code==201
    assert call(c,route,payload).status_code==409
    assert call(c,route.replace("/companies/1","/companies/2")).status_code==404
    assert call(c,ORG,role="view").json()["can_write"] is False
    assert {r["id"] for r in call(c,ORG,role="view").json()["catalog"]}=={dp,fn,cc}
    assert call(c,ORG+f"/catalog/{dp}",{"name":"Operação","active":False},method="PATCH").status_code==200
    assert call(c,route,payload|{"effective":"2026-11-25"}).status_code==404
    assert call(c,route,{"effective":"2026-11-25"}).status_code==201
    rows=call(c,route,role="view").json()
    assert rows[1]["department_id"]==dp and rows[0]["department_id"] is None
    with connect(config.database) as db:
        records=db.execute("SELECT * FROM org_history WHERE company_id=1 ORDER BY id").fetchall()
        assert [r["action"] for r in records]==["catalog_create"]*3+["assign","catalog_update","assign"]
        assert all(r["actor"]=="write" for r in records)
        assert json.loads(records[-2]["before"])["active"]==1


def test_precedence_legacy_dates_and_immutable_close(setup):
    config,c=setup; emp,post=enroll(c); route=ORG+emp+"/assignments"
    with connect(config.database) as db:
        db.execute("INSERT INTO account VALUES (?,?,1)",("admin",hash_password(PASS)))
        db.execute("INSERT INTO membership VALUES ('write',2,'operator')")
    dep=make(c,"department","Vendas")
    other=make(c,"department","Almoxarifado")
    remote=make(c,"department","Filial","/companies/2/organization")
    assert call(c,route,{"effective":"2026-11-23","department_id":dep}).status_code==201
    assert call(c,route,{"effective":"2026-11-25","department_id":other}).status_code==201
    assert call(c,GLOBAL,{"name":"Não autorizado","day":"2026-11-24","scope":"global"}).status_code==404
    assert call(c,ORG+"/holidays",{"name":"Não autorizado","day":"2026-11-24","scope":"global"}).status_code==422
    assert call(c,ORG+"/holidays",{"name":"Vaza","day":"2026-11-24","scope":"department","department_id":remote}).status_code==404
    worldwide=holiday(c,"global","Global",role="admin")
    firm=holiday(c,"company","Nova empresa")
    assert post("/holidays",{"name":"V1 Empresa","day":"2026-11-24"}).status_code==201
    general=holiday(c,"operational","Operacional geral")
    holiday(c,"operational","Operacional outro depto",department_id=other)
    holiday(c,"operational","Operacional vendas",department_id=dep)
    target=holiday(c,"department","Vendas",department_id=dep)
    newest=holiday(c,"department","Vendas revisado",department_id=dep)
    holiday(c,"department","Novo vínculo",day="2026-11-25",department_id=other)
    holiday(c,"department","Não mais aplicável",day="2026-11-25",department_id=dep)
    holiday(c,"department","Somente filial",department_id=remote,org="/companies/2/organization")
    results=call(c,ORG+"/holidays?month=2026-11",role="view").json()
    assert any(r.get("legacy") for r in results)
    assert not any(r["name"]=="Somente filial" for r in results)
    assert call(c,ORG+f"/holidays/{worldwide}",{"active":False},method="PATCH").status_code==404
    assert call(c,GLOBAL+f"/{worldwide}",{"active":False},method="PATCH").status_code==404
    assert call(c,ORG.replace("/companies/1","/companies/2")+f"/holidays/{target}",{"active":False},method="PATCH").status_code==404

    cardurl=ROOT+emp+"/card?month=2026-11"
    read=lambda:call(c,cardurl).json()
    card=read()
    eid=int(emp.split("/")[-1])
    with connect(config.database) as db:
        assert holidays_for(db,1,eid,"2026-11-24","2026-11-25")=={
            "2026-11-24":"Vendas revisado", "2026-11-25":"Novo vínculo"}
    chosen={row["day"]:row for row in card["card"]["days"]}
    assert chosen["2026-11-24"]["label"]=="Vendas revisado"
    assert chosen["2026-11-25"]["expected"]==0
    closed=post(emp+"/close",{"month":"2026-11","expected_hash":card["sha256"]}).json()
    assert closed["sha256"]==card["sha256"]

    assert call(c,ORG+f"/holidays/{newest}",{"active":False},method="PATCH").status_code==200
    assert call(c,ORG+f"/holidays/{target}",{"active":False},method="PATCH").status_code==200
    with connect(config.database) as db:
        assert holidays_for(db,1,eid,"2026-11-24","2026-11-24")["2026-11-24"]=="Operacional vendas"
        db.execute("UPDATE org_holiday SET active=0 WHERE scope='operational'")
    for retire, remaining in [(None,"Nova empresa"), (firm,"V1 Empresa")]:
        if retire:
            assert call(c,ORG+f"/holidays/{retire}",{"active":False},method="PATCH").status_code==200
        assert [r["label"] for r in read()["card"]["days"] if r["day"]=="2026-11-24"]==[remaining]
    assert read()["sha256"]!=closed["sha256"]
    assert call(c,ROOT+emp+"/closings/"+str(closed["id"])).json()["card"]==card["card"]
    # A empresa 2 herda o global quando não há lotação compatível.
    with connect(config.database) as db:
        assert holidays_for(db,2,0,"2026-11-24","2026-11-24")=={"2026-11-24":"Global"}
