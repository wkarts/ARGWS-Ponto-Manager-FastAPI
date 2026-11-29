from base64 import b64encode
from hashlib import sha256
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth import hash_password
from app.config import Config
from app.db import connect, initialize
from app.establishments import headquarters_id, issue_receiver_token
from app.push_receiver import PREFIX, PUSH_PATH
from app.main import create_app


UUID = "00000000-0000-0000-0000-000000000001"
PASS = "teste-ficticio12345"


def line(nsr, worker_id="012345678901"):
    return f"{nsr:09d}3" + "291120260815" + worker_id + "\r\n"


@pytest.fixture
def setup(tmp_path):
    config = Config(tmp_path / "ponto.sqlite")
    initialize(config.database)
    with connect(config.database) as db:
        db.executemany("INSERT INTO company(id,name) VALUES (?,?)", [(1,"Teste"),(2,"Isolada")])
        db.executemany("INSERT INTO device(id,company_id,name,connector_uuid,timezone) VALUES (?,?,?,?,?)",
                       [(1,1,"REP 1",UUID,"America/Bahia"),(2,2,"REP 2",None,"America/Bahia")])
        db.executemany("INSERT INTO account(username,password_hash) VALUES (?,?)",
                       [(role,hash_password(PASS)) for role in ("view","write")])
        db.executemany("INSERT INTO membership VALUES (?,1,?)", [("view","viewer"),("write","operator")])
        db.execute("""INSERT INTO establishment_grant(username,establishment_id,role)
            SELECT username,?,role FROM membership WHERE company_id=1""",(headquarters_id(db,1),))
    with TestClient(create_app(config),base_url="https://testserver") as client:
        yield config,client


def request(client, method, path, role="write", **kwargs):
    return client.request(method, "/api/v1" + path, auth=(role,PASS), **kwargs)


def upload(client, data, device=1, role="write"):
    return request(client, "POST", f"/devices/{device}/afd", role, content=data,
                   headers={"Content-Type":"application/octet-stream","X-AFD-Filename":"original.txt"})


def issue(config,company_id=1,establishment_id=None):
    with connect(config.database) as db:
        return issue_receiver_token(db,establishment_id or headquarters_id(db,company_id))[0]


def delivery(raw,rep_id=UUID,delivery_id=None,filename="normalizado.afd"):
    return {"delivery_id":str(delivery_id or uuid4()),"rep_id":rep_id,"filename":filename,
            "content_b64":b64encode(raw).decode("ascii"),"sha256":sha256(raw).hexdigest()}


def push(client,token,data):
    return client.post(PUSH_PATH,headers={"Authorization":"Bearer "+token},json=data)


def connector_state(client,token,rep_id=UUID):
    return client.get(PREFIX+"/state",headers={"Authorization":"Bearer "+token},params={"rep_id":rep_id})


def checkpoint(config):
    with connect(config.database) as db:
        return db.execute("SELECT last_nsr FROM device WHERE id=1").fetchone()[0]


def test_admin_panel_original_idempotence_isolation_and_review(setup):
    config, client = setup
    assert client.get("/").status_code == 401
    html = client.get("/", auth=("view",PASS))
    assert html.status_code == 200 and "Ponto Manager Web" in html.text
    assert "no-store" in html.headers["cache-control"]
    raw = b"\xef\xbb\xbf" + (line(4) + line(5)).encode()
    assert upload(client,raw,role="view").status_code == 404
    assert upload(client,raw,device=2).status_code == 404
    first = upload(client,raw)
    assert first.status_code == 201
    result = first.json()
    assert result["inserted"] == 2
    assert result["sha256"] == sha256(raw).hexdigest()
    again = upload(client,raw).json()
    assert again["afd_id"] == result["afd_id"] and again["duplicates"] == 2
    assert checkpoint(config) == 0
    original = request(client, "GET", f"/devices/1/afd/{result['afd_id']}", "view")
    assert original.content == raw and original.headers["x-content-sha256"] == result["sha256"]
    assert request(client, "GET", f"/devices/2/afd/{result['afd_id']}").status_code == 404
    assert request(client, "GET", "/devices/1/marks?day=2026-11-29&after_nsr=4").json()[0]["nsr"] == 5
    assert request(client, "POST", "/devices/1/marks/5/review", json={"decision":"ignore","reason":"Teste revisão"}).status_code == 201
    assert request(client, "GET", "/devices/1/marks/5/review").json()[0]["reason"] == "Teste revisão"
    assert request(client, "GET", "/devices/1/marks?after_nsr=4").json()[0]["decision"] == "ignore"
    assert upload(client,line(5,"111111111111").encode()).status_code == 422
    assert len(request(client, "GET", "/devices/1/afd").json()) == 1


def test_push_checkpoint_gap_and_resume_without_server_polling(setup, monkeypatch):
    config,c=setup; token=issue(config)
    assert connector_state(c,token).json()["state"] == {"last_nsr":0,"next_nsr":1}
    initial=delivery((line(1)+line(2)).encode())
    accepted=push(c,token,initial)
    assert accepted.status_code==201 and accepted.json()=={
        "delivery_id":initial["delivery_id"],"sha256":initial["sha256"],"status":"accepted"}
    replay=push(c,token,initial)
    assert replay.status_code==200 and replay.json()["status"]=="duplicate"
    assert checkpoint(config)==2
    missing=delivery(line(4).encode())
    failed=push(c,token,missing)
    assert failed.status_code==422 and "Lacuna de NSR" in failed.json()["detail"]
    assert checkpoint(config)==2
    assert push(c,token,delivery((line(3)+line(4)).encode())).status_code==201
    assert checkpoint(config)==4
    assert connector_state(c,token).json()["state"]["next_nsr"]==5
    def no_network(*args,**kwargs):
        pytest.fail("O botão da VPS não pode iniciar rede para o Conector local")
    import socket
    monkeypatch.setattr(socket.socket,"connect",no_network)
    monkeypatch.setattr(socket,"getaddrinfo",no_network)
    taken=request(c,"POST","/devices/1/collect",json={})
    assert taken.status_code==202,taken.text
    jobs=request(c,"GET","/devices/1/jobs").json()
    assert any(j["id"]==taken.json()["id"] for j in jobs)
    assert checkpoint(config)==4
    with connect(config.database) as db:
        assert db.execute("SELECT COUNT(*) FROM job").fetchone()[0]==0
    assert len(request(c,"GET","/devices/1/marks").json())==4


def test_parse_iso_671_and_cross_origin_write(setup):
    config, client = setup
    raw = b"00000000132026-11-29T01:21:00+0000012345678901\n"
    assert upload(client, raw).status_code == 201
    assert request(client, "GET", "/devices/1/marks").json()[0]["local_day"] == "2026-11-28"
    r = request(client,"POST","/devices/1/collect",json={},headers={"Sec-Fetch-Site":"cross-site"})
    assert r.status_code == 403
    assert request(client,"POST","/devices/1/collect",content="").status_code == 415


@pytest.mark.parametrize("payload", [b"0000000001HEADER\r\n", b"0000000012CONFIG\r\n"])
def test_valid_frame_without_marks_warns_and_preserves_cursor(setup,payload):
    config,client=setup
    accepted=push(client,issue(config),delivery(payload))
    assert accepted.status_code==201
    assert checkpoint(config)==0
    with connect(config.database) as db:
        row=db.execute("SELECT byte_kind,afd_id FROM connector_push_delivery").fetchone()
        assert row["byte_kind"]=="normalized_connector" and row["afd_id"]
