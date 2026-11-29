"""Inbound, establishment-scoped delivery of AFD bytes supplied by the Connector."""
import base64
import binascii
import hashlib
import hmac
import json
import re
import sqlite3
from functools import partial
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from .afd import LIMIT, InvalidAfd, persist
from .db import connect

PREFIX = "/api/v1/ponto-manager/conector"
PUSH_PATH = PREFIX + "/afd"
BASE64_LIMIT = 4 * ((LIMIT + 2) // 3)
PUSH_BODY_LIMIT = BASE64_LIMIT + 4096
STATUS_BODY_LIMIT = 2048
_TOKENS = re.compile(r"(?i:Bearer) ([A-Za-z0-9_-]{32,160})")
UNAVAILABLE = "REP não vinculado a este estabelecimento."
BAD_REQUEST = "Entrega inválida. Verifique os campos, o tamanho e o SHA-256 informados."
UNAUTHORIZED = "Token do estabelecimento inválido."
SCHEMA = """
CREATE TABLE IF NOT EXISTS connector_push_delivery (
 establishment_id INTEGER NOT NULL REFERENCES establishment(id),
 company_id INTEGER NOT NULL REFERENCES company(id),
 delivery_id TEXT NOT NULL, device_id INTEGER NOT NULL REFERENCES device(id),
 rep_uid TEXT NOT NULL, filename TEXT NOT NULL, sha256 TEXT NOT NULL,
 afd_id INTEGER NOT NULL REFERENCES afd(id),
 byte_kind TEXT NOT NULL DEFAULT 'normalized_connector' CHECK(byte_kind='normalized_connector'),
 accepted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(establishment_id,delivery_id)
);
CREATE INDEX IF NOT EXISTS connector_push_delivery_accepted
 ON connector_push_delivery(establishment_id,accepted_at);
CREATE TABLE IF NOT EXISTS connector_push_status (
 establishment_id INTEGER NOT NULL REFERENCES establishment(id),
 device_id INTEGER NOT NULL REFERENCES device(id),
 rep_uid TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('online','offline')),
 received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(establishment_id,device_id)
);
"""


class Delivery(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    delivery_id: UUID
    rep_id: UUID
    filename: str = Field(min_length=1,max_length=140)
    content_b64: str = Field(min_length=4,max_length=BASE64_LIMIT)
    sha256: Annotated[str,StringConstraints(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]


class ConnectorStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    rep_id: UUID
    state: Literal["online","offline"]


def _unauthorized():
    return HTTPException(401,UNAUTHORIZED,headers={"WWW-Authenticate":"Bearer", "Cache-Control":"no-store"})


def _bearer(request):
    # ASGI scheme is set by Uvicorn and by its trusted proxy middleware only.
    # Do not trust a client-provided X-Forwarded-Proto inside this route.
    if request.url.scheme!="https":
        raise HTTPException(403,"A recepção do Conector exige HTTPS.")
    headers = request.headers.getlist("authorization")
    found = _TOKENS.fullmatch(headers[0]) if len(headers)==1 else None
    if not found:
        raise _unauthorized()
    return found.group(1)


def _establishment(db,token,rep_uid=None):
    from .establishments import resolve_receiver_token
    establishment_id = resolve_receiver_token(db,token)
    if establishment_id is None:
        raise _unauthorized()
    return establishment_id


def _known_token(config,token):
    with connect(config.database) as db:
        _establishment(db,token)


def _pairs(items):
    result = dict(items)
    if len(result)!=len(items):
        raise ValueError("Chave JSON repetida")
    return result


async def _payload(request,limit=PUSH_BODY_LIMIT):
    types = request.headers.getlist("content-type")
    lengths = request.headers.getlist("content-length")
    if len(types)!=1 or types[0].split(";",1)[0].strip().lower()!="application/json":
        raise HTTPException(415,"A entrega deve usar application/json.")
    if len(lengths)!=1 or not re.fullmatch(r"[0-9]{1,9}",lengths[0]) or request.headers.getlist("transfer-encoding"):
        raise HTTPException(400,"Tamanho declarado da entrega inválido.")
    declared = int(lengths[0])
    if declared>limit:
        raise HTTPException(413,"Entrega acima do limite.")
    raw = bytearray()
    try:
        async for chunk in request.stream():
            if len(raw)+len(chunk)>limit:
                raise HTTPException(413,"Entrega acima do limite.")
            if len(raw)+len(chunk)>declared:
                raise HTTPException(400,"Tamanho declarado da entrega inválido.")
            raw.extend(chunk)
    except ClientDisconnect:
        raise HTTPException(400,"Entrega interrompida.") from None
    if len(raw)!=declared:
        raise HTTPException(400,"Tamanho declarado da entrega inválido.")
    return raw


def _decode(raw):
    try:
        data = Delivery.model_validate(json.loads(raw.decode("utf-8"),object_pairs_hook=_pairs))
        name = data.filename
        if (name!=name.strip() or name in (".","..") or any(ch in name for ch in "/\\:")
                or not name.isprintable()):
            raise ValueError()
        content = base64.b64decode(data.content_b64,validate=True)
        if not content or len(content)>LIMIT or not hmac.compare_digest(hashlib.sha256(content).hexdigest(),data.sha256):
            raise ValueError()
    except (ValidationError,ValueError,UnicodeError,binascii.Error,RecursionError):
        raise HTTPException(422,BAD_REQUEST) from None
    return data,content


def _rep(db,establishment_id,rep_uid):
    row = db.execute("""SELECT d.* FROM device d JOIN establishment e
              ON e.id=d.establishment_id AND e.company_id=d.company_id
              WHERE d.establishment_id=? AND d.connector_uuid=?""",(establishment_id,rep_uid)).fetchone()
    if row is None:
        raise HTTPException(403,UNAVAILABLE)
    return row


def _ingest(config,token,raw,resolve=_establishment,*,company_scope=False):
    data,content = _decode(raw)
    delivery,rep_uid = str(data.delivery_id),str(data.rep_id)
    try:
        with connect(config.database) as db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            # Coupled to the write so a token revoked while the body is in
            # flight cannot be used to accept a new delivery.
            eid=resolve(db,token,rep_uid)
            if company_scope:
                d=_rep(db,eid,rep_uid)
                bound=db.execute("""SELECT establishment_id FROM company_bridge_delivery WHERE company_id=? AND delivery_id=?""",
                    (d["company_id"],delivery)).fetchone()
                if bound is not None and bound["establishment_id"]!=eid:
                    raise HTTPException(409,"Identificador da entrega já usado para dados diferentes.")
            previous = db.execute("""SELECT device_id,rep_uid,filename,sha256 FROM connector_push_delivery
                   WHERE establishment_id=? AND delivery_id=?""",(eid,delivery)).fetchone()
            if previous and (previous["rep_uid"],previous["filename"],previous["sha256"])!=(rep_uid,data.filename,data.sha256):
                raise HTTPException(409,"Identificador da entrega já usado para dados diferentes.")
            device = _rep(db,eid,rep_uid)
            if previous:
                if previous["device_id"]!=device["id"]:
                    raise HTTPException(409,"O vínculo atual do REP difere da entrega original.")
                status,code = "duplicate",200
            else:
                result = persist(db,device,data.filename,content,"connector-push",advance=True)
                db.execute("""INSERT INTO connector_push_delivery(establishment_id,company_id,delivery_id,
                    device_id,rep_uid,filename,sha256,afd_id) VALUES(?,?,?,?,?,?,?,?)""",
                           (eid,device["company_id"],delivery,device["id"],rep_uid,data.filename,data.sha256,result["afd_id"]))
                status,code = "accepted",201
            if company_scope:
                db.execute("INSERT OR IGNORE INTO company_bridge_delivery VALUES(?,?,?)",(device["company_id"],delivery,eid))
        # Acknowledge only after the connection context committed:
        # receipt, content, NSR/checkpoint and provenance are all-or-nothing.
        return JSONResponse({"delivery_id":delivery,"sha256":data.sha256,"status":status},status_code=code)
    except InvalidAfd as exc:
        detail = ("Lacuna de NSR. Confira o histórico e o checkpoint; o envio não foi aceito."
                  if str(exc)=="Lacuna de NSR: checkpoint mantido" else
                  "AFD inválido ou conflitante com os registros deste REP.")
        raise HTTPException(422,detail) from None
    except sqlite3.OperationalError as exc:
        if (getattr(exc,"sqlite_errorcode",0) & 255) not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
            raise
        raise HTTPException(503,"Recepção temporariamente indisponível. Repita a mesma entrega.",
                            headers={"Retry-After":"2"}) from None


def _report_status(config,token,raw,resolve=_establishment):
    try:
        data = ConnectorStatus.model_validate(json.loads(raw.decode("utf-8"),object_pairs_hook=_pairs))
    except (ValueError,UnicodeError,RecursionError):
        raise HTTPException(422,"Estado inválido. Informe apenas rep_id e state.") from None
    rep_uid = str(data.rep_id)
    try:
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            eid=resolve(db,token,rep_uid)
            device = _rep(db,eid,rep_uid)
            row = db.execute("""INSERT INTO connector_push_status(establishment_id,device_id,rep_uid,state)
                VALUES(?,?,?,?) ON CONFLICT(establishment_id,device_id) DO UPDATE SET
                rep_uid=excluded.rep_uid,state=excluded.state,received_at=CURRENT_TIMESTAMP RETURNING received_at""",
                             (eid,device["id"],rep_uid,data.state)).fetchone()
        return {"rep_id":rep_uid,"state":data.state,"received_at":row[0]}
    except sqlite3.OperationalError as exc:
        if (getattr(exc,"sqlite_errorcode",0) & 255) not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
            raise
        raise HTTPException(503,"Recepção temporariamente indisponível.",
                            headers={"Retry-After":"2"}) from None


def push_router(config,*,prefix=PREFIX,known=_known_token,resolve=_establishment,company_scope=False):
    from .company_bridge import v3_post
    api=APIRouter(prefix=prefix)

    @api.post("/afd")
    async def receive(request:Request):
        token = _bearer(request)
        # Reject unauthorized requests before allocating the allowed JSON body.
        await run_in_threadpool(known,config,token)
        if company_scope:
            v3_post(request)
        raw = await _payload(request)
        return await run_in_threadpool(partial(_ingest,company_scope=company_scope),config,token,raw,resolve)

    @api.post("/status")
    async def report_status(request:Request):
        token = _bearer(request)
        await run_in_threadpool(known,config,token)
        if company_scope:
            v3_post(request)
        raw = await _payload(request,STATUS_BODY_LIMIT)
        return await run_in_threadpool(_report_status,config,token,raw,resolve)

    @api.get("/state")
    def state(request:Request):
        token = _bearer(request)
        ids = request.query_params.getlist("rep_id")
        try:
            if len(ids)!=1 or set(request.query_params)!={"rep_id"}:
                raise ValueError()
            rep_id = UUID(ids[0])
        except ValueError:
            raise HTTPException(422,"Informe apenas o UUID do REP.") from None
        with connect(config.database) as db:
            db.execute("BEGIN")
            eid=resolve(db,token,str(rep_id))
            d = _rep(db,eid,str(rep_id))
            return {"rep_id":str(rep_id),"state":{"last_nsr":d["last_nsr"],"next_nsr":d["last_nsr"]+1}}

    return api
