from hashlib import sha256
import re

from fastapi.testclient import TestClient

from app import web_session
from app.auth import hash_password
from app.db import connect
from app.main import create_app
from app.push_receiver import PUSH_PATH
from test_setup import install, form as setup_form, post as post_setup
from test_web import PASS, UUID, delivery, issue, line, setup

BROWSER_HTML = {"Accept":"text/html"}


def form(c,username="write",password=PASS):
    r=c.get("/login",follow_redirects=False)
    assert r.status_code==200,r.text
    proof=re.search(r'name="proof" value="([A-Za-z0-9_-]{43})"',r.text).group(1)
    return {"username":username,"password":password,"proof":proof}


def login(c,credentials,origin="https://testserver"):
    return c.post("/login",data=credentials,headers={"Origin":origin},follow_redirects=False)


def csrf_header(c,origin="https://testserver"):
    state=c.get("/api/v1/auth/session").json()
    assert state["kind"]=="session"
    return {"Origin":origin,"X-CSRF-Token":state["csrf_token"]}


def test_first_access_preserves_setup_then_browser_session(install):
    config,c=install
    assert c.get("/",headers=BROWSER_HTML,follow_redirects=False).headers["location"]=="/setup"
    assert c.get("/login",follow_redirects=False).headers["location"]=="/setup"
    seed=setup_form(c)
    assert post_setup(c,seed).status_code==303
    tologin=c.get("/",headers=BROWSER_HTML,follow_redirects=False)
    assert tologin.status_code==303 and tologin.headers["location"]=="/login"
    proof=form(c,"gestor",seed["password"])
    r=login(c,proof,"https://ponto.test")
    assert r.status_code==303 and r.headers["location"]=="/"
    assert seed["password"] not in r.text
    session=c.cookies[web_session.SESSION]
    header=next(x for x in r.headers.get_list("set-cookie") if x.startswith(web_session.SESSION+"="))
    assert all(attr in header for attr in ("HttpOnly","Secure","SameSite=strict","Path=/","Max-Age=28800"))
    with connect(config.database) as db:
        s=db.execute("SELECT * FROM web_session").fetchone()
        assert bytes(s["token_hash"])==sha256(session.encode()).digest()
        assert s["username"]=="gestor" and s["revoked_at"] is None
    desc=c.get("/api/v1/auth/session").json()
    assert session not in str(desc) and len(desc["csrf_token"])==64
    assert c.get("/").status_code==200
    assert c.get("/api/v1/companies").json()["administrator"] is True
    assert c.get("/setup").status_code==404
    assert c.get("/login",follow_redirects=False).status_code==303


def test_cookie_write_origin_csrf_basic_and_bearer_stay_separate(setup):
    config,c=setup
    auth=("write",PASS)
    r=c.get("/api/v1/auth/session",auth=auth)
    assert r.status_code==200 and r.json()=={"kind":"basic"}
    proof=form(c)
    assert login(c,proof,"https://outside.test").status_code==403
    assert login(c,proof|{"proof":"X"*43}).status_code==403
    with TestClient(create_app(config),base_url="https://testserver") as other:
        assert login(other,proof).status_code==403
    assert login(c,proof).status_code==303
    token=issue(config)
    d=delivery(line(1).encode())
    assert c.post(PUSH_PATH,json=d).status_code==401
    assert c.post("/api/v1/devices/1/afd",content=line(2).encode(),
        headers={"Content-Type":"application/octet-stream"}).status_code==403
    accepted=c.post(PUSH_PATH,headers={"Authorization":"Bearer "+token},json=d)
    assert accepted.status_code==201
    assert c.get("/api/v1/companies",headers={"Authorization":"Bearer "+token}).status_code==401
    assert c.get("/api/v1/companies",auth=("not-a-user",PASS)).status_code==401
    hdr=csrf_header(c)
    review={"decision":"ignore","reason":"Conferência sintética"}
    path="/api/v1/devices/1/marks/1/review"
    assert c.post(path,headers={"Origin":"https://testserver"},json=review).status_code==403
    assert c.post(path,headers=hdr|{"Origin":"https://sibling.testserver"},json=review).status_code==403
    assert c.post(path,headers=hdr|{"Sec-Fetch-Site":"cross-site"},json=review).status_code==403
    no_origin={"X-CSRF-Token":hdr["X-CSRF-Token"]}
    assert c.post(path,headers=no_origin,json=review).status_code==403
    assert c.post(path,headers=no_origin|{"Sec-Fetch-Site":"same-site"},json=review).status_code==403
    assert c.post(path,headers=no_origin|{"Sec-Fetch-Site":"same-origin"},json=review).status_code==201
    assert c.post(path,headers=no_origin|{"Sec-Fetch-Site":"same-origin","Origin":"null"},json=review).status_code==403
    assert c.post(path,auth=("view",PASS),headers=hdr,json=review).status_code==404
    assert c.post(path,headers=hdr,json=review).status_code==201
    assert c.post(path,auth=auth,json=review).status_code==201
    assert c.post(path,auth=auth,headers={"Origin":"https://outside.test"},json=review).status_code==403


def test_logout_expiry_and_password_rotation_via_api_and_db(setup,monkeypatch):
    config,c=setup
    with connect(config.database) as db:
        db.execute("INSERT INTO account VALUES('local-admin',?,1)",(hash_password(PASS),))
    clock=1_800_000_000
    monkeypatch.setattr(web_session,"_now",lambda:clock)
    assert login(c,form(c)).status_code==303
    sealed=c.cookies[web_session.SESSION]
    initial=csrf_header(c)
    assert c.post("/api/v1/auth/logout",json={}).status_code==403
    assert c.post("/api/v1/auth/logout",headers=initial,auth=("write",PASS),json={}).status_code==403
    out=c.post("/api/v1/auth/logout",headers=initial,json={})
    assert out.status_code==200 and c.cookies.get(web_session.SESSION) is None
    assert c.get("/api/v1/companies",headers={"Cookie":web_session.SESSION+"="+sealed}).status_code==401
    assert login(c,form(c)).status_code==303
    same=c.cookies[web_session.SESSION]
    assert sealed!=same
    clock+=web_session.AGE
    assert c.get("/api/v1/companies").status_code==401
    assert c.get("/",headers=BROWSER_HTML,follow_redirects=False).headers["location"]=="/login"
    assert login(c,form(c)).status_code==303
    newpass="teste-ficticio-rotacionado"
    rotate=c.post("/api/v1/admin/users/write/password",auth=("local-admin",PASS),json={"password":newpass})
    assert rotate.status_code==200,rotate.text
    assert c.get("/api/v1/companies").status_code==401
    assert c.get("/api/v1/companies",auth=("write",PASS)).status_code==401
    assert c.get("/api/v1/companies",auth=("write",newpass)).status_code==200
    assert login(c,form(c,password=newpass)).status_code==303
    with connect(config.database) as db:
        db.execute("UPDATE account SET password_hash=? WHERE username='write'",(hash_password(PASS),))
    assert c.get("/api/v1/companies").status_code==401


def test_rate_limit_and_remote_cleartext_fail_closed(setup,monkeypatch):
    config,c=setup
    clock=1_800_001_000
    monkeypatch.setattr(web_session,"_now",lambda:clock)
    with TestClient(create_app(config),base_url="http://testserver") as direct:
        assert direct.get("/login").status_code==403
        assert direct.post("/login",headers={"Origin":"https://testserver","X-Forwarded-Proto":"https"},data={}).status_code==403
    for _ in range(8):
        denied=login(c,form(c,password="senha-errada-sintetica"))
        assert denied.status_code==401
        assert "Usuário ou senha inválidos" in denied.text
        assert "senha-errada" not in denied.text
    limited=login(c,form(c))
    assert limited.status_code==429 and int(limited.headers["retry-after"])==web_session.WINDOW
    clock+=web_session.WINDOW+1
    assert login(c,form(c)).status_code==303
    raw=c.cookies[web_session.SESSION]
    with TestClient(create_app(config),base_url="http://testserver") as direct:
        assert direct.get("/api/v1/companies",headers={"Cookie":web_session.SESSION+"="+raw}).status_code==401


def test_cookie_account_never_inherits_company_wide_scope(setup):
    config,c=setup
    with connect(config.database) as db:
        db.execute("INSERT INTO account VALUES('filial',?,0)",(hash_password(PASS),))
        eid=db.execute("INSERT INTO establishment(company_id,name,is_headquarters) VALUES(1,'Filial-only',0)").lastrowid
        db.execute("INSERT INTO establishment_grant VALUES('filial',?,'operator')",(eid,))
        db.execute("UPDATE device SET establishment_id=? WHERE id=1",(eid,))
    assert login(c,form(c,username="filial")).status_code==303
    companies=c.get("/api/v1/companies").json()["companies"]
    assert [x["id"] for x in companies]==[1] and not companies[0]["whole_company"]
    assert c.get(f"/api/v1/companies/1/devices?establishment_id={eid}").status_code==200
    assert c.get("/api/v1/companies/1/dashboard").status_code==404
    assert c.get("/api/v1/companies/2/establishments").status_code==404
