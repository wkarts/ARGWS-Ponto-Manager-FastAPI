"""Socket TLS integration with only a generated loopback certificate and a synthetic lab DB."""
import base64
from hashlib import sha256
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
import httpx

from app.auth import hash_password
from app.db import connect,initialize


def main():
    with tempfile.TemporaryDirectory() as temp:
        home=Path(temp)
        crt,key=home/"cert.pem",home/"key.pem"
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1","-keyout",str(key),"-out",str(crt),
                   "-subj","/CN=localhost","-addext","subjectAltName=IP:127.0.0.1"],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        store=home/"synthetic.sqlite";initialize(store)
        password=secrets.token_hex(25);rid=str(uuid4()); source=b"0000000013291120260815012345678901\r\n"
        with connect(store) as db:
            db.execute("INSERT INTO account VALUES(?,?,1)",("lab",hash_password(password)))
            db.execute("INSERT INTO company VALUES(1,'Empresa sintética')")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
        env=dict(os.environ,PONTO_WEB_DATABASE=str(store))
        server=subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app","--no-proxy-headers","--host","127.0.0.1","--port",str(port),
            "--ssl-keyfile",str(key),"--ssl-certfile",str(crt),"--no-access-log"],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            with httpx.Client(base_url=f"https://127.0.0.1:{port}",verify=ssl.create_default_context(cafile=str(crt)),trust_env=False,timeout=5) as c:
                for _ in range(100):
                    if server.poll() is not None:raise RuntimeError("servidor de teste terminou")
                    try:
                        if c.get("/health/live").status_code==200:break
                    except httpx.TransportError:pass
                    time.sleep(.05)
                def req(method,route,code,**kw):
                    result=c.request(method,route,**kw)
                    if result.status_code!=code:raise AssertionError(f"{method} {route}: {result.status_code}, esperado {code}")
                    return result.json() if result.content else None
                admin={"auth":("lab",password)}
                eid=req("GET","/api/v1/admin/establishments",200,**admin)["establishments"][0]["id"]
                did=req("POST","/api/v1/admin/devices",201,json={"company_id":1,"establishment_id":eid,"name":"REP sintético","connector_uuid":rid},**admin)["id"]
                token=req("POST",f"/api/v1/admin/establishments/{eid}/receiver/token",200,json={},**admin)["token"]
                bearer={"headers":{"Authorization":"Bearer "+token}}
                base="/api/v1/ponto-manager/conector"
                req("POST",base+"/commands/claim",204,json={"rep_id":rid},**bearer)
                cid=req("POST",f"/api/v1/devices/{did}/collect",202,json={},**admin)["id"]
                claim=req("POST",base+"/commands/claim",200,json={"rep_id":rid},**bearer)
                assert claim["lease_expires_at"].endswith("Z")
                assert claim["command_id"]==cid and claim["operation"]=="collect_afd" and claim["rep_id"]==rid
                packet={"rep_id":rid,"delivery_id":str(uuid4()),"filename":"fixture.txt",
                        "content_b64":base64.b64encode(source).decode(),"sha256":sha256(source).hexdigest()}
                for code,state in ((201,"accepted"),(200,"duplicate")):
                    assert req("POST",base+"/afd",code,json=packet,**bearer)=={"delivery_id":packet["delivery_id"],"sha256":packet["sha256"],"status":state}
                done={"rep_id":rid,"lease_token":claim["lease_token"],"delivery_id":packet["delivery_id"],"status":"delivered"}
                for _ in range(2):req("POST",base+"/commands/"+cid+"/complete",200,json=done,**bearer)
                req("POST",base+"/commands/claim",204,json={"rep_id":rid},**bearer)
                req("POST",base+"/status",200,json={"rep_id":rid,"state":"online"},**bearer)
                inbox=req("GET",f"/api/v1/devices/{did}/inbox",200,**admin)
                assert len(inbox["deliveries"])==1 and inbox["last_status"]["state"]=="online"
                v2="/api/v2/ponto-manager/conector"
                panel=f"/api/v1/devices/{did}/rep-bridge"
                req("POST",v2+"/capabilities",200,json={"rep_id":rid,"operations":["get_status","synchronize_clock"]},**bearer)
                assert req("GET",panel,200,**admin)["reported"]==["get_status","synchronize_clock"]
                ref=req("POST",panel+"/commands",202,json={"operation":"get_status","request_id":str(uuid4())},**admin)
                chosen=req("POST",v2+"/commands/claim",200,json={"rep_id":rid},**bearer)
                assert chosen["command_id"]==ref["id"] and chosen["operation"]=="get_status" and chosen["payload"]=={}
                req("POST",v2+"/commands/claim",204,json={"rep_id":rid},**bearer)
                ack={"rep_id":rid,"lease_token":chosen["lease_token"],"status":"ok","result":{"online":True}}
                for _ in range(2):
                    assert req("POST",v2+"/commands/"+ref["id"]+"/complete",200,json=ack,**bearer)["status"]=="accepted"
                assert req("GET",panel+"/commands/"+ref["id"],200,**admin)["result"]=={"online":True}
                ref=req("POST",panel+"/commands",202,json={"operation":"synchronize_clock","request_id":str(uuid4()),
                    "confirmation":f"CONFIRMAR {did} synchronize_clock -"},**admin)
                chosen=req("POST",v2+"/commands/claim",200,json={"rep_id":rid},**bearer)
                assert chosen["command_id"]==ref["id"] and chosen["operation"]=="synchronize_clock"
                req("POST",v2+"/commands/"+ref["id"]+"/complete",200,json={"rep_id":rid,"lease_token":chosen["lease_token"],
                    "status":"denied","result":{}},**bearer)
                assert req("GET",panel+"/commands/"+ref["id"],200,**admin)["state"]=="denied"
                req("POST",f"/api/v1/admin/establishments/{eid}/receiver/revoke",200,json={},**admin)
                req("POST",base+"/afd",401,json=packet,**bearer)
                print("TLS verificado: fila, entrega, replay, conclusão, status, operações v2 e revogação; zero equipamento externo.")
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__=="__main__":main()
