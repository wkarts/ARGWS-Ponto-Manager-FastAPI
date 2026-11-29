"""Fila ACL do site para o agente: somente collect_afd, por polling HTTPS."""
from datetime import datetime, timezone
from functools import partial
import hashlib
import hmac
import json
import re
import sqlite3
import time
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from .db import connect
from .company_bridge import eligible, v3_post
from .push_receiver import PREFIX, _bearer, _establishment, _known_token, _pairs, _rep

LEASE_SECONDS = 360
QUEUE_SECONDS = 900
MAX_ATTEMPTS = 3
BODY_LIMIT = 1024
UNAVAILABLE = "Comando indisponível para este REP."
EXPIRED = "Concessão vencida ou diferente; consulte a fila novamente."
OPERATION = "collect_afd"
SCHEMA = """
-- Permanent ordering of accepted receipts (unlike an implicit ROWID, stable
-- across maintenance/VACUUM). Backfill only receipts preceding this upgrade.
CREATE TABLE IF NOT EXISTS connector_command_delivery_ordinal (
 ordinal INTEGER PRIMARY KEY AUTOINCREMENT, establishment_id INTEGER NOT NULL, delivery_id TEXT NOT NULL,
 FOREIGN KEY(establishment_id,delivery_id) REFERENCES connector_push_delivery(establishment_id,delivery_id),
 UNIQUE(establishment_id,delivery_id)
);
CREATE TRIGGER IF NOT EXISTS connector_command_number_delivery AFTER INSERT ON connector_push_delivery
 BEGIN INSERT INTO connector_command_delivery_ordinal(establishment_id,delivery_id) VALUES(NEW.establishment_id,NEW.delivery_id); END;
INSERT INTO connector_command_delivery_ordinal(establishment_id,delivery_id)
 SELECT p.establishment_id,p.delivery_id FROM connector_push_delivery p
 WHERE NOT EXISTS(SELECT 1 FROM connector_command_delivery_ordinal o
     WHERE o.establishment_id=p.establishment_id AND o.delivery_id=p.delivery_id)
 ORDER BY p.accepted_at,p.establishment_id,p.delivery_id;
CREATE TABLE IF NOT EXISTS connector_command (
 id TEXT PRIMARY KEY, establishment_id INTEGER NOT NULL REFERENCES establishment(id),
 device_id INTEGER NOT NULL REFERENCES device(id), rep_uid TEXT NOT NULL,
 actor TEXT NOT NULL, operation TEXT NOT NULL CHECK(operation='collect_afd'),
 state TEXT NOT NULL CHECK(state IN ('pending','running','delivered','empty','failed','expired')),
 ready_at INTEGER NOT NULL, deadline INTEGER NOT NULL,
 delivery_floor INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
 lease_hash BLOB, lease_until INTEGER, delivery_id TEXT, delivery_sha256 TEXT, afd_id INTEGER REFERENCES afd(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, completed_at TEXT,
 FOREIGN KEY(establishment_id,delivery_id) REFERENCES connector_push_delivery(establishment_id,delivery_id),
 UNIQUE(establishment_id,delivery_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS connector_command_open_device
 ON connector_command(device_id) WHERE state IN ('pending','running');
CREATE INDEX IF NOT EXISTS connector_command_history
 ON connector_command(device_id,ready_at DESC,id);
"""


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid",hide_input_in_errors=True)
    rep_id: UUID


class Completion(Claim):
    lease_token: UUID
    status: Literal["delivered","empty","failed"]
    delivery_id: UUID | None


def _origin_matches(row, device):
    return (row["establishment_id"],row["device_id"],row["rep_uid"])==(
        device["establishment_id"],device["id"],device["connector_uuid"])


def _expire(db, device_id, now):
    db.execute("""UPDATE connector_command SET state='expired',lease_until=NULL,lease_hash=NULL,completed_at=CURRENT_TIMESTAMP
        WHERE device_id=? AND state IN ('pending','running') AND (deadline<=? OR
        (state='running' AND lease_until<=? AND attempts>=?))""",(device_id,now,now,MAX_ATTEMPTS))


def enqueue_command(db, device, actor, now=None):
    """Call inside BEGIN IMMEDIATE after applying the site's write grant."""
    if not eligible(db,device):
        raise HTTPException(409,"Vincule o REP e habilite o Bridge da empresa ou o receptor do estabelecimento.")
    current = int(time.time()) if now is None else int(now)
    did=device["id"]
    _expire(db,did,current)
    from .bridge_rep import v2_is_open
    if v2_is_open(db,did,current):
        raise HTTPException(409,"Já existe uma operação aberta para este REP.")
    opened=db.execute("SELECT * FROM connector_command WHERE device_id=? AND state IN ('pending','running')",(did,)).fetchone()
    if opened and not _origin_matches(opened,device):
        db.execute("""UPDATE connector_command SET state='expired',lease_until=NULL,lease_hash=NULL,completed_at=CURRENT_TIMESTAMP
            WHERE id=?""",(opened["id"],))
        opened=None
    if opened:
        return opened["id"]
    # The trigger records accepted durable receipt order, even when enqueue and
    # delivery have the same clock second. Called under the same SQLite write lock.
    floor=db.execute("SELECT COALESCE(MAX(ordinal),0) FROM connector_command_delivery_ordinal").fetchone()[0]
    command_id=str(uuid4())
    db.execute("""INSERT INTO connector_command(id,establishment_id,device_id,rep_uid,actor,operation,state,ready_at,deadline,delivery_floor)
        VALUES(?,?,?,?,?,?,'pending',?,?,?)""",(command_id,device["establishment_id"],did,device["connector_uuid"],actor,OPERATION,
                                               current,current+QUEUE_SECONDS,floor))
    return command_id


def command_history(db, device_id, now=None):
    current=int(time.time()) if now is None else int(now)
    converted={"pending":"pending","running":"running","delivered":"done","empty":"done","failed":"failed","expired":"failed"}
    result=[]
    for row in db.execute("""SELECT id,operation,attempts,state,lease_until,deadline,afd_id,created_at,completed_at
                           FROM connector_command WHERE device_id=? ORDER BY ready_at DESC,rowid DESC LIMIT 100""",(device_id,)):
        state=row["state"]
        if state in ("pending","running") and (row["deadline"]<=current or
                (state=="running" and row["lease_until"]<=current and row["attempts"]>=MAX_ATTEMPTS)):
            state="expired"
        elif state=="running" and row["lease_until"]<=current:
            state="pending"
        error={"failed":"O Conector local informou falha.","expired":"A solicitação expirou ou perdeu o vínculo."}.get(state)
        notice="Nenhuma marcação encontrada no intervalo" if state=="empty" else None
        result.append({"id":row["id"],"operation":row["operation"],"status":converted[state],"result":state,
                       "attempts":row["attempts"],"error":error,"notice":notice,"afd_id":row["afd_id"],
                       "created_at":row["created_at"],"completed_at":row["completed_at"]})
    return result


def _lease_hash(value):
    return hashlib.sha256(str(value).encode("ascii")).digest()


def _claim(db,token,data,now,*,resolve=_establishment):
    rep_uid=str(data.rep_id)
    eid=resolve(db,token,rep_uid)
    device=_rep(db,eid,rep_uid)
    _expire(db,device["id"],now)
    row=db.execute("""SELECT * FROM connector_command WHERE device_id=? AND establishment_id=? AND rep_uid=?
        AND ((state='pending' AND ready_at<=?) OR (state='running' AND lease_until<=? AND attempts<?))
        AND deadline>?""",(device["id"],eid,rep_uid,now,now,MAX_ATTEMPTS,now)).fetchone()
    if row is None:
        return None
    lease=uuid4()
    expiry=min(now+LEASE_SECONDS,row["deadline"])
    db.execute("""UPDATE connector_command SET state='running',lease_hash=?,lease_until=?,attempts=attempts+1 WHERE id=?""",
               (_lease_hash(lease),expiry,row["id"]))
    return {"command_id":row["id"],"rep_id":rep_uid,"lease_token":str(lease),"operation":OPERATION,
            "lease_expires_at":datetime.fromtimestamp(expiry,timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")}


def _complete(db, token, command_id, data, now,*,resolve=_establishment):
    eid=resolve(db,token,str(data.rep_id))
    device=_rep(db,eid,str(data.rep_id))
    row=db.execute("""SELECT * FROM connector_command WHERE id=? AND device_id=? AND establishment_id=? AND rep_uid=?""",
                   (command_id,device["id"],eid,str(data.rep_id))).fetchone()
    if row is None:
        raise HTTPException(404,UNAVAILABLE)
    lease=_lease_hash(data.lease_token)
    same_lease=row["lease_hash"] is not None and hmac.compare_digest(row["lease_hash"],lease)
    delivery_id=str(data.delivery_id) if data.delivery_id is not None else None
    if row["state"] in {"delivered","empty","failed"}:
        # Exact replay of a committed completion is a read; it does not count as
        # re-accepting an expired lease or redraw existing AFD/NSR.
        if not same_lease or (row["state"],row["delivery_id"])!=(data.status,delivery_id):
            raise HTTPException(409,"Comando já concluído com outro resultado.")
        return _completed(row)
    if row["state"]!="running" or not same_lease or min(row["lease_until"],row["deadline"])<=now:
        raise HTTPException(409,EXPIRED)
    receipt=None
    if data.status=="delivered":
        if delivery_id is None:
            raise HTTPException(422,"Informe o identificador do recibo aceito.")
        receipt=db.execute("""SELECT p.afd_id,p.sha256 FROM connector_push_delivery p
            JOIN afd a ON a.id=p.afd_id AND a.sha256=p.sha256 AND a.device_id=p.device_id
            JOIN connector_command_delivery_ordinal o ON o.establishment_id=p.establishment_id AND o.delivery_id=p.delivery_id
            WHERE p.establishment_id=? AND p.company_id=? AND p.device_id=? AND p.rep_uid=?
            AND p.delivery_id=? AND o.ordinal>?
            AND NOT EXISTS (SELECT 1 FROM connector_command c
                WHERE c.establishment_id=p.establishment_id AND c.delivery_id=p.delivery_id)""",
            (eid,device["company_id"],device["id"],str(data.rep_id),delivery_id,row["delivery_floor"])).fetchone()
        if receipt is None:
            raise HTTPException(409,"Recibo novo deste REP indisponível para o comando.")
    elif delivery_id is not None:
        raise HTTPException(422,"Este resultado não aceita um identificador de entrega.")
    completed=db.execute("""UPDATE connector_command SET state=?,delivery_id=?,delivery_sha256=?,afd_id=?,
        lease_until=NULL,completed_at=CURRENT_TIMESTAMP WHERE id=? RETURNING *""",
        (data.status,delivery_id,receipt["sha256"] if receipt else None,receipt["afd_id"] if receipt else None,command_id)).fetchone()
    return _completed(completed)


def _completed(row):
    return {"command_id":row["id"],"rep_id":row["rep_uid"],"status":row["state"],"delivery_id":row["delivery_id"],
            "sha256":row["delivery_sha256"]}


async def _read(request, model, limit=BODY_LIMIT):
    types=request.headers.getlist("content-type")
    lengths=request.headers.getlist("content-length")
    if len(types)!=1 or types[0].split(";",1)[0].strip().lower()!="application/json":
        raise HTTPException(415,"Comando exige application/json.")
    if len(lengths)!=1 or not re.fullmatch(r"[0-9]{1,9}",lengths[0]) or request.headers.getlist("transfer-encoding"):
        raise HTTPException(400,"Tamanho inválido.")
    declared=int(lengths[0])
    if declared>limit:
        raise HTTPException(413,"Comando acima do limite.")
    raw=bytearray()
    try:
        async for part in request.stream():
            if len(raw)+len(part)>declared:
                raise ValueError
            raw.extend(part)
        if len(raw)!=declared:
            raise ValueError
        return model.model_validate(json.loads(raw.decode("utf-8"),object_pairs_hook=_pairs))
    except (ValueError,UnicodeError,RecursionError,ClientDisconnect):
        raise HTTPException(422,"Comando inválido. Confira os campos obrigatórios.") from None


def _mutate(config, action, *args):
    try:
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            return action(db,*args,int(time.time()))
    except sqlite3.OperationalError as exc:
        if getattr(exc,"sqlite_errorcode",0) & 255 not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
            raise
        raise HTTPException(503,"Fila temporariamente indisponível. Tente novamente.",headers={"Retry-After":"2"}) from None


def command_router(config,*,prefix=PREFIX,known=_known_token,resolve=_establishment,company_scope=False):
    router=APIRouter(prefix=prefix+"/commands")

    @router.post("/claim")
    async def claim(request:Request,response:Response):
        token=_bearer(request)
        await run_in_threadpool(known,config,token)
        if company_scope:
            v3_post(request)
        data=await _read(request,Claim)
        result=await run_in_threadpool(_mutate,config,partial(_claim,resolve=resolve),token,data)
        if result is None:
            return Response(status_code=204,headers={"Cache-Control":"no-store"})
        response.headers["Cache-Control"]="no-store"
        return result

    @router.post("/{command_id}/complete")
    async def complete(command_id:str,request:Request,response:Response):
        token=_bearer(request)
        await run_in_threadpool(known,config,token)
        if company_scope:
            v3_post(request)
        try:
            command_id=str(UUID(command_id))
        except ValueError:
            raise HTTPException(404,UNAVAILABLE) from None
        data=await _read(request,Completion)
        response.headers["Cache-Control"]="no-store"
        return await run_in_threadpool(_mutate,config,partial(_complete,resolve=resolve),token,command_id,data)

    return router
