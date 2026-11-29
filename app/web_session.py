"""Optional browser session auth; API Basic and Connector Bearer remain separate."""
import base64
import binascii
import hashlib
import hmac
import re
import secrets
import time
from html import escape
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from . import bootstrap
from .auth import DUMMY, check_password
from .db import connect

SESSION = "__Host-ponto-session"
PROOF = "__Host-ponto-login-proof"
AGE = 8 * 60 * 60
LOGIN_AGE = 15 * 60
WINDOW = 300
LIMIT = 4096
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
DIGEST = re.compile(r"[a-f0-9]{64}")
SAFE = {"GET","HEAD","OPTIONS","TRACE"}
CHALLENGE = {"WWW-Authenticate":'Basic realm="Ponto Manager Web"'}
HEADERS = {
    "Cache-Control":"no-store", "Referrer-Policy":"same-origin",
    "Content-Security-Policy":"default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS web_session (
 token_hash BLOB PRIMARY KEY NOT NULL, username TEXT NOT NULL REFERENCES account(username) ON DELETE CASCADE,
 issued_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, revoked_at INTEGER,
 CHECK(expires_at>issued_at));
CREATE INDEX IF NOT EXISTS web_session_account ON web_session(username,revoked_at);
CREATE INDEX IF NOT EXISTS web_session_expires ON web_session(expires_at);
CREATE TABLE IF NOT EXISTS web_login_rate (
 bucket BLOB PRIMARY KEY NOT NULL, expires_at INTEGER NOT NULL, attempts INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS web_login_rate_expire ON web_login_rate(expires_at);
CREATE TRIGGER IF NOT EXISTS web_session_password_revocation
 AFTER UPDATE OF password_hash ON account WHEN OLD.password_hash<>NEW.password_hash BEGIN
  UPDATE web_session SET revoked_at=CAST(strftime('%s','now') AS INTEGER)
  WHERE username=NEW.username AND revoked_at IS NULL;
END;
"""


def _now():
    return int(time.time())


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).digest()


def _csrf(token):
    return hmac.new(token.encode("ascii"),b"ponto/web-session/write/v1",hashlib.sha256).hexdigest()


def _origin(request):
    authority = request.headers.getlist("host")
    return bootstrap._origin(request.url.scheme+"://"+authority[0]) if len(authority)==1 else None


def _same_origin(request, allow_fetch_metadata=False):
    origin = _origin(request)
    supplied = request.headers.getlist("origin")
    site = request.headers.getlist("sec-fetch-site")
    if origin is None or site not in ([],["same-origin"]):
        return False
    if supplied:
        return len(supplied)==1 and bootstrap._origin(supplied[0])==origin
    # Browsers can omit Origin on same-origin fetches (binary uploads in
    # Chromium, for example). Only the browser-generated exact same-origin
    # assertion can replace it, and cookie writes still require the CSRF token.
    return allow_fetch_metadata and site==["same-origin"]


def _token(request,name=SESSION):
    value = request.cookies.get(name,"")
    return value if TOKEN.fullmatch(value) else None


def _session_account(config,request):
    token = _token(request)
    if not token or not _origin(request):
        return None
    with connect(config.database) as db:
        user = db.execute("""SELECT a.* FROM web_session s JOIN account a ON a.username=s.username
                 WHERE s.token_hash=? AND s.revoked_at IS NULL AND s.expires_at>?""",(_hash(token),_now())).fetchone()
    return (user,token) if user else None


def _ask_login(request):
    # API clients still get the Basic challenge. Don't summon the browser's
    # native credential dialog for an expired or missing web session.
    return HTTPException(401,"Autenticação necessária",
                         headers=None if request.headers.get("sec-fetch-mode") else CHALLENGE)


def _check_basic(config,headers):
    try:
        if len(headers)!=1 or len(headers[0])>1024:
            raise ValueError()
        scheme, sep, encoded = headers[0].partition(" ")
        if not sep or scheme.lower()!="basic":
            raise ValueError()
        raw = base64.b64decode(encoded,validate=True).decode("ascii")
        username, sep, password = raw.partition(":")
        if not sep:
            raise ValueError()
    except (ValueError,UnicodeError,binascii.Error):
        raise HTTPException(401,"Credencial inválida",headers=CHALLENGE) from None
    with connect(config.database) as db:
        user=db.execute("SELECT * FROM account WHERE username=?",(username,)).fetchone()
    valid=check_password(password,user["password_hash"] if user else DUMMY)
    if not (user and valid):
        raise HTTPException(401,"Credencial inválida",headers=CHALLENGE)
    return user


def _cookie_actor(config,request):
    current = _session_account(config,request)
    if not current:
        raise HTTPException(401,"Sessão ausente, expirada ou encerrada.")
    user,token = current
    csrf = _csrf(token)
    if request.method not in SAFE:
        hdr=request.headers.getlist("x-csrf-token")
        if not (_same_origin(request,allow_fetch_metadata=True) and len(hdr)==1 and DIGEST.fullmatch(hdr[0]) and hmac.compare_digest(csrf,hdr[0])):
            raise HTTPException(403,"Origem ou proteção de sessão inválida.")
    request.state.browser_csrf=csrf
    return user,token


def account_for_request(config,request):
    explicit = request.headers.getlist("authorization")
    if explicit:
        # A caller that elects explicit credentials cannot fall back to a
        # different identity in an ambient browser cookie.
        if request.method not in SAFE and request.headers.getlist("origin") and not _same_origin(request):
            raise HTTPException(403,"Origem não autorizada.")
        return _check_basic(config,explicit)
    if SESSION in request.cookies:
        return _cookie_actor(config,request)[0]
    raise _ask_login(request)


def pref_browser_login(request):
    return not request.headers.getlist("authorization") and any(
        item.partition(";")[0].strip().lower()=="text/html" for item in request.headers.get("accept","").split(",")
    )


def _page(code=200,message="",proof=None):
    alert = f'<p role="alert">{escape(message)}</p>' if message else ""
    form = f"""
<form action="/login" method="post">
<input type="hidden" name="proof" value="{escape(proof,quote=True)}">
<label>Usuário<input name="username" required maxlength="64" autocomplete="username"></label>
<label>Senha<input name="password" type="password" required maxlength="128" autocomplete="current-password"></label>
<button type="submit">Entrar</button>
</form>""" if proof else '<p><a href="/login">Voltar à página de entrada</a></p>'
    return HTMLResponse(
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Entrar | Ponto Manager</title>'
        '<link rel="stylesheet" href="/setup/style.css"></head><body><main>'
        '<small>PONTO MANAGER WEB</small><h1>Entrar</h1><p>Entre com sua conta de acesso ao Ponto Manager.</p>'
        f'{alert}{form}</main></body></html>',status_code=code,headers=HEADERS,
    )


def _cookie(response,name,token,age):
    response.set_cookie(name,token,max_age=age,path="/",httponly=True,secure=True,samesite="strict")


def _delete_cookie(response,name):
    response.delete_cookie(name,path="/",httponly=True,secure=True,samesite="strict")


def _login_page(code=200,message=""):
    proof=secrets.token_urlsafe(32)
    response=_page(code,message,proof)
    _cookie(response,PROOF,proof,LOGIN_AGE)
    return response


async def _form(request):
    lengths=request.headers.getlist("content-length")
    kinds=request.headers.getlist("content-type")
    if (len(lengths)!=1 or not re.fullmatch(r"[0-9]{1,7}",lengths[0]) or int(lengths[0])>LIMIT
            or len(kinds)!=1 or kinds[0].split(";",1)[0].lower()!="application/x-www-form-urlencoded"
            or request.headers.getlist("transfer-encoding")):
        return None
    raw=bytearray()
    try:
        async for chunk in request.stream():
            if len(raw)+len(chunk)>LIMIT:
                return None
            raw.extend(chunk)
        if len(raw)!=int(lengths[0]):
            return None
        fields=parse_qs(raw.decode("ascii"),max_num_fields=3,keep_blank_values=True,strict_parsing=True,errors="strict")
    except (ValueError,ClientDisconnect):
        return None
    if set(fields)!={"username","password","proof"} or any(len(v)!=1 for v in fields.values()):
        return None
    return {k:v[0] for k,v in fields.items()}


def _reserve(config,peer,username,now):
    ip_key = _hash(f"ip:{peer}")
    account_key = _hash(f"ip-account:{peer}:{username.casefold()}")
    with connect(config.database) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM web_login_rate WHERE expires_at<=?",(now,))
        retry=0
        for key,maximum in ((ip_key,40),(account_key,8)):
            rec=db.execute("SELECT attempts,expires_at FROM web_login_rate WHERE bucket=?",(key,)).fetchone()
            if rec and rec["attempts"]>=maximum:
                retry=max(retry,rec["expires_at"]-now)
        if retry:
            return None,account_key,retry
        for key in (ip_key,account_key):
            db.execute("""INSERT INTO web_login_rate(bucket,expires_at,attempts) VALUES(?,?,1)
                ON CONFLICT(bucket) DO UPDATE SET attempts=attempts+1""",(key,now+WINDOW))
        user=db.execute("SELECT * FROM account WHERE username=?",(username,)).fetchone()
        return user,account_key,0


def _login(config,peer,credentials,old_token):
    username,password=credentials["username"],credentials["password"]
    if not 1<=len(username)<=64 or not username.isascii() or not username.isprintable() or ":" in username \
            or not 1<=len(password)<=128 or not password.isascii() or not password.isprintable():
        return _login_page(401,"Usuário ou senha inválidos.")
    now=_now()
    user,account_key,retry=_reserve(config,peer,username,now)
    if retry:
        response=_page(429,"Muitas tentativas. Aguarde alguns minutos e volte à página de entrada.")
        response.headers["Retry-After"]=str(retry)
        return response
    valid=check_password(password,user["password_hash"] if user else DUMMY)
    if not user or not valid:
        return _login_page(401,"Usuário ou senha inválidos.")
    token=secrets.token_urlsafe(32)
    with connect(config.database) as db:
        db.execute("BEGIN IMMEDIATE")
        # If a password changed during the scrypt check, issue nothing.
        saved=db.execute("SELECT password_hash FROM account WHERE username=?",(username,)).fetchone()
        if not saved or not hmac.compare_digest(user["password_hash"],saved["password_hash"]):
            return _login_page(401,"Usuário ou senha inválidos.")
        db.execute("DELETE FROM web_login_rate WHERE bucket=?",(account_key,))
        db.execute("DELETE FROM web_session WHERE expires_at<? OR revoked_at<?",(now-86400,now-86400))
        if old_token:
            db.execute("UPDATE web_session SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
                       (now,_hash(old_token)))
        db.execute("INSERT INTO web_session(token_hash,username,issued_at,expires_at) VALUES(?,?,?,?)",
                   (_hash(token),username,now,now+AGE))
    response=RedirectResponse("/",status_code=303,headers=HEADERS)
    _cookie(response,SESSION,token,AGE)
    _delete_cookie(response,PROOF)
    return response


def router(config,actor):
    api=APIRouter()
    installed=Depends(bootstrap.before_home(config))

    @api.get("/login",dependencies=[installed],include_in_schema=False)
    def login_form(request:Request):
        if not _origin(request):
            return _page(403,"A sessão do navegador exige HTTPS. Acesso HTTP somente em localhost.")
        if _session_account(config,request):
            return RedirectResponse("/",status_code=303)
        return _login_page()

    @api.post("/login",dependencies=[installed],include_in_schema=False)
    async def login(request:Request):
        if not _same_origin(request):
            return _page(403,"Origem não autorizada. Reabra a página de entrada.")
        data=await _form(request)
        proof=_token(request,PROOF)
        if not(data and proof and TOKEN.fullmatch(data["proof"]) and hmac.compare_digest(proof,data["proof"])):
            return _page(403,"Não foi possível confirmar o formulário. Reabra a página de entrada.")
        return await run_in_threadpool(_login,config,request.client.host if request.client else "unknown",data,_token(request))

    @api.get("/api/v1/auth/session")
    def describe(request:Request,user=Depends(actor)):
        csrf=getattr(request.state,"browser_csrf",None)
        return {"kind":"session","csrf_token":csrf} if csrf else {"kind":"basic"}

    @api.post("/api/v1/auth/logout")
    def logout(request:Request):
        if request.headers.getlist("authorization"):
            raise HTTPException(403,"O encerramento é exclusivo da sessão do navegador.")
        _,token=_cookie_actor(config,request)
        with connect(config.database) as db:
            db.execute("UPDATE web_session SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",(_now(),_hash(token)))
        response=JSONResponse({"status":"signed_out"})
        _delete_cookie(response,SESSION)
        _delete_cookie(response,PROOF)
        return response

    return api
