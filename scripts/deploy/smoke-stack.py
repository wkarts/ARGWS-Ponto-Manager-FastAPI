"""Black-box HTTPS check of the installed image; uses localhost and synthetic data only."""
from base64 import b64encode
from hashlib import sha256
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import re
import ssl
import sys
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request
from uuid import uuid4


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*_):
        return None


def run(mode,origin,cert,password,output):
    url=urlsplit(origin)
    if url.scheme!="https" or url.hostname!="127.0.0.1" or not url.port or url.path:
        raise ValueError("Use o endereço HTTPS da bancada Docker em loopback.")
    p=Path(output)
    jar=CookieJar()
    client=build_opener(ProxyHandler({}),HTTPCookieProcessor(jar),NoRedirect(),
                        HTTPSHandler(context=ssl.create_default_context(cafile=cert)))

    def req(path,status,body=None, *, form=False, token=None, csrf=None, html=False):
        heads={}
        if token:
            heads["Authorization"]="Bearer "+token
        if csrf:
            heads["X-CSRF-Token"]=csrf
        if html:
            heads["Accept"]="text/html"
        data=None
        if body is not None:
            heads.update({"Content-Type":"application/x-www-form-urlencoded" if form else "application/json","Origin":origin})
            data=(urlencode(body) if form else json.dumps(body)).encode()
        request=Request(origin+path,headers=heads,data=data)
        try:
            answer=client.open(request,timeout=8)
        except HTTPError as error:
            answer=error
        with answer as response:
            if response.status!=status:
                raise RuntimeError(f"{path}: HTTP {response.status}, esperado {status}")
            raw=response.read()
            is_json=response.headers.get("Content-Type","").startswith("application/json")
            return (json.loads(raw) if raw and is_json else raw),response.headers

    for _ in range(40):
        try:
            req("/health/live",200)
            break
        except URLError as exc:
            if isinstance(exc.reason,ssl.SSLError):
                raise
            sleep(.25)
    else:
        raise RuntimeError("Proxy TLS descartável não iniciou.")
    assert req("/",303,html=True)[1]["Location"]=="/login"
    login=req("/login",200,html=True)[0].decode()
    proof=re.search(r'name="proof" value="([A-Za-z0-9_-]{43})"',login).group(1)
    _,headers=req("/login",303,{"proof":proof,"username":"gestor.sintetico","password":Path(password).read_text()},form=True)
    assert headers["Location"]=="/"
    cookie=next(c for c in headers.get_all("Set-Cookie") if c.startswith("__Host-ponto-session="))
    assert all(v in cookie for v in ("HttpOnly","Secure","SameSite=strict"))
    assert req("/",200,html=True)[0]
    session=req("/api/v1/auth/session",200)[0]
    assert session["kind"]=="session"
    csrf=session["csrf_token"]
    prefix="/api/v1/ponto-manager/conector"
    if mode=="exercise":
        cid=req("/api/v1/admin/companies",201,{"name":"Empresa efêmera"},csrf=csrf)[0]["id"]
        units=req("/api/v1/admin/establishments",200)[0]["establishments"]
        unit=next(x for x in units if x["company_id"]==cid and x["is_headquarters"])
        rid=str(uuid4())
        dev=req("/api/v1/admin/devices",201,{"establishment_id":unit["id"],"company_id":cid,
                "name":"Relógio sintético","timezone":"America/Bahia","connector_uuid":rid},csrf=csrf)[0]["id"]
        token=req(f"/api/v1/admin/establishments/{unit['id']}/receiver/token",200,{},csrf=csrf)[0]["token"]
        device=f"/api/v1/devices/{dev}"
        cmd=req(device+"/collect",202,{},csrf=csrf)[0]["id"]
        claim=req(prefix+"/commands/claim",200,{"rep_id":rid},token=token)[0]
        assert claim["command_id"]==cmd and claim["operation"]=="collect_afd"
        bits=b"0000000013311020261900012345678901\r\n0000000023011120260700012345678901\r\n"
        pkt={"rep_id":rid,"delivery_id":str(uuid4()),"filename":"synthetic.txt",
             "content_b64":b64encode(bits).decode(),"sha256":sha256(bits).hexdigest()}
        assert req(prefix+"/afd",201,pkt,token=token)[0]["status"]=="accepted"
        complete={"rep_id":rid,"lease_token":claim["lease_token"],"delivery_id":pkt["delivery_id"],"status":"delivered"}
        req(prefix+"/commands/"+cmd+"/complete",200,complete,token=token)
        cmd=req(device+"/collect",202,{},csrf=csrf)[0]["id"]
        claim=req(prefix+"/commands/claim",200,{"rep_id":rid},token=token)[0]
        empty={"rep_id":rid,"lease_token":claim["lease_token"],"delivery_id":None,"status":"empty"}
        req(prefix+"/commands/"+cmd+"/complete",200,empty,token=token)
        assert any("Nenhuma marcação encontrada" in str(row) for row in req(device+"/jobs",200)[0])
        people=f"/api/v1/companies/{cid}/people"
        eid=req(people,201,{"name":"Plantão de bancada","identifier":"012345678901","admitted":"2026-10-31"},csrf=csrf)[0]["id"]
        req(people+f"/{eid}/schedule-rules",201,{"name":"12×36 efêmera","effective":"2026-10-31",
             "mode":"rotation_12x36","anchor":"2026-10-31","timezone":"America/Bahia","margin":30,
             "rotation":{"times":["19:00","07:00"],"offsets":[0,1]}},csrf=csrf)
        batches=f"/api/v1/companies/{cid}/closing-batches"
        select={"month":"2026-10","employees":[eid]}
        plan=req(batches+"/preview",200,select,csrf=csrf)[0]
        assert plan["can_close"] and plan["rows"][0]["totals"]["worked"]==720
        closed=req(batches,200,dict(select,expected_hash=plan["expected_hash"]),csrf=csrf)[0]
        assert closed["created"]==1
        fid=closed["rows"][0]["closing_id"]
        with os.fdopen(os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w") as f:
            json.dump({"company":cid,"employee":eid,"closing":fid,"device":device,"packet":pkt,"token":token},f)
    elif mode=="persist":
        saved=json.loads(p.read_text())
        assert len(req(saved["device"]+"/inbox",200)[0]["deliveries"])==1
        pkt=saved["packet"]
        assert req(prefix+"/afd",200,pkt,token=saved["token"])[0]["status"]=="duplicate"
        state=req(prefix+"/state?rep_id="+pkt["rep_id"],200,token=saved["token"])[0]["state"]
        assert state=={"last_nsr":2,"next_nsr":3}
        path=f"/api/v1/companies/{saved['company']}/people/{saved['employee']}/closings/{saved['closing']}"
        final=req(path,200)[0]
        assert final["card"]["totals"]["worked"]==720 and not final["card"]["issues"]
    else:
        raise ValueError(mode)
    req("/api/v1/auth/logout",200,{},csrf=csrf)
    assert not any(c.name=="__Host-ponto-session" for c in jar)
    req("/api/v1/companies",401)
    print(f"Stack efêmera HTTPS: {mode} aprovado; sem REP, emissão pública ou destino externo.")


if __name__=="__main__":
    run(*sys.argv[1:])
