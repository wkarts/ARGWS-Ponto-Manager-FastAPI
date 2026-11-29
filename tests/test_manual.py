from concurrent.futures import ThreadPoolExecutor

from app.db import connect
from test_timecard import EMP, ROOT, enroll, punch
from test_web import request, setup, upload


DAY="2026-11-23"
ZONE="America/Bahia"


def add(time,day=DAY,**kwargs):
    return dict(action="add",day=day,time=time,timezone=ZONE,reason="Registro esquecido",**kwargs)


def amend(c,emp,changes,key="teste-correcoes-0001",month="2026-11",role="write"):
    return request(c,"POST",ROOT+emp+"/punch-amendments",role,json=dict(month=month,request_key=key,changes=changes))


def inspect(c,emp,month="2026-11",day=DAY):
    return request(c,"GET",ROOT+emp+"/punch-amendments?month="+month+"&day="+day, "view")


def get_card(c,emp):
    return request(c,"GET",ROOT+emp+"/card?month=2026-11").json()


def test_manual_batch_preserves_raw_and_original_ref_shapes(setup):
    cfg,c=setup;emp,_=enroll(c)
    body=punch(1,23,"08:00")+punch(2,23,"17:00")
    afd_id=upload(c,body).json()["afd_id"]
    baseline=get_card(c,emp)
    ignore=dict(action="ignore",nsr=2,device_id=1,reason="Saída em hora incorreta")
    change=[ignore,add("16:45")]
    out=amend(c,emp,change);assert out.status_code==200,out.text
    assert amend(c,emp,change).json()==out.json()
    assert amend(c,emp,[add("15:00")]).status_code==409
    data=inspect(c,emp).json()
    h=data["history"][0]
    assert len(data["history"])==1 and h["actor"]=="write" and h["created_at"]
    assert [r["action"] for r in h["changes"]]==["ignore","add"]
    mid=h["changes"][1]["manual_id"]
    row=get_card(c,emp)["card"]["days"][0]
    assert row["worked"]==525
    assert row["punches"]==[{"device":1,"nsr":1,"time":"08:00"},{"source":"manual","manual_id":mid,"time":"16:45"}]
    assert request(c,"GET",f"/devices/1/afd/{afd_id}").content==body
    assert [r["decision"] for r in data["afd"]]==["accept","ignore"]
    reverse=[dict(action="void",manual_id=mid,reason="Não considerar ajuste"),dict(ignore,action="accept",reason="Restaurar hora original")]
    assert amend(c,emp,reverse,key="teste-correcoes-0002").status_code==200
    assert not inspect(c,emp).json()["manual"]
    assert get_card(c,emp)["sha256"]==baseline["sha256"]
    with connect(cfg.database) as db:
        assert db.execute("SELECT COUNT(*) FROM mark").fetchone()[0]==2
        assert db.execute("SELECT COUNT(*) FROM register_record").fetchone()[0]==2
        assert db.execute("SELECT COUNT(*) FROM manual_punch").fetchone()[0]==1
        assert db.execute("SELECT COUNT(*) FROM review").fetchone()[0]==2


def test_atomic_rollback_for_failed_changes_and_request_validation(setup):
    cfg,c=setup;emp,_=enroll(c)
    assert upload(c,punch(1,23,"08:00")).status_code==201
    changes=[dict(action="ignore",nsr=1,device_id=1,reason="Teste sintético"),add("12:11"),add("12:11")]
    assert amend(c,emp,changes).status_code==409
    data=inspect(c,emp).json()
    assert not data["history"] and not data["manual"] and data["afd"][0]["decision"]=="accept"
    for changes in ([],[add("12:00")]*101,[add("11:00","2026-12-01")],[add("08:00","2026-11-01")],
                    [dict(add("11:00"),timezone="Nao_existe")],[dict(add("11:00"),reason=" ")],
                    [dict(add("11:00"),device_id=1)],[dict(action="void",manual_id=True,reason="Tentativa")]):
        assert amend(c,emp,changes).status_code==422
    assert amend(c,emp,[add("08:00")]).status_code==409
    assert amend(c,emp,[add("12:11")],key="a").status_code==422
    assert amend(c,emp,[add("12:11")]).status_code==200
    assert request(c,"GET",ROOT+emp+"/punch-amendments?month=2026-11&day=2026-12-01").status_code==422
    with connect(cfg.database) as db:
        assert db.execute("SELECT COUNT(*) FROM punch_batch").fetchone()[0]==1


def test_scope_and_closed_snapshot_idempotent_replay(setup):
    cfg,c=setup;emp,post=enroll(c)
    adds=[add("08:00"),add("17:00")]
    assert amend(c,emp,adds,role="view").status_code==404
    other_employee=post("/people",{"name":"Outro","identifier":"012345678902","admitted":"2026-11-23"}).json()["id"]
    with connect(cfg.database) as db:
        db.execute("INSERT INTO employee(company_id,name,identifier,admitted) VALUES (2,'Terceiro',?,'2026-01-01')",(EMP,))
    assert upload(c,punch(1,23,"09:00",worker="012345678902")).status_code==201
    assert amend(c,emp,[dict(action="ignore",device_id=1,nsr=1,reason="Outro vínculo")]).status_code==404
    assert request(c,"GET","/companies/2"+emp+"/punch-amendments?month=2026-11").status_code==404
    receipt=amend(c,emp,adds);assert receipt.status_code==200
    mid=inspect(c,emp).json()["manual"][0]["id"]
    void=[dict(action="void",manual_id=mid,reason="Indevido")]
    assert amend(c,"/people/"+str(other_employee),void).status_code==404
    assert amend(c,emp,void,month="2026-12",key="teste-correcoes-0002").status_code==404
    snap=get_card(c,emp)
    closed=post(emp+"/close",dict(month="2026-11",expected_hash=snap["sha256"]));assert closed.status_code==201
    assert amend(c,emp,adds).json()==receipt.json()
    assert amend(c,emp,void,key="teste-correcoes-0002").status_code==409
    assert inspect(c,emp).json()["closed"]
    assert request(c,"GET",ROOT+emp+"/closings/"+str(closed.json()["id"])).json()["card"]==snap["card"]


def test_concurrent_send_one_batch(setup):
    _,c=setup;emp,_=enroll(c)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(lambda _:amend(c,emp,[add("12:00")]),range(3)))
    assert all(r.status_code==200 for r in results)
    assert len({r.json()["batch_id"] for r in results})==1
    assert len(inspect(c,emp).json()["manual"])==1


def test_fold_gap_rejected_and_history_paginated(setup):
    _,c=setup
    empid=request(c,"POST",ROOT+"/people",json={"name":"Exemplo","identifier":EMP,"admitted":"2020-01-01"}).json()["id"]
    emp="/people/"+str(empid)
    for day,hm in (("2026-11-01","01:30"),("2026-03-08","02:30")):
        assert amend(c,emp,[dict(add(hm,day),timezone="America/New_York")],month=day[:7]).status_code==422
    for i in range(11):
        assert amend(c,emp,[add(f"09:{i:02d}")],key=f"teste-lote-0000-{i:02d}").status_code==200
    r=inspect(c,emp).json();assert len(r["history"])==10 and r["next_before"]
    tail=request(c,"GET",ROOT+emp+"/punch-amendments?month=2026-11&before="+str(r["next_before"])).json()
    assert len(tail["history"])==1 and tail["next_before"] is None
    assert tail["history"][0]["id"]<r["history"][-1]["id"]
