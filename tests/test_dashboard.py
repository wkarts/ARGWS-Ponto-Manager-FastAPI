from datetime import datetime, timezone
import json

import pytest

from app import dashboard as dash
from app.afd import persist
from app.db import connect
from test_web import line, request, setup, upload


DAY = "2026-11-29"
BASE = "/companies/1/dashboard"
PERIOD = "?start="+DAY+"&end=2026-11-30"


@pytest.fixture(autouse=True)
def wallclock(monkeypatch):
    monkeypatch.setattr(dash,"_now",lambda:datetime(2026,11,30,12,tzinfo=timezone.utc))


def test_aggregate_scope_and_no_sensitive_values(setup):
    config,c=setup
    first=line(1).encode() + line(2).encode() + line(3).encode()
    assert upload(c,first).status_code==201
    for nsr, states in [(1,["accept","ignore"]),(2,["accept"])]:
        for state in states:
            assert request(c,"POST",f"/devices/1/marks/{nsr}/review",json={"decision":state,"reason":"PII review example"}).status_code==201
    with connect(config.database) as db:
        dev=db.execute("SELECT * FROM device WHERE id=1").fetchone()
        other=db.execute("SELECT * FROM device WHERE id=2").fetchone()
        same=persist(db,dev,"sensitive-remote.txt",first,"hidden-synthetic",advance=True)
        foreign=persist(db,other,"private-foreign.txt",line(33,"098765432109").encode(),"other actor")
        db.execute("UPDATE afd_receipt SET received_at='2026-11-30 00:00:00' WHERE afd_id IN (?,?)",(same["afd_id"],foreign["afd_id"]))
        db.execute("UPDATE device SET interval_seconds=300 WHERE id=1")
        rows=[
            (1,"done","2026-11-29 00:00:00",0,None,None),
            (1,"done","2026-11-29 00:01:00",0,None,same["afd_id"]),
            (1,"failed","2026-11-30 23:59:59",0,None,None),
            (1,"running","2026-11-22 10:00:00",0,1,None),
            (2,"failed","2026-11-29 00:00:00",0,None,None),
        ]
        for device,status,created,avail,lease,afd_id in rows:
            db.execute("""INSERT INTO job(device_id,status,created_at,actor,available_at,lease_until,afd_id,error)
                VALUES(?,?,?,'secret-account',?,?,?,'secret diagnostic')""",
                       (device,status,created,avail,lease,afd_id))
    result=request(c,"GET",BASE+PERIOD,"view")
    assert result.status_code==200,result.text
    value=result.json()
    assert value["marks"]=={"total":3,"unreviewed":1,"accepted":1,"ignored":1}
    assert value["afd"]=={"files":1,"receipts":2,"origins":{"upload":1,"connector":1}}
    assert value["collections"]=={"total":3,"pending":0,"running":0,"done":2,"failed":1,"done_without_file":1,
                                   "last_request":{"status":"failed","created_at":"2026-11-30 23:59:59"}}
    assert value["equipment"]=={"registered":1,"linked":1}
    assert value["legacy_queue"]=={"pending":0,"running":1,"expired":1}
    assert value["connector_configuration"]=="not_configured"
    assert value["receiver"]=={"establishments":1,"enabled":0,"last_delivery":None}
    assert value["missing"]==[]
    assert value["daily"]==[{"day":DAY,"marks":3,"afd_receipts":0,"requests":2},
                              {"day":"2026-11-30","marks":0,"afd_receipts":2,"requests":1}]
    payload=json.dumps(value)
    for absent in ("PII review example","012345678901","098765432109","secret-account","sensitive-remote",
                   "private-foreign","hidden-synthetic","secret diagnostic"):
        assert absent not in payload
    assert request(c,"GET",BASE+PERIOD,"write").json()==value
    assert request(c,"GET","/companies/2/dashboard"+PERIOD,"view").status_code==404
    assert request(c,"GET","/companies/999/dashboard"+PERIOD,"write").status_code==404
    r=c.get("/api/v1"+BASE+PERIOD)
    assert r.status_code==401


def test_blank_states_default_and_invalid_periods(setup):
    config,c=setup
    blank=request(c,"GET",BASE).json()
    assert blank["period"]=={"start":"2026-11-24","end":"2026-11-30","today_utc":"2026-11-30","max_days":62}
    assert blank["missing"]==["marks","afd_receipts","collection_requests"]
    assert blank["collections"]["last_request"] is None
    assert blank["marks"]["total"]==0
    assert len(blank["daily"])==7
    errors=["?start=2026-11-29","?end=2026-11-30","?start=2025-11-29&end=2026-11-30",
            "?start=2026-11-30&end=2026-11-29","?start=2026-11-29&end=2026-12-01"]
    assert all(request(c,"GET",BASE+q).status_code==422 for q in errors)
    with connect(config.database) as db:
        db.execute("INSERT INTO membership VALUES ('write',2,'operator')")
        db.execute("INSERT INTO company VALUES (3,'Sem REP')")
        db.execute("INSERT INTO membership VALUES ('view',3,'viewer')")
    assert request(c,"GET","/companies/2/dashboard").json()["connector_configuration"]=="not_configured"
    no_devices=request(c,"GET","/companies/3/dashboard",role="view").json()
    assert no_devices["equipment"]["registered"]==0
    assert no_devices["connector_configuration"]=="not_configured"


def test_receiver_token_and_delivery_states_are_separate_and_scoped(setup):
    config,c=setup
    with connect(config.database) as db:
        local_site=db.execute("SELECT establishment_id FROM device WHERE id=1").fetchone()[0]
        remote_site=db.execute("SELECT establishment_id FROM device WHERE id=2").fetchone()[0]
        db.executemany("INSERT INTO establishment_receiver(establishment_id,token_hash,issued_at) VALUES (?,?,?)",[
            (local_site,b"a"*32,"2026-11-29 12:30:00"),(remote_site,b"b"*32,"2026-11-29 12:30:00")])
    lookup=lambda:request(c,"GET",BASE+PERIOD,"view").json()
    enabled=lookup()
    assert enabled["connector_configuration"]=="awaiting_delivery"
    assert enabled["receiver"]=={"establishments":1,"enabled":1,"last_delivery":None}
    with connect(config.database) as db:
        for cid,site in ((1,local_site),(2,remote_site)):
            device=db.execute("SELECT * FROM device WHERE id=?",(cid,)).fetchone()
            original=line(20+cid).encode()
            file=persist(db,device,"delivery.txt",original,"synthetic-local")
            db.execute("""INSERT INTO connector_push_delivery
                (company_id,establishment_id,delivery_id,device_id,rep_uid,filename,sha256,afd_id,byte_kind,accepted_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",(cid,site,f"00000000-0000-0000-0000-00000000000{cid}",cid,
                    f"10000000-0000-0000-0000-00000000000{cid}","delivery.txt",file["sha256"],
                    file["afd_id"],"normalized_connector",f"2026-11-30 11:0{cid}:00"))
    delivered=lookup()
    assert delivered["connector_configuration"]=="received"
    assert delivered["receiver"]=={"establishments":1,"enabled":1,"last_delivery":"2026-11-30 11:01:00"}
    assert "token" not in json.dumps(delivered)
