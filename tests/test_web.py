from hashlib import sha256

import httpx
import pytest
from fastapi.testclient import TestClient

from app import worker
from app.auth import hash_password
from app.config import Config
from app.db import connect, initialize
from app.main import create_app


KEY = "fake-connector-token-not-for-network"
UUID = "00000000-0000-0000-0000-000000000001"
PASS = "teste-ficticio12345"


def line(nsr, worker_id="012345678901"):
    return f"{nsr:09d}3" + "291120260815" + worker_id + "\r\n"


@pytest.fixture
def setup(tmp_path):
    config = Config(tmp_path / "ponto.sqlite", "https://connector.test", KEY)
    initialize(config.database)
    with connect(config.database) as db:
        db.executemany("INSERT INTO company(id,name) VALUES (?,?)", [(1,"Teste"),(2,"Isolada")])
        db.executemany("INSERT INTO device(id,company_id,name,connector_uuid,timezone) VALUES (?,?,?,?,?)",
                       [(1,1,"REP 1",UUID,"America/Bahia"),(2,2,"REP 2",None,"America/Bahia")])
        db.executemany("INSERT INTO account(username,password_hash) VALUES (?,?)",
                       [(role,hash_password(PASS)) for role in ("view","write")])
        db.executemany("INSERT INTO membership VALUES (?,1,?)", [("view","viewer"),("write","operator")])
    with TestClient(create_app(config)) as client:
        yield config,client


def request(client, method, path, role="write", **kwargs):
    return client.request(method, "/api/v1" + path, auth=(role,PASS), **kwargs)


def upload(client, data, device=1, role="write"):
    return request(client, "POST", f"/devices/{device}/afd", role, content=data,
                   headers={"Content-Type":"application/octet-stream","X-AFD-Filename":"original.txt"})


def enqueue(config, clock):
    with connect(config.database) as db:
        db.execute("BEGIN IMMEDIATE")
        return worker.enqueue(db, 1, "test", clock)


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


def test_worker_http_contract_checkpoint_collision_and_resume(setup, monkeypatch):
    config, client = setup
    payloads = []
    frames = [line(1)+line(2), line(4), line(3)+line(4), ""]
    def handle(req):
        import json
        assert str(req.url) == f"https://connector.test/api/devices/{UUID}/afd/download"
        assert req.headers["x-api-key"] == KEY
        payload = json.loads(req.content)
        assert not (payload.get("full") and payload.get("nsr_start"))
        payloads.append(payload)
        return httpx.Response(200, json={"Ok":{"filename":"afd.txt","content":frames.pop(0)}})
    original_client = httpx.Client
    monkeypatch.setattr(worker.httpx,"Client",lambda **kw: original_client(transport=httpx.MockTransport(handle),**kw))
    for i, expected in enumerate((2,2,4,4), start=1):
        job_id = enqueue(config, i*100)
        assert worker.run_once(config, clock=lambda: i*100)
        assert checkpoint(config) == expected
        top = request(client, "GET", "/devices/1/jobs").json()[0]
        assert top["id"] == job_id
        if i == 4:
            assert top["notice"] == "Nenhuma marcação encontrada no intervalo" and top["error"] is None
        assert top["status"] == ("failed" if i == 2 else "done")
    assert payloads == [{"full":True},{"full":False,"nsr_start":3},{"full":False,"nsr_start":3},{"full":False,"nsr_start":5}]
    assert len(request(client, "GET", "/devices/1/marks").json()) == 4


def test_scheduler_expired_lease_and_retries(setup):
    config, _ = setup
    with connect(config.database) as db:
        db.execute("UPDATE device SET interval_seconds=60 WHERE id=1")
    job,_,lease = worker.claim(config,100)
    assert worker.claim(config,101) is None
    next_job,_,next_lease = worker.claim(config,220)
    assert next_job["id"] == job["id"] and next_lease != lease
    assert worker.run_once(config, fetch=lambda *_: (_ for _ in ()).throw(worker.CollectionError("indisponível no teste")), clock=lambda: 340)
    with connect(config.database) as db:
        assert db.execute("SELECT status,attempts FROM job").fetchone()[:] == ("failed",3)
    assert checkpoint(config) == 0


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
    enqueue(config,100)
    assert worker.run_once(config,fetch=lambda *_:("sintetico.afd",payload),clock=lambda:100)
    row=request(client,"GET","/devices/1/jobs").json()[0]
    assert row["status"]=="done" and row["error"] is None
    assert row["notice"]=="Nenhuma marcação encontrada no intervalo"
    assert row["afd_id"] and checkpoint(config)==0
