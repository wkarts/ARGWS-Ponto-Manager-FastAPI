"""Justified timecard amendments. All writes are appended in one caller-held transaction."""
import hashlib
import json
from datetime import date, datetime, timezone
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from pydantic import Field, StringConstraints

from .timecard import HM, MONTH, Input, month_range

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
Key = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{16,96}$")]
Id = Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]


class Add(Input):
    action: Literal["add"]
    day: date
    time: HM
    timezone: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    reason: Reason


class Void(Input):
    action: Literal["void"]
    manual_id: Id
    reason: Reason


class Review(Input):
    action: Literal["ignore", "accept"]
    device_id: Id
    nsr: Id
    reason: Reason


class Batch(Input):
    month: MONTH
    request_key: Key
    changes: list[Annotated[Add | Void | Review, Field(discriminator="action")]] = Field(min_length=1, max_length=100)


MANUAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS punch_batch (
 id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employee(id), month TEXT NOT NULL,
 request_key TEXT NOT NULL, digest TEXT NOT NULL, actor TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(employee_id,request_key));
CREATE INDEX IF NOT EXISTS punch_batch_period ON punch_batch(employee_id,month,id);
CREATE TABLE IF NOT EXISTS manual_punch (
 id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employee(id),
 batch_id INTEGER NOT NULL REFERENCES punch_batch(id), position INTEGER NOT NULL, local_day TEXT NOT NULL, time TEXT NOT NULL,
 timezone TEXT NOT NULL, occurred_at TEXT NOT NULL, reason TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS manual_punch_days ON manual_punch(employee_id,local_day,time);
CREATE TABLE IF NOT EXISTS manual_void (
 manual_id INTEGER PRIMARY KEY REFERENCES manual_punch(id), batch_id INTEGER NOT NULL REFERENCES punch_batch(id), position INTEGER NOT NULL,
 reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS batch_review (
 review_id INTEGER PRIMARY KEY REFERENCES review(id), batch_id INTEGER NOT NULL REFERENCES punch_batch(id), position INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS manual_punch_batch ON manual_punch(batch_id,position);
CREATE INDEX IF NOT EXISTS manual_void_batch ON manual_void(batch_id,position);
CREATE INDEX IF NOT EXISTS batch_review_batch ON batch_review(batch_id,position);
"""

def active_marks(db, employee_id, start_iso, end_iso):
    return db.execute("""SELECT p.* FROM manual_punch p WHERE p.employee_id=? AND
        p.local_day BETWEEN ? AND ? AND NOT EXISTS(SELECT 1 FROM manual_void v WHERE v.manual_id=p.id)
        ORDER BY p.local_day,p.time,p.id""", (employee_id, start_iso, end_iso))


def afd_rows(db, cid, ident, day, *, device=None, nsr=None):
    sql = """SELECT m.device_id,m.nsr,m.occurred_at,m.local_day,d.name AS device_name,d.timezone,
         COALESCE((SELECT decision FROM review r WHERE r.device_id=m.device_id AND r.nsr=m.nsr
          ORDER BY r.id DESC LIMIT 1),'accept') AS decision
         FROM mark m JOIN device d ON d.id=m.device_id WHERE d.company_id=? AND m.worker=?"""
    args = [cid, ident]
    if day is not None:
        sql += " AND m.local_day=?"
        args.append(day)
    if device is not None:
        sql += " AND m.device_id=? AND m.nsr=?"
        args.extend([device, nsr])
    return db.execute(sql+" ORDER BY m.local_day,m.occurred_at,m.device_id,m.nsr", args)


def local_hm(row):
    return datetime.fromisoformat(row["occurred_at"]).astimezone(ZoneInfo(row["timezone"])).strftime("%H:%M")


def instant(change):
    try:
        z = ZoneInfo(change.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(422, "Fuso IANA inválido")
    naive = datetime.fromisoformat(f"{change.day}T{change.time}")
    # Refuse both DST gaps and folds; a local time alone cannot identify the latter.
    first, second = (naive.replace(tzinfo=z, fold=f) for f in (0, 1))
    if first.utcoffset()!=second.utcoffset() or first.astimezone(timezone.utc).astimezone(z).replace(tzinfo=None)!=naive:
        raise HTTPException(422, "Horário local inexistente ou ambíguo nesse fuso")
    return first.isoformat()


def apply(db, cid, employee, batch, actor):
    eid, ident = employee["id"], employee["identifier"]
    body = json.dumps(batch.model_dump(mode="json", exclude={"request_key"}), sort_keys=True, separators=(",",":"))
    digest = hashlib.sha256(body.encode()).hexdigest()
    old = db.execute("SELECT * FROM punch_batch WHERE employee_id=? AND request_key=?", (eid,batch.request_key)).fetchone()
    if old:
        if old["digest"]!=digest or old["actor"]!=actor:
            raise HTTPException(409, "Chave de envio já utilizada em outro lote")
        return {"batch_id":old["id"], "count":len(batch.changes)}
    if db.execute("SELECT 1 FROM closing WHERE employee_id=? AND month=?", (eid,batch.month)).fetchone():
        raise HTTPException(409, "Competência fechada. Nenhuma alteração foi aplicada.")
    bid = db.execute("INSERT INTO punch_batch(employee_id,month,request_key,digest,actor) VALUES (?,?,?,?,?)",
                     (eid,batch.month,batch.request_key,digest,actor)).lastrowid
    for position, op in enumerate(batch.changes,1):
        if op.action=="add":
            day = op.day.isoformat()
            if day[:7]!=batch.month or day<employee["admitted"] or (employee["dismissed"] and day>employee["dismissed"]):
                raise HTTPException(422, "Data fora da competência ou do vínculo")
            stamp = instant(op)
            if any(r["time"]==op.time for r in active_marks(db,eid,day,day)) or any(
                r["decision"]!="ignore" and local_hm(r)==op.time for r in afd_rows(db,cid,ident,day)):
                raise HTTPException(409, "Já existe batida considerada nesse dia e minuto")
            db.execute("""INSERT INTO manual_punch(employee_id,batch_id,position,local_day,time,timezone,occurred_at,reason)
                VALUES (?,?,?,?,?,?,?,?)""", (eid,bid,position,day,op.time,op.timezone,stamp,op.reason))
        elif op.action=="void":
            row = db.execute("SELECT id,local_day FROM manual_punch WHERE employee_id=? AND id=?", (eid,op.manual_id)).fetchone()
            if not row or row["local_day"][:7]!=batch.month:
                raise HTTPException(404, "Lançamento indisponível nesta seleção")
            if db.execute("SELECT 1 FROM manual_void WHERE manual_id=?", (op.manual_id,)).fetchone():
                raise HTTPException(409, "O lançamento já foi anulado")
            db.execute("INSERT INTO manual_void(manual_id,batch_id,position,reason) VALUES (?,?,?,?)", (op.manual_id,bid,position,op.reason))
        else:
            row = afd_rows(db,cid,ident,None,device=op.device_id,nsr=op.nsr).fetchone()
            if not row or row["local_day"][:7]!=batch.month:
                raise HTTPException(404, "Marcação AFD indisponível nesta seleção")
            if row["decision"]==op.action:
                raise HTTPException(409, "A marcação AFD já está no estado solicitado")
            if op.action=="accept" and any(r["time"]==local_hm(row) for r in active_marks(db,eid,row["local_day"],row["local_day"])):
                raise HTTPException(409, "Anule primeiro a batida manual coincidente")
            rid = db.execute("INSERT INTO review(device_id,nsr,decision,reason,actor) VALUES (?,?,?,?,?)",
                             (op.device_id,op.nsr,op.action,op.reason,actor)).lastrowid
            db.execute("INSERT INTO batch_review(review_id,batch_id,position) VALUES (?,?,?)",(rid,bid,position))
    return {"batch_id":bid, "count":len(batch.changes)}


def inspect(db, cid, employee, month, selected_day, before=None):
    lo, _ = month_range(month)
    day = selected_day.isoformat() if selected_day else lo.isoformat()
    if day[:7]!=month:
        raise HTTPException(422,"Selecione um dia da competência")
    eid=employee["id"]
    manual=[dict(r) for r in active_marks(db,eid,day,day)]
    afd=[dict(r,time=local_hm(r)) for r in afd_rows(db,cid,employee["identifier"],day)]
    batches=list(db.execute("""SELECT id,actor,created_at FROM punch_batch WHERE employee_id=? AND month=?
              AND (? IS NULL OR id<?) ORDER BY id DESC LIMIT 11""",(eid,month,before,before)))
    history=[]
    for b in batches[:10]:
        changes=[dict(r) for r in db.execute("""SELECT p.position,'add' AS action,p.local_day AS day,p.time,p.timezone,p.id AS manual_id,p.reason
          FROM manual_punch p WHERE p.batch_id=?""",(b["id"],))]
        changes.extend(dict(r) for r in db.execute("""SELECT v.position,'void' AS action,p.local_day AS day,p.time,p.timezone,p.id AS manual_id,v.reason
          FROM manual_void v JOIN manual_punch p ON p.id=v.manual_id WHERE v.batch_id=?""",(b["id"],)))
        changes.extend(dict(r,time=local_hm(r)) for r in db.execute("""SELECT br.position,r.decision AS action,m.local_day AS day,
          m.occurred_at,d.timezone,r.device_id,r.nsr,r.reason FROM batch_review br JOIN review r ON r.id=br.review_id
          JOIN mark m ON m.device_id=r.device_id AND m.nsr=r.nsr JOIN device d ON d.id=m.device_id WHERE br.batch_id=? ORDER BY r.id""",(b["id"],)))
        history.append(dict(b,changes=sorted(changes,key=lambda v:v["position"])))
    closed=bool(db.execute("SELECT 1 FROM closing WHERE employee_id=? AND month=?",(eid,month)).fetchone())
    return dict(day=day,manual=manual,afd=afd,history=history,closed=closed,
                next_before=batches[9]["id"] if len(batches)>10 else None)
