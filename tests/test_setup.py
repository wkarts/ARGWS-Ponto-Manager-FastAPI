from concurrent.futures import ThreadPoolExecutor
import re

import pytest
from fastapi.testclient import TestClient

from app import bootstrap
from app.auth import check_password, hash_password
from app.config import Config
from app.db import connect
from app.main import create_app

ORIGIN = "https://ponto.test"
TOKEN = "0123456789abcdef" * 4  # Test fixture only
PASSWORD = "Minha-senha-ficticia!034"


@pytest.fixture
def install(tmp_path, monkeypatch):
    for name in ("PONTO_WEB_BOOTSTRAP_TOKEN","PONTO_WEB_BOOTSTRAP_TOKEN_FILE","PONTO_WEB_BOOTSTRAP_ORIGIN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PONTO_WEB_BOOTSTRAP_TOKEN", TOKEN)
    config = Config(tmp_path/"web.sqlite")
    with TestClient(create_app(config), base_url=ORIGIN) as c:
        yield config, c


def form(c):
    r = c.get("/setup")
    assert r.status_code == 200
    csrf = re.search(r'name="csrf" value="([0-9a-f]{64})"', r.text).group(1)
    return {"csrf":csrf,"username":"gestor","token":TOKEN,"password":PASSWORD,"confirmation":PASSWORD}


def post(c, data, origin=ORIGIN):
    return c.post("/setup", headers={"Origin":origin}, data=data, follow_redirects=False)


def test_first_access_no_leak_and_basic_afterwards(install):
    cfg,c = install
    home = c.get("/", follow_redirects=False)
    assert home.status_code == 303 and home.headers["location"] == "/setup"
    assert "www-authenticate" not in home.headers
    initial = c.get("/setup")
    assert TOKEN not in initial.text and PASSWORD not in initial.text
    assert "form-action 'self'" in initial.headers["content-security-policy"]
    assert "no-store" in initial.headers["cache-control"]
    assert "same-origin" == initial.headers["referrer-policy"]
    assert all(term in initial.headers["set-cookie"] for term in ("Secure","HttpOnly","SameSite=strict"))
    assert c.get("/setup/style.css").headers["content-type"].startswith("text/css")
    assert c.get("/api/v1/companies").status_code == 401
    seed = form(c)
    r = post(c, seed | {"confirmation":"other secret confirmation"})
    assert r.status_code == 422 and TOKEN not in r.text and PASSWORD not in r.text
    r = post(c, seed)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert TOKEN not in r.headers["location"] and TOKEN not in r.text and PASSWORD not in r.text
    with connect(cfg.database) as db:
        user = db.execute("SELECT * FROM account").fetchone()
        assert user["username"] == "gestor" and user["administrator"] == 1
        assert PASSWORD not in user["password_hash"] and check_password(PASSWORD, user["password_hash"])
    assert c.get("/",follow_redirects=False).status_code == 401
    assert c.get("/api/v1/companies",auth=("gestor",PASSWORD)).json()["administrator"]
    assert post(c,seed | {"username":"outro"}).status_code == 404
    assert c.get("/setup").status_code == 404


def test_origin_cookie_and_token_file_controls(install, tmp_path, monkeypatch):
    cfg,c = install
    seed = form(c)
    assert post(c, seed, "https://externo.test").status_code == 403
    assert post(c, seed, "null").status_code == 403
    assert c.post("/setup", data=seed).status_code == 403
    assert post(c, seed | {"csrf":"a"*64}).status_code == 403
    assert c.post("/setup", json=seed, headers={"Origin":ORIGIN}).status_code == 400
    assert post(c, seed | {"username":"x"*4096}).status_code == 400
    with TestClient(create_app(cfg), base_url=ORIGIN) as other:
        assert post(other, seed).status_code == 403
    secret = tmp_path/"secret.txt"
    monkeypatch.setenv("PONTO_WEB_BOOTSTRAP_TOKEN_FILE",str(secret))
    assert c.get("/setup").status_code == 503  # Configured but missing file never falls back
    rotate = "a" * 64
    secret.write_text(rotate + "\n")
    assert post(c, seed).status_code == 403  # A rotated token invalidates old challenge
    monkeypatch.setenv("PONTO_WEB_BOOTSTRAP_ORIGIN","https://private.test")
    assert c.get("/setup").status_code == 503
    monkeypatch.setenv("PONTO_WEB_BOOTSTRAP_ORIGIN",ORIGIN)
    assert post(c,form(c) | {"token":rotate}).status_code == 303


def test_plain_http_only_loopback(install):
    config, _ = install
    with TestClient(create_app(config),base_url="http://ponto.test") as c:
        assert c.get("/setup").status_code == 503
    with TestClient(create_app(config),base_url="http://localhost:48150") as c:
        assert "Secure" not in c.get("/setup").headers["set-cookie"]
        assert post(c,form(c), "http://localhost:48150").status_code == 303


def test_throttle_persistent_and_expiry(install, monkeypatch):
    cfg,c = install
    counts = 1_700_000_000
    monkeypatch.setattr(bootstrap.time, "time", lambda: counts)
    seed = form(c)
    for _ in range(bootstrap.ATTEMPTS):
        assert post(c, seed | {"token":"x"*64}).status_code == 403
    with TestClient(create_app(cfg),base_url=ORIGIN) as c2:
        blocked = post(c2, form(c2))
        assert blocked.status_code == 429 and blocked.headers["retry-after"] == str(bootstrap.WINDOW)
        counts += bootstrap.WINDOW + 1
        assert post(c2,form(c2)).status_code == 303


def test_one_account_created_by_concurrent_operators(install):
    cfg,c = install
    seed = form(c)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda name: post(c,seed | {"username":name}).status_code,["gestor","outro"]))
    assert sorted(results) == [303,404]
    with connect(cfg.database) as db:
        assert db.execute("SELECT COUNT(*) FROM account").fetchone()[0] == 1


def test_any_existing_account_is_enough_to_disable_setup(install):
    cfg,c = install
    seed = form(c)
    with connect(cfg.database) as db:
        db.execute("INSERT INTO account VALUES (?,?,0)",("leitor",hash_password(PASSWORD)))
    assert post(c,seed).status_code == c.get("/setup").status_code == 404
    assert c.get("/",follow_redirects=False).status_code == 401



def test_browser_installed_database_cannot_be_claimed_again_even_without_accounts(install):
    cfg,c = install
    seed = form(c)
    assert post(c,seed).status_code == 303
    with connect(cfg.database) as db:
        db.execute("DELETE FROM account")
    assert c.get("/setup").status_code == 404
    assert c.get("/",follow_redirects=False).status_code == 401
    assert post(c,seed | {"username":"outro"}).status_code == 404


def test_empty_optional_compose_values_use_direct_secret_and_loopback(install, monkeypatch):
    config, _ = install
    monkeypatch.setenv("PONTO_WEB_BOOTSTRAP_TOKEN_FILE", "")
    monkeypatch.setenv("PONTO_WEB_BOOTSTRAP_ORIGIN", "")
    with TestClient(create_app(config), base_url="http://127.0.0.1:48150") as c:
        assert post(c, form(c), "http://127.0.0.1:48150").status_code == 303
