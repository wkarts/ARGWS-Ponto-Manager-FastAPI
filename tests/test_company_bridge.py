from uuid import uuid4

from app.db import connect, initialize
from test_web import UUID, delivery, issue, line, request, setup, upload

V3="/api/v3/ponto-manager/conector"
UNIT="00000000-0000-0000-0000-000000000002"
OTHER="00000000-0000-0000-0000-000000000003"


def fixtures(config):
    with connect(config.database) as db:
        db.execute("UPDATE account SET administrator=1 WHERE username='write'")
        fid=db.execute("INSERT INTO establishment(company_id,name) VALUES(1,'Filial')").lastrowid
        db.execute("INSERT INTO device(id,company_id,name,connector_uuid,timezone,establishment_id) VALUES(3,1,'Filial REP',?,'America/Bahia',?)",(UNIT,fid))
        db.execute("UPDATE device SET connector_uuid=? WHERE id=2",(OTHER,))
        db.execute("INSERT INTO device(id,company_id,name,timezone) VALUES(4,1,'Sem vinculo','America/Bahia')")
    return fid


def admin(c,cid,action="",role="write"):
    return request(c,"POST" if action else "GET",f"/admin/companies/{cid}/bridge"+action,role,
        **({"json":{}} if action else {}))


def send(c,online,token,body=None,prefix=V3):
    return c.request("POST" if body is not None else "GET",prefix+online,headers={"Authorization":"Bearer "+token},
        **({"json":body} if body is not None else {}))


def test_company_scope_rotation_and_legacy(setup,monkeypatch):
    from app import company_bridge
    cfg,c=setup; fid=fixtures(cfg)
    assert admin(c,1,"/token","view").status_code==404
    issued=admin(c,1,"/token")
    token=issued.json()["token"]
    assert issued.headers["Cache-Control"]=="no-store"
    assert "token" not in admin(c,1).json()
    legacy=issue(cfg)
    other=admin(c,2,"/token").json()["token"]
    monkeypatch.setattr(company_bridge,"PAGE_SIZE",1)
    page=send(c,"/reps",token).json()
    assert page["reps"][0]["id"]==UUID and page["next_cursor"]==UUID
    assert send(c,"/reps?cursor="+UUID,token).json()=={"company_id":page["company_id"],"next_cursor":None,"reps":[
        {"id":UNIT,"name":"Filial REP","establishment_id":str(fid),"establishment_name":"Filial"}]}
    assert send(c,"/reps",other).json()["company_id"]!=page["company_id"]
    assert send(c,"/reps?company_id=2",token).status_code==422
    assert send(c,"/reps",legacy).status_code==401
    assert send(c,"/state?rep_id="+UUID,token,prefix="/api/v1/ponto-manager/conector").status_code==401
    assert send(c,"/state?rep_id="+OTHER,token).status_code==403
    assert send(c,"/state?rep_id="+UNIT,legacy,prefix="/api/v1/ponto-manager/conector").status_code==403
    assert send(c,"/status?rep_id="+OTHER,token,{"rep_id":UUID,"state":"online"}).status_code==422
    assert send(c,"/status",token,{"rep_id":UNIT,"state":"online"}).status_code==200
    rotated=admin(c,1,"/token").json()["token"]
    assert send(c,"/reps",token).status_code==401
    assert send(c,"/reps",rotated).json()["company_id"]==page["company_id"]
    assert admin(c,1,"/revoke").json()["enabled"] is False
    assert send(c,"/reps",rotated).status_code==401
    again=admin(c,1,"/token").json()["token"]
    initialize(cfg.database)
    assert send(c,"/reps",again).json()["company_id"]==page["company_id"]
    assert send(c,"/state?rep_id="+UUID,legacy,prefix="/api/v1/ponto-manager/conector").status_code==200
    with connect(cfg.database) as db:
        dump=" ".join(db.iterdump())
        assert all(value not in dump for value in (token,rotated,again,other,legacy))
        assert [tuple(r) for r in db.execute("SELECT establishment_id,device_id FROM connector_push_status")]==[(fid,3)]


def test_bridge_replay_and_manual_independence(setup):
    cfg,c=setup; fixtures(cfg)
    token=admin(c,1,"/token").json()["token"]
    other=admin(c,2,"/token").json()["token"]
    first=delivery(line(1).encode())
    assert send(c,"/afd",token,first).status_code==201
    assert send(c,"/afd",token,first).json()["status"]=="duplicate"
    assert send(c,"/afd",token,{**first,"rep_id":UNIT}).status_code==409
    assert send(c,"/afd",token,{**first,"rep_id":OTHER}).status_code==403
    assert send(c,"/afd",other,{**first,"rep_id":OTHER}).status_code==201
    second=delivery(line(1).encode(),rep_id=UNIT)
    assert send(c,"/afd",token,second).status_code==201
    assert send(c,"/afd",token,{**second,"filename":"outro.afd"}).status_code==409
    assert send(c,"/state?rep_id="+UNIT,token).json()["state"]["next_nsr"]==2
    admin(c,1,"/revoke")
    assert send(c,"/afd",token,second).status_code==401
    assert upload(c,line(9).encode(),device=3).status_code==201
    with connect(cfg.database) as db:
        assert db.execute("SELECT last_nsr FROM device WHERE id=3").fetchone()[0]==1


def test_bridge_shared_commands_and_typed_operations(setup):
    cfg,c=setup; fid=fixtures(cfg)
    t=admin(c,1,"/token").json()["token"]
    other=admin(c,2,"/token").json()["token"]
    legacy=issue(cfg,establishment_id=fid)
    collect=request(c,"POST","/devices/3/collect",json={})
    assert collect.status_code==202
    assert send(c,"/commands/claim",other,{"rep_id":UNIT}).status_code==403
    picked=send(c,"/commands/claim",t,{"rep_id":UNIT}).json()
    assert picked["command_id"]==collect.json()["id"]
    assert send(c,"/commands/claim",legacy,{"rep_id":UNIT},prefix="/api/v1/ponto-manager/conector").status_code==204
    afd=delivery(line(1).encode(),rep_id=UNIT)
    assert send(c,"/afd",t,afd).status_code==201
    ack={"rep_id":UNIT,"lease_token":picked["lease_token"],"status":"delivered","delivery_id":afd["delivery_id"]}
    path=f"/commands/{picked['command_id']}/complete"
    assert send(c,path,t,{**ack,"rep_id":UUID}).status_code==404
    assert send(c,path,t,ack).json()["sha256"]==afd["sha256"]
    assert send(c,"/rep/capabilities",t,{"rep_id":UNIT,"operations":["raw_tcp"]}).status_code==422
    assert send(c,"/rep/capabilities",t,{"rep_id":UNIT,"operations":["get_status"]}).status_code==200
    cmd=request(c,"POST","/devices/3/rep-bridge/commands",json={"operation":"get_status","request_id":str(uuid4())})
    assert cmd.status_code==202
    leased=send(c,"/rep/commands/claim",t,{"rep_id":UNIT}).json()
    assert leased["command_id"]==cmd.json()["id"] and leased["payload"]=={}
    assert send(c,"/commands/claim",legacy,{"rep_id":UNIT},prefix="/api/v2/ponto-manager/conector").status_code==204
    result={"rep_id":UNIT,"lease_token":leased["lease_token"],"status":"ok","result":{"online":True}}
    assert send(c,f"/rep/commands/{leased['command_id']}/complete",t,result).status_code==200
    assert request(c,"GET",f"/devices/3/rep-bridge/commands/{leased['command_id']}").json()["result"]=={"online":True}


def test_local_identity_is_inventory_authority_not_a_second_bridge_pairing(setup):
    cfg,c=setup; fid=fixtures(cfg)
    token=admin(c,1,"/token").json()["token"]
    foreign_token=admin(c,2,"/token").json()["token"]
    def catalog(t):
        return {r["id"]:r for r in send(c,"/reps",t).json()["reps"]}
    # Legacy wire IDs need not be the local inventory UUID.
    assert all("connector_device_id" not in row for row in catalog(token).values())
    wire,local,new,external=[str(uuid4()) for _ in range(4)]
    inventory={"company_id":1,"establishment_id":fid,"name":"Novo da filial",
               "connector_uuid":wire,"connector_device_id":local}
    create=lambda data,role="write":request(c,"POST","/admin/devices",role,json=data)
    assert create(inventory,"view").status_code==404
    assert create({**inventory,"company_id":2}).status_code==404
    assert c.post("/api/v1/admin/devices",headers={"Authorization":"Bearer "+token},json=inventory).status_code==401
    assert create(inventory).status_code==201
    assert create({**inventory,"name":"Cópia","connector_uuid":str(uuid4())}).status_code==409
    assert create({**inventory,"name":"Inválido","connector_device_id":"Não é um UUID"}).status_code==422
    def status(t,r):
        return send(c,"/status",t,{"rep_id":r,"state":"online"}).status_code
    after=catalog(token)
    assert after[wire]["connector_device_id"]==local and after[wire]["establishment_id"]==str(fid)
    assert status(token,wire)==200 and status(token,local)==403
    assert wire not in catalog(foreign_token) and status(foreign_token,wire)==403
    normalized={"company_id":1,"establishment_id":fid,"name":"Novo normal","connector_device_id":new}
    assert create(normalized).status_code==201
    assert catalog(token)[new]["connector_device_id"]==new
    with connect(cfg.database) as db:
        other_site=db.execute("SELECT id FROM establishment WHERE company_id=2").fetchone()[0]
        assert not db.execute("SELECT id FROM device WHERE name='Cópia'").fetchone()
    assert create({**normalized,"company_id":2,"establishment_id":other_site,"connector_device_id":external}).status_code==201
    assert external not in catalog(token) and catalog(foreign_token)[external]["connector_device_id"]==external
    # Local inventory records with no UUID remain manual/import-only. Preexisting
    # confirmed mappings and the same token continue working without backfill.
    initialize(cfg.database)
    assert "connector_device_id" not in catalog(token)[UUID] and status(token,UUID)==200
    assert send(c,"/reps",token).status_code==200 and catalog(token)[new]["connector_device_id"]==new


def test_existing_inventory_can_be_attested_without_repairing_or_replacing_history(setup):
    cfg,c=setup; fid=fixtures(cfg)
    t=admin(c,1,"/token").json()["token"]; other=admin(c,2,"/token").json()["token"]
    local=str(uuid4())
    source={"company_id":1,"establishment_id":fid,"connector_device_id":local}
    update=lambda did,data,role="write":request(c,"PUT",f"/admin/devices/{did}/connector-identity",role,json=data)
    assert update(3,source,"view").status_code==404
    assert update(3,{**source,"company_id":2}).status_code==404
    with connect(cfg.database) as db:
        matrix=db.execute("SELECT id FROM establishment WHERE company_id=1 AND is_headquarters=1").fetchone()[0]
    assert update(3,{**source,"establishment_id":matrix}).status_code==404
    assert update(3,source).status_code==200
    assert update(3,source).status_code==200
    assert update(3,{**source,"connector_device_id":str(uuid4())}).status_code==409
    assert update(4,{**source,"establishment_id":matrix}).status_code==409
    by_id={r["id"]:r for r in send(c,"/reps",t).json()["reps"]}
    assert by_id[UNIT]["connector_device_id"]==local and local not in by_id
    assert local not in str(send(c,"/reps",other).json())
    with connect(cfg.database) as db:
        assert db.execute("SELECT connector_uuid FROM device WHERE id=4").fetchone()[0] is None
        assert db.execute("SELECT count(*) FROM configuration_audit WHERE action='device.inventory_identity'").fetchone()[0]==1
