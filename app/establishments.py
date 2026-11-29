"""Estabelecimentos, permissões explícitas e credenciais revogáveis do receptor AFD."""
from hashlib import sha256
import json
import re
import secrets
import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field

from .db import connect
from .timecard import Input, TEXT

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS establishment (
        id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES company(id),
        name TEXT NOT NULL COLLATE NOCASE CHECK(length(trim(name))>0),
        is_headquarters INTEGER NOT NULL DEFAULT 0 CHECK(is_headquarters IN (0,1)),
        UNIQUE(company_id,name)
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS establishment_one_headquarters
        ON establishment(company_id) WHERE is_headquarters=1""",
    """CREATE TABLE IF NOT EXISTS establishment_grant (
        username TEXT NOT NULL REFERENCES account(username),
        establishment_id INTEGER NOT NULL REFERENCES establishment(id),
        role TEXT NOT NULL CHECK(role IN ('operator','viewer')),
        PRIMARY KEY(username,establishment_id)
    )""",
    """CREATE TABLE IF NOT EXISTS establishment_receiver (
        establishment_id INTEGER PRIMARY KEY REFERENCES establishment(id),
        token_hash BLOB NOT NULL UNIQUE CHECK(typeof(token_hash)='blob' AND length(token_hash)=32),
        issued_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TRIGGER IF NOT EXISTS company_create_headquarters AFTER INSERT ON company BEGIN
         INSERT INTO establishment(company_id,name,is_headquarters) VALUES(NEW.id,'Matriz',1);
    END""",
    """CREATE TRIGGER IF NOT EXISTS establishment_scope_immutable
        BEFORE UPDATE OF id,company_id,is_headquarters ON establishment
        WHEN NEW.id!=OLD.id OR NEW.company_id!=OLD.company_id OR NEW.is_headquarters!=OLD.is_headquarters
        BEGIN SELECT RAISE(ABORT,'Escopo do estabelecimento não pode mudar'); END""",
    """CREATE TRIGGER IF NOT EXISTS establishment_headquarters_not_removed BEFORE DELETE ON establishment
        WHEN OLD.is_headquarters=1
        BEGIN SELECT RAISE(ABORT,'Matriz não pode ser removida'); END""",
)

DEVICE_GUARDS = (
    """CREATE INDEX IF NOT EXISTS device_establishment_idx ON device(establishment_id,id)""",
    """CREATE INDEX IF NOT EXISTS establishment_grant_scope_idx ON establishment_grant(establishment_id,username)""",
    """CREATE TRIGGER IF NOT EXISTS device_verify_establishment_insert
        BEFORE INSERT ON device WHEN NEW.establishment_id IS NOT NULL AND NOT EXISTS(
            SELECT 1 FROM establishment s WHERE s.id=NEW.establishment_id AND s.company_id=NEW.company_id)
        BEGIN SELECT RAISE(ABORT,'Equipamento e estabelecimento de empresas distintas'); END""",
    """CREATE TRIGGER IF NOT EXISTS device_default_headquarters AFTER INSERT ON device
        WHEN NEW.establishment_id IS NULL BEGIN
            UPDATE device SET establishment_id=(SELECT id FROM establishment s
                WHERE s.company_id=NEW.company_id AND s.is_headquarters=1) WHERE id=NEW.id;
        END""",
    """CREATE TRIGGER IF NOT EXISTS device_verify_establishment_update
        BEFORE UPDATE OF establishment_id,company_id ON device WHEN NEW.establishment_id IS NULL OR NOT EXISTS(
            SELECT 1 FROM establishment s WHERE s.id=NEW.establishment_id AND s.company_id=NEW.company_id)
        BEGIN SELECT RAISE(ABORT,'Equipamento fora do estabelecimento'); END""",
)


def initialize(db):
    """Run after app tables exist, inside the initializer's BEGIN IMMEDIATE."""
    for statement in SCHEMA:
        db.execute(statement)
    db.execute("""INSERT INTO establishment(company_id,name,is_headquarters)
        SELECT id,'Matriz',1 FROM company c WHERE NOT EXISTS(
            SELECT 1 FROM establishment s WHERE s.company_id=c.id AND s.is_headquarters=1)""")
    # One-time migration: no implicit company permission synchronisation on startup.
    device_columns = {row[1] for row in db.execute("PRAGMA table_info(device)")}
    if "establishment_id" not in device_columns:
        db.execute("ALTER TABLE device ADD COLUMN establishment_id INTEGER REFERENCES establishment(id)")
        db.execute("""INSERT INTO establishment_grant(username,establishment_id,role)
            SELECT m.username,s.id,m.role FROM membership m JOIN establishment s ON
                s.company_id=m.company_id AND s.is_headquarters=1""")
        db.execute("""UPDATE device SET interval_seconds=0,next_run=0,
            establishment_id=(SELECT s.id FROM establishment s WHERE s.company_id=device.company_id AND s.is_headquarters=1)""")
        db.execute("""UPDATE job SET status='failed',lease_id=NULL,lease_until=NULL,
            error='Coleta antiga suspensa; use o receptor push do estabelecimento.'
            WHERE status IN ('pending','running')""")
    for statement in DEVICE_GUARDS:
        db.execute(statement)


def headquarters_id(db, cid):
    row = db.execute("SELECT id FROM establishment WHERE company_id=? AND is_headquarters=1",(cid,)).fetchone()
    if row is None:
        raise HTTPException(404,"Recurso indisponível")
    return row[0]


def authorize_company(db, user, company_id, write=False):
    membership = db.execute("SELECT role FROM membership WHERE username=? AND company_id=?",
                            (user["username"],company_id)).fetchone()
    allowed_write = bool(user["administrator"] or (membership and membership["role"]=="operator"))
    if not (allowed_write or (membership and not write)):
        raise HTTPException(404,"Recurso indisponível")
    return allowed_write


def device_allowed(db, user, establishment_id, write=False):
    return bool(db.execute("""SELECT 1 FROM establishment s WHERE s.id=? AND
        (? <> 0 OR EXISTS(SELECT 1 FROM establishment_grant g WHERE g.establishment_id=s.id
        AND g.username=? AND (?=0 OR g.role='operator')))""",
        (establishment_id,int(user["administrator"]),user["username"],int(write))).fetchone())


def permitted_establishments(db, user, cid):
    return db.execute("""SELECT s.id,s.company_id,s.name,s.is_headquarters FROM establishment s WHERE s.company_id=?
        AND (? <> 0 OR EXISTS(SELECT 1 FROM establishment_grant g WHERE g.establishment_id=s.id AND g.username=?))
        ORDER BY s.is_headquarters DESC,s.name,s.id""",(cid,int(user["administrator"]),user["username"])).fetchall()


def scope_device(db, user, device_id, write=False):
    if not 1<=device_id<=9223372036854775807:
        raise HTTPException(404,"Recurso indisponível")
    row = db.execute("""SELECT d.* FROM device d JOIN establishment s ON s.id=d.establishment_id
        AND s.company_id=d.company_id WHERE d.id=?""",(device_id,)).fetchone()
    if row is None or not device_allowed(db,user,row["establishment_id"],write):
        raise HTTPException(404,"Recurso indisponível")
    return row


def device_scope(db, user, did, write=False):
    row = scope_device(db,user,did,write)
    return device_allowed(db,user,row["establishment_id"],True)


TOKEN_FORMAT = re.compile(r"pmr_[A-Za-z0-9_-]{43}")


def receiver_enabled(db, eid):
    return bool(db.execute("SELECT 1 FROM establishment_receiver WHERE establishment_id=?",(eid,)).fetchone())


def resolve_receiver_token(db, token):
    # The ingress must resolve inside its write transaction to serialize against revoke/rotate.
    if not isinstance(token,str) or not TOKEN_FORMAT.fullmatch(token):
        return None
    digest = sha256(token.encode("ascii")).digest()
    row = db.execute("SELECT establishment_id FROM establishment_receiver WHERE token_hash=?",(digest,)).fetchone()
    return row[0] if row is not None else None


def verify_receiver_token(db, eid, token):
    return eid is not None and resolve_receiver_token(db,token)==eid


def issue_receiver_token(db, eid):
    token = "pmr_"+secrets.token_urlsafe(32)
    digest = sha256(token.encode("ascii")).digest()
    row = db.execute("""INSERT INTO establishment_receiver(establishment_id,token_hash) VALUES(?,?)
        ON CONFLICT(establishment_id) DO UPDATE SET token_hash=excluded.token_hash,issued_at=CURRENT_TIMESTAMP
        RETURNING issued_at""",(eid,digest)).fetchone()
    return token,row[0]


class Establishment(Input):
    company_id: int = Field(strict=True,gt=0,le=9223372036854775807)
    name: TEXT


class Rename(Input):
    name: TEXT


class Grant(Input):
    username: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    role: Literal["operator","viewer","none"]


def _audit(db, who, action, eid, **details):
    db.execute("INSERT INTO configuration_audit(actor,action,entity,details) VALUES(?,?,?,?)",
               (who,action,str(eid),json.dumps(details,ensure_ascii=True,separators=(",",":"))))


def _establishment(db, eid):
    if not 1<=eid<=9223372036854775807:
        raise HTTPException(404,"Recurso indisponível")
    s = db.execute("SELECT * FROM establishment WHERE id=?",(eid,)).fetchone()
    if s is None:
        raise HTTPException(404,"Recurso indisponível")
    return s


def _receiver_state(issued_at=None):
    return {"receiver_enabled":issued_at is not None,"receiver_configured":issued_at is not None,
            "receiver_token_issued_at":issued_at}


def router(config, actor):
    api = APIRouter(prefix="/api/v1/admin/establishments")

    def admin(me=Depends(actor)):
        if not me["administrator"]:
            raise HTTPException(404,"Recurso indisponível")
        return me["username"]

    @api.get("")
    def list_all(who=Depends(admin)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            establishments=[]
            for row in db.execute("""SELECT s.*,r.issued_at FROM establishment s LEFT JOIN establishment_receiver r
                ON r.establishment_id=s.id ORDER BY s.company_id,s.is_headquarters DESC,s.name,s.id"""):
                establishments.append({"id":row["id"],"company_id":row["company_id"],"name":row["name"],
                    "is_headquarters":bool(row["is_headquarters"]),**_receiver_state(row["issued_at"])})
            grants=[dict(r) for r in db.execute("SELECT * FROM establishment_grant ORDER BY establishment_id,username")]
            return {"establishments":establishments,"grants":grants}

    @api.post("",status_code=201)
    def create(data:Establishment,who=Depends(admin)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            headquarters_id(db,data.company_id)
            try:
                eid=db.execute("INSERT INTO establishment(company_id,name) VALUES(?,?)",(data.company_id,data.name)).lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409,"Nome de estabelecimento já utilizado nesta empresa.") from None
            _audit(db,who,"establishment.create",eid,company_id=data.company_id)
            return {"id":eid}

    @api.post("/{eid}/name")
    def rename(eid:int,data:Rename,who=Depends(admin)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            _establishment(db,eid)
            try:
                db.execute("UPDATE establishment SET name=? WHERE id=?",(data.name,eid))
            except sqlite3.IntegrityError:
                raise HTTPException(409,"Nome de estabelecimento já utilizado nesta empresa.") from None
            _audit(db,who,"establishment.rename",eid)
            return {"id":eid,"name":data.name}

    @api.post("/{eid}/receiver/token")
    def generate(eid:int,request:Request,response:Response,who=Depends(admin)):
        if request.url.scheme!="https" and (request.url.scheme!="http" or request.url.hostname not in {"localhost","127.0.0.1","::1"}):
            raise HTTPException(403,"Emita credenciais apenas por HTTPS ou localhost no laboratório.")
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        response.headers["Referrer-Policy"] = "no-referrer"
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            _establishment(db,eid)
            prior=receiver_enabled(db,eid)
            token,issued_at=issue_receiver_token(db,eid)
            _audit(db,who,"establishment.receiver.rotate" if prior else "establishment.receiver.issue",eid)
            return {"establishment_id":eid,"token":token,**_receiver_state(issued_at)}

    @api.post("/{eid}/receiver/revoke")
    def revoke(eid:int,who=Depends(admin)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            _establishment(db,eid)
            db.execute("DELETE FROM establishment_receiver WHERE establishment_id=?",(eid,))
            _audit(db,who,"establishment.receiver.revoke",eid)
            return _receiver_state()

    @api.post("/{eid}/grants")
    def grant(eid:int,data:Grant,who=Depends(admin)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            _establishment(db,eid)
            user=db.execute("SELECT administrator FROM account WHERE username=?",(data.username,)).fetchone()
            if not user:
                raise HTTPException(404,"Recurso indisponível")
            if user["administrator"]:
                raise HTTPException(422,"O administrador da instalação não depende de concessão local.")
            if data.role=="none":
                db.execute("DELETE FROM establishment_grant WHERE username=? AND establishment_id=?",(data.username,eid))
            else:
                db.execute("""INSERT INTO establishment_grant(username,establishment_id,role) VALUES(?,?,?)
                    ON CONFLICT(username,establishment_id) DO UPDATE SET role=excluded.role""",(data.username,eid,data.role))
            _audit(db,who,"establishment.grant",eid,username=data.username,role=data.role)
            return {"username":data.username,"establishment_id":eid,"role":data.role}

    return api
