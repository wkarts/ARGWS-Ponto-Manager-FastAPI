"""Instalação inicial no navegador. Depois da primeira conta, não existe reset."""
import hashlib
import hmac
import os
import re
import secrets
import time
from html import escape
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from .auth import hash_password
from .db import connect

COOKIE = "ponto_setup_challenge"
CSRF_TTL = 900
ATTEMPTS = 8
WINDOW = 300
LIMIT = 4096
TOKEN = re.compile(r"[A-Za-z0-9_-]{43,128}")
USER = re.compile(r"[A-Za-z0-9_.-]{1,64}")
FIELDS = {"csrf", "token", "username", "password", "confirmation"}
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
}
STYLE = """
:root{color-scheme:light;font:16px system-ui,sans-serif;color:#21334e;background:#eff4fc}
body{margin:0;padding:1.2rem;display:grid;place-items:center;min-height:92vh;box-sizing:border-box}
main{width:min(100%,35rem);box-sizing:border-box;background:white;padding:clamp(1.2rem,4vw,2.4rem);border:1px solid #dbe5f4;border-radius:1rem}
p{line-height:1.55} small{font-weight:700;color:#174e98;letter-spacing:.12em} h1{font-size:clamp(1.6rem,6vw,2.2rem)}
form{display:grid;gap:1rem} label{display:grid;gap:.3rem;font-weight:600}
input,button{box-sizing:border-box;padding:.65rem;border-radius:.45rem;font:inherit;width:100%}
input{border:1px solid #8b9cba} button{background:#154f9f;color:white;border:0;font-weight:700;cursor:pointer}
[role=alert]{background:#fff0ec;color:#7d2a16;border-radius:.4rem;padding:.65rem}
"""


def _secret():
    filename = os.getenv("PONTO_WEB_BOOTSTRAP_TOKEN_FILE")
    try:
        if filename:
            with Path(filename).open("rb") as file:
                data = file.read(256)
            value = data.decode("ascii").strip("\r\n")
        else:
            value = os.getenv("PONTO_WEB_BOOTSTRAP_TOKEN", "")
    except (OSError, ValueError):
        return None
    return value if TOKEN.fullmatch(value) else None


def _origin(value):
    try:
        url = urlsplit(value)
        hostname, port = url.hostname, url.port
        if (not hostname or url.path or url.query or url.fragment or url.username is not None
                or not re.fullmatch(r"[A-Za-z0-9.:-]+", hostname)):
            return None
        if url.scheme != "https" and (url.scheme != "http" or hostname not in {"localhost", "127.0.0.1", "::1"}):
            return None
        port = None if port == {"http": 80, "https": 443}[url.scheme] else port
        host = f"[{hostname}]" if ":" in hostname else hostname
        wanted = f"{url.scheme}://{host}" + (f":{port}" if port is not None else "")
        return wanted if _matching(value, wanted) else None
    except ValueError:
        return None


def _matching(given, canonical):
    # Aceita porta padrão explícita de proxy/origem e variação de caixa no host.
    if given.lower() == canonical:
        return True
    return given.lower() == canonical + (":443" if canonical.startswith("https://") else ":80")


def _request_origin(request):
    hosts = request.headers.getlist("host")
    if len(hosts) != 1:
        return None
    observed = _origin(f"{request.url.scheme}://{hosts[0]}")
    configured = os.getenv("PONTO_WEB_BOOTSTRAP_ORIGIN")
    if configured:
        expected = _origin(configured)
        if not expected or observed != expected:
            return None
    return observed


def _installed(db):
    if db.execute("SELECT 1 FROM account LIMIT 1").fetchone():
        return True
    # A criação da primeira conta sela esta instalação na mesma transação.
    # Mesmo a remoção externa de toda a tabela de contas não reabre o setup.
    from .postgres import DB
    if isinstance(db, DB):
        return bool(db.execute("SELECT 1 FROM bootstrap_completed WHERE id=1").fetchone())
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bootstrap_completed'").fetchone()
                and db.execute("SELECT 1 FROM bootstrap_completed WHERE id=1").fetchone())


def before_home(config):
    def require_installed():
        with connect(config.database) as db:
            if not _installed(db):
                raise HTTPException(303, headers={"Location": "/setup"})
    return require_installed


def _page(code=200, message="", challenge=None):
    form = ""
    if challenge:
        form = f"""
<form action="/setup" method="post">
<input type="hidden" name="csrf" value="{escape(challenge, quote=True)}">
<label>Token de instalação<input type="password" name="token" required maxlength="128" autocomplete="off"></label>
<label>Usuário administrador<input name="username" required minlength="1" maxlength="64" pattern="[A-Za-z0-9_.\\-]+" autocomplete="username"></label>
<label>Nova senha<input type="password" name="password" required minlength="14" maxlength="128" autocomplete="new-password"></label>
<label>Confirme a senha<input type="password" name="confirmation" required minlength="14" maxlength="128" autocomplete="new-password"></label>
<button type="submit">Criar administrador</button>
</form>"""
    alert = f'<p role="alert">{escape(message)}</p>' if message else ""
    return HTMLResponse(
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Instalação | Ponto Manager</title>'
        '<link rel="stylesheet" href="/setup/style.css"></head><body>'
        '<main><small>PONTO MANAGER WEB</small><h1>Primeiro acesso</h1>'
        '<p>Crie a primeira conta de administrador. Use o token configurado na implantação e escolha uma senha com pelo menos 14 caracteres.</p>'
        f'{alert}{form}<p><a href="/setup">Reabrir instalação</a></p></main></body></html>',
        status_code=code, headers=HEADERS,
    )


def _sign(token, origin, timestamp, nonce):
    payload = f"ponto/setup/v1\0{origin}\0{timestamp}\0{nonce}"
    return hmac.new(token.encode("ascii"), payload.encode("ascii"), hashlib.sha256).hexdigest()


def _challenge(request, origin, token, form):
    values = request.headers.getlist("origin")
    browser_origin = _origin(values[0]) if len(values) == 1 else None
    if browser_origin != origin:
        return False
    cookie = request.cookies.get(COOKIE, "")
    match = re.fullmatch(r"([0-9]{1,12})\.([a-f0-9]{48})", cookie)
    if not match:
        return False
    timestamp, nonce = match.groups()
    age = int(time.time()) - int(timestamp)
    csrf = form["csrf"]
    return (0 <= age <= CSRF_TTL and bool(re.fullmatch(r"[a-f0-9]{64}", csrf))
            and hmac.compare_digest(csrf, _sign(token, origin, timestamp, nonce)))


async def _form(request):
    lengths = request.headers.getlist("content-length")
    types = request.headers.getlist("content-type")
    if (len(types) != 1 or types[0].split(";", 1)[0].lower() != "application/x-www-form-urlencoded"
            or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,8}", lengths[0]) or int(lengths[0]) > LIMIT):
        return None
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > LIMIT:
            return None
        raw.extend(chunk)
    if len(raw) != int(lengths[0]):
        return None
    try:
        fields = parse_qs(raw.decode("ascii"), keep_blank_values=True, strict_parsing=True,
                          max_num_fields=len(FIELDS), encoding="utf-8", errors="strict")
    except ValueError:
        return None
    if set(fields) != FIELDS or any(len(v) != 1 for v in fields.values()):
        return None
    return {k: v[0] for k,v in fields.items()}


def _install(config, form, token):
    with connect(config.database) as db:
        db.execute("BEGIN IMMEDIATE")
        if _installed(db):
            return _page(404, "Instalação inicial não está mais disponível.")
        now = int(time.time())
        db.execute("""CREATE TABLE IF NOT EXISTS bootstrap_attempts(
            id INTEGER PRIMARY KEY CHECK(id=1), started_at INTEGER NOT NULL, attempts INTEGER NOT NULL)""")
        db.execute("""INSERT INTO bootstrap_attempts(id,started_at,attempts) VALUES(1,?,0)
            ON CONFLICT(id) DO UPDATE SET started_at=excluded.started_at, attempts=0
            WHERE bootstrap_attempts.started_at <= excluded.started_at - ?""", (now,WINDOW))
        attempt = db.execute("SELECT started_at,attempts FROM bootstrap_attempts WHERE id=1").fetchone()
        if attempt["attempts"] >= ATTEMPTS:
            answer = _page(429, "Muitas tentativas. Aguarde alguns minutos e reabra a instalação.")
            answer.headers["Retry-After"] = str(max(1, attempt["started_at"] + WINDOW - now))
            return answer
        candidate = form["token"]
        if not TOKEN.fullmatch(candidate) or not hmac.compare_digest(candidate, token):
            db.execute("UPDATE bootstrap_attempts SET attempts=attempts+1 WHERE id=1")
            return _page(403, "Instalação não autorizada. Reabra e confira o token.")
        username, password = form["username"], form["password"]
        if (not USER.fullmatch(username) or not 14 <= len(password) <= 128 or not password.isascii()
                or not password.isprintable() or password == token or password != form["confirmation"]):
            return _page(422, "Confira o nome de usuário e a confirmação da senha (ASCII, 14 a 128 caracteres).")
        db.execute("INSERT INTO account(username,password_hash,administrator) VALUES (?,?,1)",
                   (username, hash_password(password)))
        db.execute("CREATE TABLE IF NOT EXISTS bootstrap_completed(id INTEGER PRIMARY KEY CHECK(id=1))")
        db.execute("INSERT INTO bootstrap_completed(id) VALUES(1)")
        db.execute("DELETE FROM bootstrap_attempts")
    answer = RedirectResponse("/", status_code=303, headers=HEADERS)
    answer.delete_cookie(COOKIE, path="/setup")
    return answer


def router(config):
    api = APIRouter()

    @api.get("/setup/style.css", include_in_schema=False)
    def style():
        return Response(STYLE, media_type="text/css", headers=HEADERS)

    @api.get("/setup", include_in_schema=False)
    def get_setup(request: Request):
        with connect(config.database) as db:
            if _installed(db):
                return _page(404, "Instalação inicial não está mais disponível.")
        token, origin = _secret(), _request_origin(request)
        if not token or not origin:
            return _page(503, "Instalação não habilitada. Confira o segredo da implantação e acesse por HTTPS ou localhost.")
        timestamp, nonce = str(int(time.time())), secrets.token_hex(24)
        answer = _page(challenge=_sign(token, origin, timestamp, nonce))
        answer.set_cookie(COOKIE, f"{timestamp}.{nonce}", max_age=CSRF_TTL, path="/setup",
                          httponly=True, secure=origin.startswith("https://"), samesite="strict")
        return answer

    @api.post("/setup", include_in_schema=False)
    async def post_setup(request: Request):
        def installed():
            with connect(config.database) as db:
                return _installed(db)
        if await run_in_threadpool(installed):
            return _page(404, "Instalação inicial não está mais disponível.")
        token, origin = _secret(), _request_origin(request)
        if not token or not origin:
            return _page(503, "Instalação não habilitada.")
        form = await _form(request)
        if form is None:
            return _page(400, "Formulário inválido. Reabra a instalação.")
        if not _challenge(request, origin, token, form):
            return _page(403, "Formulário não autorizado ou expirado. Reabra a instalação.")
        return await run_in_threadpool(_install, config, form, token)

    return api
