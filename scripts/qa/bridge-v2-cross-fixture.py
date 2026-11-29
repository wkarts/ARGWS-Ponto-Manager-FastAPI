"""Start an isolated FastAPI TLS fixture for the companion Rust Bridge tests."""
import json,os,secrets,shlex,socket,ssl,subprocess,sys,tempfile,time
from pathlib import Path
from uuid import uuid4

import httpx
from app.auth import hash_password
from app.db import connect,initialize
from app.establishments import issue_receiver_token,headquarters_id

root=Path(__file__).resolve().parents[2]

def initial():
    with tempfile.TemporaryDirectory(prefix="pm-fastapi-v2-cross-") as temp:
        serve(Path(temp))

def serve(folder):
    cert,key=folder/"leaf.pem",folder/"leaf.key"
    anchor,authority=folder/"ca.pem",folder/"ca.key"
    csr=folder/"leaf.csr"
    options=folder/"leaf.ext"
    options.write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1\n")
    def openssl(*options):
        subprocess.run(["openssl",*map(str,options)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
    openssl("req","-x509","-newkey","rsa:2048","-nodes","-days","1","-keyout",authority,"-out",anchor,
            "-subj","/CN=FastAPI Test CA","-addext","basicConstraints=critical,CA:TRUE","-addext","keyUsage=critical,keyCertSign,cRLSign")
    openssl("req","-new","-newkey","rsa:2048","-nodes","-keyout",key,"-out",csr,"-subj","/CN=localhost")
    openssl("x509","-req","-in",csr,"-CA",anchor,"-CAkey",authority,"-CAcreateserial","-out",cert,"-days","1","-extfile",options)
    dbfile=folder/"synthetic.sqlite"; initialize(dbfile)
    p=secrets.token_urlsafe(32); rep=str(uuid4())
    with connect(dbfile) as db:
        db.execute("INSERT INTO account VALUES(?,?,1)",("local-fixture",hash_password(p)))
        db.execute("INSERT INTO company VALUES (1,'Empresa sintética FastAPI')")
        db.execute("INSERT INTO device(id,company_id,name,connector_uuid,timezone) VALUES(1,1,'REP fake Rust',?,'America/Bahia')",(rep,))
        token=issue_receiver_token(db,headquarters_id(db,1))[0]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0)); port=sock.getsockname()[1]
    state={"base_url":f"https://127.0.0.1:{port}","pem":str(anchor),"rep_id":rep,"token":token,"db":str(dbfile),"password":p}
    conf=folder/"config.json"; conf.write_text(json.dumps(state));conf.chmod(0o600)
    for name in ("queue","inspect"):
        target=folder/name
        command=shlex.join([sys.executable,str(Path(__file__).resolve()),name,str(conf)])
        target.write_text(f'#!/bin/sh\ncd {shlex.quote(str(root))}\nPYTHONPATH=. exec {command} "$@"\n');target.chmod(0o700)
    pub={k:v for k,v in state.items() if k not in {"db","password"}}
    pub.update({"queue_helper":str(folder/"queue"),"inspect_helper":str(folder/"inspect")})
    env=dict(os.environ,PONTO_WEB_DATABASE=str(dbfile))
    serverlog=(folder/"server.log").open("w")
    server=subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app","--host","127.0.0.1","--port",str(port),
          "--ssl-keyfile",str(key),"--ssl-certfile",str(cert),"--no-proxy-headers","--no-access-log"],env=env,cwd=root,stdout=serverlog,stderr=serverlog)
    try:
        with httpx.Client(verify=ssl.create_default_context(cafile=str(anchor)),trust_env=False) as c:
            for _ in range(100):
                if server.poll() is not None: raise RuntimeError("start failed")
                try:
                    if c.get(pub["base_url"]+"/health/live").status_code==200:break
                except httpx.TransportError:pass
                time.sleep(.05)
            else:raise RuntimeError("fixture unavailable")
        target=folder/"params.json"
        target.write_text(json.dumps(pub));target.chmod(0o600)
        print(target,flush=True)
        for _ in range(600):
            if (folder/"DONE").exists():break
            time.sleep(1)
    finally:
        server.terminate()
        server.wait(timeout=10)
        serverlog.close()

def helper(mode,config,*args):
    cfg=json.loads(Path(config).read_text()); base=cfg["base_url"]+"/api/v1/devices/1/rep-bridge"
    with httpx.Client(verify=ssl.create_default_context(cafile=cfg["pem"]),trust_env=False,
                      auth=("local-fixture",cfg["password"]),timeout=10) as c:
        if mode=="inspect":
            r=c.get(base+"/commands/"+args[0]);r.raise_for_status()
            data=r.json();data["status"]=data["state"];print(json.dumps(data));return
        op=args[0]; dto=json.loads(args[1]); intent={"operation":op,"request_id":str(uuid4())}
        if op in {"get_employee","upsert_employee","remove_employee"}:
            remote=dto.get("id") or dto["employee_id"]
            id_key=remote.lstrip("0") or "0"
            identifier=id_key.zfill(12)
            with connect(Path(cfg["db"])) as db:
                db.execute("BEGIN IMMEDIATE")
                existing=db.execute("SELECT id FROM employee WHERE company_id=1 AND identifier=?",(identifier,)).fetchone()
                name=dto.get("name") or dto.get("expected_name") or "Pessoa Bridge"
                reg=dto.get("registration") or dto.get("expected_registration") or id_key
                if not existing:
                    eid=db.execute("INSERT INTO employee(company_id,identifier,name,admitted) VALUES(1,?,?,'2020-01-01')",(identifier,name)).lastrowid
                else:
                    eid=existing[0]
                if op in {"upsert_employee","remove_employee"} or not existing:
                    db.execute("UPDATE employee SET name=? WHERE id=?",(name,eid))
                    db.execute("""INSERT INTO rep_employee(employee_id,cpf,pis,registration,included,actor) VALUES(?, '12345678901',?,?,1,'local-fixture')
                           ON CONFLICT(employee_id) DO UPDATE SET pis=excluded.pis,registration=excluded.registration""",(eid,dto.get("pis") or "",reg))
            intent.update(employee_id=eid,rep_employee_id=remote)
        elif op=="upsert_employer":
            with connect(Path(cfg["db"])) as db:
                db.execute("UPDATE company SET name=? WHERE id=1",(dto["legal_name"],))
                db.execute("""INSERT INTO rep_company(company_id,document,city,state,actor) VALUES(1,?,'Cidade Sintética','SP','local-fixture')
                           ON CONFLICT(company_id) DO UPDATE SET document=excluded.document""",(dto["tax_id"],))
            intent["rep_employer_id"]=dto["id"]
        if op.startswith("upsert_") or op in {"remove_employee","synchronize_clock"}:
            intent["confirmation"]=f"CONFIRMAR 1 {op} "+(intent.get("rep_employee_id") or intent.get("rep_employer_id") or "-")
        r=c.post(base+"/commands",json=intent)
        if not r.is_success:raise RuntimeError(f"queue {op}: {r.status_code} {r.text}")
        print(r.json()["id"])

if __name__=="__main__":
    if len(sys.argv)==1: initial()
    else: helper(*sys.argv[1:])
