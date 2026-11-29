from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app import push_commands as commands
from app.db import connect
from app.main import create_app
from app.push_receiver import PREFIX
from test_web import UUID, connector_state, delivery, issue, line, push, request, setup

ROOT=PREFIX+"/commands"
BRANCH="00000000-0000-0000-0000-000000000121"
OTHER="00000000-0000-0000-0000-000000000122"


@pytest.fixture
def now(monkeypatch):
    moment=SimpleNamespace(value=1000000)
    monkeypatch.setattr(commands,"time",SimpleNamespace(time=lambda:moment.value))
    return moment


def ask(c,token,rep=UUID,**extra):
    return c.post(ROOT+"/claim",headers={"Authorization":"Bearer "+token},json={"rep_id":rep,**extra})


def result(c,token,claim,status="empty",deliv=None,**extra):
    return c.post(ROOT+"/"+claim["command_id"]+"/complete",headers={"Authorization":"Bearer "+token},json={
        "rep_id":claim["rep_id"],"status":status,"lease_token":claim["lease_token"],"delivery_id":deliv,**extra})


def queue(c,device=1,role="write"):
    return request(c,"POST",f"/devices/{device}/collect",role,json={})


def test_claim_concurrent_queue_unique_and_empty_replay(setup,now):
    cfg,c=setup
    assert queue(c).status_code==409
    token=issue(cfg)
    assert ask(c,token).status_code==204
    assert queue(c,role="view").status_code==404
    with ThreadPoolExecutor(max_workers=3) as pool:
        queued=list(pool.map(lambda _:queue(c),range(3)))
    ids={r.json()["id"] for r in queued}
    assert all(r.status_code==202 for r in queued) and len(ids)==1
    with ThreadPoolExecutor(max_workers=3) as pool:
        claimed=list(pool.map(lambda _:ask(c,token),range(3)))
    assert [x.status_code for x in claimed].count(204)==2
    ack=next(x for x in claimed if x.status_code==200)
    assert ack.headers["Cache-Control"]=="no-store"
    leased=ack.json()
    assert leased["lease_expires_at"] == datetime.fromtimestamp(now.value+360,timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")
    assert leased["command_id"] in ids and leased["operation"]=="collect_afd"
    assert queue(c).json()["id"]==leased["command_id"]
    response=result(c,token,leased)
    assert response.status_code==200 and response.json()["status"]=="empty" and response.json()["sha256"] is None
    now.value+=commands.LEASE_SECONDS*2
    with TestClient(create_app(cfg),base_url="https://testserver") as restarted:
        assert result(restarted,token,leased).json()==response.json()
        assert result(restarted,token,leased,"failed").status_code==409
        assert ask(restarted,token).status_code==204
    assert connector_state(c,token).json()["state"]["last_nsr"]==0
    history=request(c,"GET","/devices/1/jobs","view").json()
    assert history[0]["status"]=="done" and "Nenhuma marcação" in history[0]["notice"]
    assert not ({"lease_token","lease_hash","token"} & history[0].keys())
    with connect(cfg.database) as db:
        n=db.execute("SELECT count(*) FROM connector_command WHERE device_id=1").fetchone()[0]
        assert n==1 and leased["lease_token"] not in "\n".join(db.iterdump())


def test_attempts_timeout_token_rotation_and_stale_completion(setup,now):
    cfg,c=setup
    token=issue(cfg)
    first_command=queue(c).json()["id"]
    first=ask(c,token).json()
    assert result(c,token,first,lease_token=str(uuid4())).status_code==409
    now.value+=commands.LEASE_SECONDS
    assert result(c,token,first).status_code==409
    second=ask(c,token).json()
    assert second["command_id"]==first_command and second["lease_token"]!=first["lease_token"]
    assert result(c,token,first).status_code==409
    now.value+=commands.LEASE_SECONDS
    third=ask(c,token).json()
    assert third["lease_expires_at"] == datetime.fromtimestamp(now.value+180,timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")
    assert third["command_id"]==first_command and third["lease_token"]!=second["lease_token"]
    now.value+=commands.LEASE_SECONDS
    assert ask(c,token).status_code==204
    assert result(c,token,third).status_code==409
    history=request(c,"GET","/devices/1/jobs","view").json()[0]
    assert history["result"]=="expired" and history["attempts"]==commands.MAX_ATTEMPTS
    inactive=queue(c).json()["id"]
    assert inactive!=first_command
    now.value+=commands.QUEUE_SECONDS
    assert ask(c,token).status_code==204
    queued=queue(c).json()["id"]
    rotated=issue(cfg)
    assert ask(c,token).status_code==401
    final=ask(c,rotated).json()
    assert final["command_id"]==queued
    assert result(c,token,final,"failed").status_code==401
    assert result(c,rotated,final,"failed",str(uuid4())).status_code==422
    assert result(c,rotated,final,"failed").status_code==200
    assert connector_state(c,rotated).json()["state"]["last_nsr"]==0


def test_delivered_requires_durable_new_receipt_same_rep_and_company(setup,now):
    cfg,c=setup
    with connect(cfg.database) as db:
        branch=db.execute("INSERT INTO establishment(company_id,name) VALUES(1,'Filial de teste')").lastrowid
        db.execute("INSERT INTO device(company_id,establishment_id,name,connector_uuid,timezone) VALUES(1,?,'REP filial',?,'UTC')",(branch,BRANCH))
        db.execute("UPDATE device SET connector_uuid=? WHERE id=2",(OTHER,))
    token,sibling,third=issue(cfg),issue(cfg,establishment_id=branch),issue(cfg,company_id=2)
    prior=delivery(line(1).encode())
    assert push(c,token,prior).status_code==201
    command=queue(c).json()["id"]
    assert ask(c,sibling).status_code==403 and ask(c,token,BRANCH).status_code==403
    assert ask(c,token,OTHER).status_code==403
    assert ask(c,token,device_id=1).status_code==422
    assert ask(c,token,operation="arbitrary").status_code==422
    ack=ask(c,token).json()
    assert ack["command_id"]==command
    assert result(c,sibling,ack).status_code==403
    assert result(c,sibling,ack,rep_id=BRANCH).status_code==404
    assert result(c,third,ack,rep_id=OTHER).status_code==404
    assert result(c,token,ack,"delivered",prior["delivery_id"]).status_code==409
    assert push(c,token,prior).status_code==200  # retries do not mint a new receipt
    assert result(c,token,ack,"delivered",prior["delivery_id"]).status_code==409
    own=delivery(line(2).encode())
    foreign=delivery(line(1).encode(),rep_id=BRANCH)
    assert push(c,sibling,foreign).status_code==201
    assert result(c,token,ack,"delivered",foreign["delivery_id"]).status_code==409
    assert result(c,token,ack,"delivered",own["delivery_id"]).status_code==409
    assert push(c,token,own).status_code==201
    assert result(c,token,ack,"delivered").status_code==422
    completed=result(c,token,ack,"delivered",own["delivery_id"])
    assert completed.status_code==200 and completed.json()["sha256"]==own["sha256"]
    assert completed.json()==result(c,token,ack,"delivered",own["delivery_id"]).json()
    assert connector_state(c,token).json()["state"]["last_nsr"]==2
    assert queue(c).status_code==202
    after=ask(c,token).json()
    assert result(c,token,after,"delivered",own["delivery_id"]).status_code==409
    with connect(cfg.database) as db:
        row=db.execute("SELECT delivery_id,delivery_sha256,afd_id FROM connector_command WHERE state='delivered'").fetchone()
        assert tuple(row)==(own["delivery_id"],own["sha256"],2+1)


def test_commands_require_https_valid_bearer_and_bounded_no_echo(setup):
    cfg,c=setup
    token=issue(cfg)
    assert c.post(ROOT+"/claim",json={"rep_id":UUID}).status_code==401
    assert ask(c,"pmr_"+"X"*43).status_code==401
    with TestClient(create_app(cfg),base_url="http://testserver") as plaintext:
        result=plaintext.post(ROOT+"/claim",headers={"Authorization":"Bearer "+token,"X-Forwarded-Proto":"https"},json={"rep_id":UUID})
        assert result.status_code==403
    r=ask(c,token,rep=token)
    assert r.status_code==422 and token not in r.text
    r=ask(c,token,not_allowed="x"*commands.BODY_LIMIT)
    assert r.status_code==413
