"""Synthetic Connector v2 messages only; no physical operation or arbitrary relay."""
from uuid import uuid4

from app import bridge_rep
from app.db import connect
from test_web import UUID, issue, request, setup

BASE="/api/v2/ponto-manager/conector"
ADMIN="/devices/1/rep-bridge"


def token_call(c,path,token,data):
    return c.post(BASE+path,headers={"Authorization":"Bearer "+token},json=data)


def enqueue(c,operation,*,rid=None,role="write",**extra):
    return request(c,"POST",ADMIN+"/commands",role,json={"operation":operation,"request_id":str(rid or uuid4()),**extra})


def setup_employee(c):
    profile=request(c,"POST","/companies/1/people",json={
      "identifier":"012345678901","name":"Pessoa Sintética","admitted":"2020-01-01"})
    assert profile.status_code==201
    e=profile.json()["id"]
    assert request(c,"PUT",f"/companies/1/rep-export/employees/{e}",json={
     "cpf":"12345678901","pis":"12345678902","registration":"0025","included":True}).status_code==200
    return e


def claim(c,t):
    return token_call(c,"/commands/claim",t,{"rep_id":UUID})


def complete(c,t,item,*,status="ok",result=None,lease=None):
    return token_call(c,f"/commands/{item['command_id']}/complete",t,{
        "rep_id":item["rep_id"],"lease_token":lease or item["lease_token"],"status":status,"result":{} if result is None else result})


def test_opt_in_scope_v2_capabilities_and_v1_exclusion(setup):
    cfg,c=setup;t=issue(cfg)
    assert request(c,"GET",ADMIN,"view").json()["can_request"] is False
    assert token_call(c,"/capabilities",t,{"rep_id":UUID,"operations":["get_status","remove_employee"]}).status_code==200
    assert request(c,"GET",ADMIN).json()["reported"]==["get_status","remove_employee"]
    assert token_call(c,"/capabilities",t,{"rep_id":UUID,"operations":["get_status","get_status"]}).status_code==422
    assert enqueue(c,"raw_exchange",payload={"url":"https://invalid.test"}).status_code==422
    assert enqueue(c,"get_status",role="view").status_code==404
    assert request(c,"GET","/devices/2/rep-bridge").status_code==404
    a=enqueue(c,"get_status")
    assert a.status_code==202
    assert request(c,"POST","/devices/1/collect",json={}).status_code==409
    assert token_call(c,"/commands/claim",issue(cfg,company_id=2),{"rep_id":UUID}).status_code==403
    job=claim(c,t).json()
    assert job["operation"]=="get_status" and job["payload"]=={} and job["lease_expires_at"].endswith("Z")
    assert claim(c,t).status_code==204
    assert complete(c,t,job,result={"online":True}).json()=={"command_id":job["command_id"],"status":"accepted"}
    assert complete(c,t,job,result={"online":True}).status_code==200
    assert complete(c,t,job,result={"online":False}).status_code==409
    assert request(c,"GET",ADMIN+"/commands/"+job["command_id"]).json()["result"]=={"online":True}
    assert request(c,"POST","/devices/1/collect",json={}).status_code==202
    assert enqueue(c,"get_status").status_code==409


def test_upsert_approved_confirmed_mapping_and_remove(setup):
    cfg,c=setup;t=issue(cfg)
    e=setup_employee(c)
    opts={"employee_id":e,"rep_employee_id":"12345678902","confirmation":"CONFIRMAR 1 upsert_employee 12345678902"}
    assert enqueue(c,"upsert_employee",**opts).status_code==404
    with connect(cfg.database) as db:
        db.execute("UPDATE account SET administrator=1 WHERE username='write'")
    assert enqueue(c,"upsert_employee",**dict(opts,confirmation="apenas sim")).status_code==422
    assert enqueue(c,"remove_employee",employee_id=e,rep_employee_id="12345678902",
                   confirmation="CONFIRMAR 1 remove_employee 12345678902").status_code==409
    assert enqueue(c,"upsert_employee",**dict(opts,rep_employee_id="0010",
           confirmation="CONFIRMAR 1 upsert_employee 0010")).status_code==409
    key=uuid4()
    first=enqueue(c,"upsert_employee",rid=key,**opts)
    assert first.status_code==202,first.text
    assert enqueue(c,"upsert_employee",rid=key,**opts).json()["id"]==first.json()["id"]
    assert enqueue(c,"upsert_employee",rid=key,**dict(opts,rep_employee_id="0010",
           confirmation="CONFIRMAR 1 upsert_employee 0010")).status_code==409
    job=claim(c,t).json()
    assert job["payload"]=={"id":"12345678902","registration":"0025","name":"Pessoa Sintética","active":True,"pis":"12345678902"}
    assert complete(c,t,job,result={"local_key":"never store"}).status_code==422
    assert complete(c,t,job).status_code==200
    with connect(cfg.database) as db:
        assert db.execute("SELECT payload FROM rep_bridge_command WHERE id=?",(job["command_id"],)).fetchone()[0] is None
    remove=enqueue(c,"remove_employee",employee_id=e,rep_employee_id="12345678902",confirmation="CONFIRMAR 1 remove_employee 12345678902")
    assert remove.status_code==202,remove.text
    job=claim(c,t).json()
    assert job["payload"]=={"employee_id":"12345678902","expected_name":"Pessoa Sintética","expected_registration":"0025"}
    assert complete(c,t,job).status_code==200
    assert enqueue(c,"remove_employee",employee_id=e,rep_employee_id="12345678902",
                   confirmation="CONFIRMAR 1 remove_employee 12345678902").status_code==409
    with connect(cfg.database) as db:
        assert db.execute("SELECT count(*) FROM employee").fetchone()[0]==1
        assert db.execute("SELECT last_nsr FROM device WHERE id=1").fetchone()[0]==0


def test_lookup_requires_internal_person_and_matching_registration(setup):
    cfg,c=setup;t=issue(cfg)
    e=setup_employee(c)
    assert enqueue(c,"get_employee",employee_id=23,rep_employee_id="0098").status_code==404
    opts={"employee_id":e,"rep_employee_id":"0098"}
    assert enqueue(c,"get_employee",**opts).status_code==202
    item=claim(c,t).json()
    wrong={"id":"0098","name":"Outro","registration":"0001","active":True}
    assert complete(c,t,item,result={"employee":wrong}).status_code==200
    result=request(c,"GET",ADMIN+"/commands/"+item["command_id"]).json()["result"]
    assert result=={"employee":None,"match":False}
    assert "Outro" not in str(result)
    assert enqueue(c,"get_employee",**opts).status_code==202
    item=claim(c,t).json()
    correct={"id":"98","name":"Pessoa Sintética","registration":"0025","active":True}
    assert complete(c,t,item,result={"employee":correct}).status_code==200
    assert request(c,"GET",ADMIN+"/commands/"+item["command_id"]).json()["result"]["match"]
    with connect(cfg.database) as db:
        assert [tuple(r) for r in db.execute("SELECT remote_id,remote_key FROM rep_bridge_employee")]==[("0098","98")]
    second=request(c,"POST","/companies/1/people",json={"name":"Outra sintética","admitted":"2020-01-01","identifier":"012345678902"}).json()["id"]
    assert enqueue(c,"get_employee",employee_id=second,rep_employee_id="98").status_code==409


def test_lease_loss_never_reclaims_mutation_and_admin_reviews(setup,monkeypatch):
    cfg,c=setup;t=issue(cfg)
    with connect(cfg.database) as db:
        db.execute("UPDATE account SET administrator=1 WHERE username='write'")
    clock=[1800000000]
    monkeypatch.setattr(bridge_rep.time,"time",lambda:clock[0])
    opts={"confirmation":"CONFIRMAR 1 synchronize_clock -"}
    req=enqueue(c,"synchronize_clock",**opts)
    assert req.status_code==202
    cmd=claim(c,t).json()
    assert cmd["operation"]=="synchronize_clock"
    clock[0]+=361
    assert claim(c,t).status_code==204
    assert complete(c,t,cmd).status_code==409
    assert enqueue(c,"synchronize_clock",**opts).status_code==409
    assert request(c,"GET",ADMIN).json()["history"][0]["state"]=="uncertain"
    assert request(c,"POST",ADMIN+"/commands/"+cmd["command_id"]+"/acknowledge","view",json={"reason":"Conferido no relógio de bancada"}).status_code==404
    assert request(c,"POST",ADMIN+"/commands/"+cmd["command_id"]+"/acknowledge",json={"reason":"Conferido no relógio de bancada"}).status_code==200
    assert enqueue(c,"synchronize_clock",**opts).status_code==202
    assert claim(c,t).json()["command_id"]!=cmd["command_id"]


def test_employer_payload_from_same_company_and_result_no_private_document(setup):
    cfg,c=setup;t=issue(cfg)
    with connect(cfg.database) as db:
        db.execute("UPDATE account SET administrator=1 WHERE username='write'")
    args={"rep_employer_id":"12345678000191","confirmation":"CONFIRMAR 1 upsert_employer 12345678000191"}
    assert enqueue(c,"upsert_employer",**args).status_code==409
    assert request(c,"PUT","/companies/1/rep-export/company",json={
        "document":"12345678000191","city":"São Paulo","state":"SP"}).status_code==200
    assert enqueue(c,"upsert_employer",**args).status_code==202
    j=claim(c,t).json()
    assert j["payload"]=={"id":"12345678000191","tax_id":"12345678000191","legal_name":"Teste","active":True}
    assert complete(c,t,j,status="denied").status_code==200
    assert enqueue(c,"get_employer").status_code==202
    j=claim(c,t).json()
    employer={**j["payload"],"id":"12345678000191","tax_id":"12345678000191","legal_name":"Teste","active":True,"address":"R. de teste"}
    assert complete(c,t,j,result={"employer":employer}).status_code==200
    result=request(c,"GET",ADMIN+"/commands/"+j["command_id"]).json()["result"]
    assert result=={"employer":{"id":"12345678000191","legal_name":"Teste","active":True}}
