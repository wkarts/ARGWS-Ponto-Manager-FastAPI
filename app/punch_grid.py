"""Six-slot civil-day treatment grid; originals are never rewritten."""
from collections import defaultdict
from datetime import date, timedelta
from hashlib import sha256
import json
from typing import Annotated

from fastapi import Depends, HTTPException
from pydantic import Field, StringConstraints, model_validator

from . import manual
from . import operational_permissions as op
from .db import connect
from .timecard import HM, MONTH, Input, month_range

COLUMNS = 6
SCHEMA = """
CREATE TABLE IF NOT EXISTS punch_grid_request (
 employee_id INTEGER NOT NULL REFERENCES employee(id), request_key TEXT NOT NULL,
 batch_id INTEGER NOT NULL REFERENCES punch_batch(id), digest TEXT NOT NULL, actor TEXT NOT NULL,
 operation_count INTEGER NOT NULL, PRIMARY KEY(employee_id,request_key));
"""


class Edit(Input):
    day: date
    slot: int = Field(strict=True, ge=1, le=COLUMNS)
    time: HM | None


class GridEdit(Input):
    month: MONTH
    request_key: manual.Key
    expected_hash: Annotated[str,StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    timezone: Annotated[str,StringConstraints(strip_whitespace=True,min_length=1,max_length=80)]
    reason: manual.Reason
    edits: list[Edit] = Field(min_length=1,max_length=50)

    @model_validator(mode="after")
    def unique(self):
        if len({(e.day,e.slot) for e in self.edits})!=len(self.edits):
            raise ValueError("Cada célula só pode ser editada uma vez.")
        return self


def _digest(data):
    return sha256(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def grid(db,cid,employee,month):
    lo,hi=month_range(month)
    days=defaultdict(list)
    for m in db.execute("""SELECT m.device_id,m.nsr,m.occurred_at,m.local_day,d.timezone
        FROM mark m JOIN device d ON d.id=m.device_id WHERE d.company_id=? AND m.worker=?
        AND m.local_day BETWEEN ? AND ? AND COALESCE((SELECT decision FROM review r
        WHERE r.device_id=m.device_id AND r.nsr=m.nsr ORDER BY id DESC LIMIT 1),'accept')<>'ignore'""",
        (cid,employee["identifier"],lo.isoformat(),hi.isoformat())):
        days[m["local_day"]].append({"source":"afd","time":manual.local_hm(m),"timezone":m["timezone"],
                                      "device_id":m["device_id"],"nsr":m["nsr"]})
    for m in manual.active_marks(db,employee["id"],lo.isoformat(),hi.isoformat()):
        days[m["local_day"]].append({"source":"manual","time":m["time"],"timezone":m["timezone"],"manual_id":m["id"]})
    closing=db.execute("SELECT id,sha256 FROM closing WHERE employee_id=? AND month=?",
                       (employee["id"],month)).fetchone()
    rows=[]
    for day_i in range(hi.day):
        day=(lo+timedelta(days=day_i)).isoformat()
        marks=sorted(days[day],key=lambda m:(m["time"],m["source"],m.get("device_id",0),m.get("nsr",0),m.get("manual_id",0)))
        active=employee["admitted"]<=day and (not employee["dismissed"] or day<=employee["dismissed"])
        rows.append({"day":day,"active":active,"marks":marks})
    h=_digest([cid,employee["id"],month,dict(closing) if closing else None,rows])
    visible=[]
    for row in rows:
        visible.append({**row,"marks":row["marks"][:COLUMNS],"overflow":max(0,len(row["marks"])-COLUMNS)})
    return {"month":month,"closed":bool(closing),"rows":visible,"expected_hash":h}


def apply(db,cid,employee,data,actor):
    eid=employee["id"]
    fingerprint=_digest(data.model_dump(mode="json",exclude={"request_key"}))
    prior=db.execute("SELECT * FROM punch_grid_request WHERE employee_id=? AND request_key=?",
                     (eid,data.request_key)).fetchone()
    if prior:
        if prior["actor"]!=actor or prior["digest"]!=fingerprint:
            raise HTTPException(409,"Identificador da grade já usado para outra solicitação.")
        return {"batch_id":prior["batch_id"],"count":prior["operation_count"]}
    current=grid(db,cid,employee,data.month)
    if current["closed"]:
        raise HTTPException(409,"Competência fechada. Nenhum tratamento foi gravado.")
    if current["expected_hash"]!=data.expected_hash:
        raise HTTPException(409,"A grade mudou. Confira novamente os horários antes de aplicar.")
    rows={row["day"]:row for row in current["rows"]}
    removes,adds=[],[]
    for e in sorted(data.edits,key=lambda v:(v.day,v.slot)):
        key=e.day.isoformat()
        row=rows.get(key)
        if row is None or not row["active"] or row["overflow"]:
            raise HTTPException(409,"Um dia está fora do vínculo/competência ou excede seis batidas; confira pelo tratamento por dia.")
        i=e.slot-1
        prev=row["marks"][i] if len(row["marks"])>i else None
        if prev and prev["time"]==e.time or prev is None and e.time is None:
            continue
        if prev:
            if prev["source"]=="afd":
                removes.append(manual.Review(action="ignore",device_id=prev["device_id"],nsr=prev["nsr"],reason=data.reason))
            else:
                removes.append(manual.Void(action="void",manual_id=prev["manual_id"],reason=data.reason))
        if e.time is not None:
            adds.append(manual.Add(action="add",day=e.day,time=e.time,timezone=data.timezone,reason=data.reason))
    if not (removes or adds):
        raise HTTPException(422,"Nenhum horário foi alterado.")
    batch=manual.Batch(month=data.month,request_key="grid_"+_digest(data.request_key),changes=[*removes,*adds])
    written=manual.apply(db,cid,employee,batch,actor)
    db.execute("""INSERT INTO punch_grid_request(employee_id,request_key,batch_id,digest,actor,operation_count)
        VALUES(?,?,?,?,?,?)""",(eid,data.request_key,written["batch_id"],fingerprint,actor,written["count"]))
    return written


def mount(api,config,actor,scope,person):
    @api.get("/people/{employee_id}/punch-grid")
    def read(company_id:int,employee_id:int,month:MONTH,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            _,write=scope(db,user,company_id)
            state=grid(db,company_id,person(db,company_id,employee_id),month)
            return dict(state,can_write=op.choices(db,user,company_id,write)[op.TREAT])

    @api.post("/people/{employee_id}/punch-grid")
    def save(company_id:int,employee_id:int,data:GridEdit,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            scope(db,user,company_id,True)
            op.require(db,user,company_id,op.TREAT)
            return apply(db,company_id,person(db,company_id,employee_id),data,user["username"])
