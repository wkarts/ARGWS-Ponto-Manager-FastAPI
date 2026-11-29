"""Probe de integração apenas para uma instalação descartável em loopback."""
import base64
from http.cookiejar import CookieJar
import json
from pathlib import Path
import re
import secrets
import sys
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, HTTPRedirectHandler, ProxyHandler, Request


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def main(command, origin, token_file, credentials):
    url = urlsplit(origin)
    if url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port or url.path:
        raise ValueError("Somente http://127.0.0.1:porta em fixture descartável")
    client = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()), NoRedirect())

    def request(path, status, headers=None, body=None):
        req = Request(origin + path, data=body, headers=headers or {})
        try:
            answer = client.open(req, timeout=8)
        except HTTPError as error:
            answer = error
        with answer as res:
            if res.status != status:
                raise RuntimeError(f"{path}: HTTP {res.status}, esperado {status}")
            return res.read(), res.headers

    cred_path = Path(credentials)
    if command == "bootstrap":
        if request("/", 303)[1].get("Location") != "/setup":
            raise RuntimeError("raiz não aponta ao primeiro acesso")
        html = request("/setup", 200)[0].decode()
        csrf = re.search(r'name="csrf" value="([a-f0-9]{64})"', html).group(1)
        password = secrets.token_urlsafe(32)
        with cred_path.open("x") as target:
            cred_path.chmod(0o600)
            target.write(password)
        fields = {"csrf": csrf, "token": Path(token_file).read_text().strip(),
                  "username": "gestor.sintetico", "password": password, "confirmation": password}
        request("/setup", 303, {"Origin": origin}, urlencode(fields).encode())
    elif command != "verify":
        raise ValueError(command)
    request("/setup", 404)
    request("/api/v1/companies", 401)
    basic = base64.b64encode(("gestor.sintetico:" + cred_path.read_text()).encode()).decode()
    headers = {"Authorization": "Basic " + basic}
    account = json.loads(request("/api/v1/companies", 200, headers)[0])
    if account["administrator"] is not True:
        raise RuntimeError("instalação não reteve a conta administradora")
    html = request("/", 200, headers)[0].decode()
    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', html)
    if not any(".js" in asset for asset in assets):
        raise RuntimeError("JS de produção ausente")
    for asset in assets:
        if not request(asset, 200)[0]:
            raise RuntimeError("Asset vazio")


if __name__ == "__main__":
    main(*sys.argv[1:])
