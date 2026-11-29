"""A central Company Connector never takes tenant information from a caller."""
import re
import secrets
from hashlib import sha256
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from .db import connect
from .establishments import _audit, receiver_enabled

PREFIX="/api/v3/ponto-manager/conector"
TOKEN=re.compile(r"pmc_[A-Za-z0-9_-]{43}")
PAGE_SIZE=100
SCHEMA="""
CREATE TABLE IF NOT EXISTS company_bridge_identity (
 company_id INTEGER PRIMARY KEY REFERENCES company(id), uid TEXT NOT NULL UNIQUE CHECK(length(uid)=36));
CREATE TABLE IF NOT EXISTS company_bridge_receiver (
 company_id INTEGER PRIMARY KEY REFERENCES company_bridge_identity(company_id),
 token_hash BLOB NOT NULL UNIQUE CHECK(typeof(token_hash)='blob' AND length(token_hash)=32),
 issued_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
-- Only an authoritative device inventory registration writes this row. Old
-- connector_uuid values can be receiver-side IDs; never backfill by equality.
CREATE TABLE IF NOT EXISTS connector_device_identity (
 device_id INTEGER PRIMARY KEY REFERENCES device(id) ON DELETE CASCADE,
 local_uuid TEXT NOT NULL UNIQUE CHECK(length(local_uuid)=36));
CREATE TABLE IF NOT EXISTS company_bridge_delivery (
 company_id INTEGER NOT NULL REFERENCES company(id), delivery_id TEXT NOT NULL, establishment_id INTEGER NOT NULL,
 PRIMARY KEY(company_id,delivery_id),
 FOREIGN KEY(establishment_id,delivery_id) REFERENCES connector_push_delivery(establishment_id,delivery_id));
CREATE TRIGGER IF NOT EXISTS company_bridge_delivery_exact_company BEFORE INSERT ON company_bridge_delivery
 WHEN NOT EXISTS(SELECT 1 FROM connector_push_delivery p WHERE p.establishment_id=NEW.establishment_id
   AND p.delivery_id=NEW.delivery_id AND p.company_id=NEW.company_id)
 BEGIN SELECT RAISE(ABORT,'Recibo de outra empresa'); END;
"""


def enabled(db,cid):
    return bool(db.execute("SELECT 1 FROM company_bridge_receiver WHERE company_id=?",(cid,)).fetchone())


def eligible(db,device):
    return bool(device["connector_uuid"] and
                (receiver_enabled(db,device["establishment_id"]) or enabled(db,device["company_id"])))


def tenant(db,token):
    row=db.execute("SELECT company_id FROM company_bridge_receiver WHERE token_hash=?",
                   (sha256(token.encode("ascii")).digest(),)).fetchone() if TOKEN.fullmatch(token) else None
    if row is None:
        raise HTTPException(401,"Credencial Bridge da empresa inválida.",headers={"WWW-Authenticate":"Bearer"})
    return row["company_id"]


def known(config,token):
    with connect(config.database) as db:
        tenant(db,token)


def resolve(db,token,uid):
    row=db.execute("""SELECT e.id FROM device d JOIN establishment e ON e.id=d.establishment_id
        AND e.company_id=d.company_id WHERE d.company_id=? AND d.connector_uuid=?""",(tenant(db,token),uid)).fetchone()
    if row is None:
        raise HTTPException(403,"REP indisponível para esta empresa.")
    return row["id"]


def v3_post(request):
    if request.url.query:
        raise HTTPException(422,"Informe o REP somente no JSON.")


def _snapshot(db,cid):
    company=db.execute("SELECT name FROM company WHERE id=?",(cid,)).fetchone() if 0<cid<=2**63-1 else None
    if not company:
        raise HTTPException(404,"Empresa indisponível.")
    issued=db.execute("SELECT issued_at FROM company_bridge_receiver WHERE company_id=?",(cid,)).fetchone()
    count=db.execute("""SELECT COUNT(*) FROM device d JOIN establishment e ON e.company_id=d.company_id
      AND e.id=d.establishment_id WHERE d.company_id=? AND d.connector_uuid IS NOT NULL""",(cid,)).fetchone()[0]
    return {"company_id":cid,"company_name":company["name"],"enabled":issued is not None,
            "issued_at":issued["issued_at"] if issued else None,"linked_reps":count}


def routers(config,actor):
    from .push_receiver import _bearer
    api=APIRouter(prefix=PREFIX)
    admin=APIRouter(prefix="/api/v1/admin/companies/{cid}/bridge")

    def who(user=Depends(actor)):
        if not user["administrator"]:
            raise HTTPException(404,"Recurso indisponível.")
        return user["username"]

    @api.get("/reps")
    def directory(request:Request):
        token=_bearer(request)
        with connect(config.database) as db:
            db.execute("BEGIN")
            cid=tenant(db,token)
            values=request.query_params.getlist("cursor")
            try:
                if request.query_params and (set(request.query_params)!={"cursor"} or len(values)!=1):
                    raise ValueError
                cursor=str(UUID(values[0])) if values else ""
            except ValueError:
                raise HTTPException(422,"Cursor inválido.") from None
            rows=db.execute("""SELECT d.connector_uuid AS id,d.name,e.id AS establishment_id,e.name AS establishment_name, i.local_uuid AS connector_device_id
                FROM device d JOIN establishment e ON e.id=d.establishment_id AND e.company_id=d.company_id
                LEFT JOIN connector_device_identity i ON i.device_id=d.id
                WHERE d.company_id=? AND d.connector_uuid>? ORDER BY d.connector_uuid LIMIT ?""",
                (cid,cursor,PAGE_SIZE+1)).fetchall()
            return {"company_id":db.execute("SELECT uid FROM company_bridge_identity WHERE company_id=?",(cid,)).fetchone()[0],
                "reps":[{**{k:row[k] for k in row.keys() if row[k] is not None},"establishment_id":str(row["establishment_id"])} for row in rows[:PAGE_SIZE]],
                "next_cursor":rows[PAGE_SIZE-1]["id"] if len(rows)>PAGE_SIZE else None}

    @admin.get("")
    def status(cid:int,username=Depends(who)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            return _snapshot(db,cid)

    @admin.post("/token")
    def issue(cid:int,request:Request,response:Response,username=Depends(who)):
        if request.url.scheme!="https" and (request.url.scheme!="http" or request.url.hostname not in {"localhost","127.0.0.1","::1"}):
            raise HTTPException(403,"Emita credenciais apenas por HTTPS ou localhost no laboratório.")
        response.headers["Pragma"]="no-cache"
        response.headers["Referrer-Policy"]="no-referrer"
        token="pmc_"+secrets.token_urlsafe(32)
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            before=_snapshot(db,cid)
            db.execute("INSERT OR IGNORE INTO company_bridge_identity(company_id,uid) VALUES(?,?)",(cid,str(uuid4())))
            db.execute("""INSERT INTO company_bridge_receiver(company_id,token_hash) VALUES(?,?)
                 ON CONFLICT(company_id) DO UPDATE SET token_hash=excluded.token_hash,issued_at=CURRENT_TIMESTAMP""",
                (cid,sha256(token.encode("ascii")).digest()))
            _audit(db,username,"company.bridge.rotate" if before["enabled"] else "company.bridge.issue",cid)
            return dict(_snapshot(db,cid),token=token)

    @admin.post("/revoke")
    def revoke(cid:int,username=Depends(who)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            _snapshot(db,cid)
            db.execute("DELETE FROM company_bridge_receiver WHERE company_id=?",(cid,))
            _audit(db,username,"company.bridge.revoke",cid)
            return _snapshot(db,cid)

    return api,admin
