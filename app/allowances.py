"""Reasoned one-day allowances. An allowance is never a punch or worked time."""
from base64 import b64decode
from binascii import Error as Base64Error
from datetime import date
from hashlib import sha256
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import Depends, HTTPException, Response
from pydantic import Field, SecretStr, StringConstraints, model_validator

from . import operational_permissions as op
from .db import connect
from .object_store import read_file
from .timecard import Input, MONTH, TEXT, month_range


MAX_EVIDENCE = 2 * 1024 * 1024


SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_allowance (
 id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employee(id),
 day TEXT NOT NULL, kind TEXT NOT NULL, minutes INTEGER, reason TEXT NOT NULL,
 actor TEXT NOT NULL REFERENCES account(username), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 void_actor TEXT REFERENCES account(username), void_reason TEXT, void_at TEXT,
 CHECK ((kind='day' AND minutes IS NULL) OR
        (kind='minutes' AND minutes IS NOT NULL AND minutes BETWEEN 1 AND 1440)),
 CHECK ((void_at IS NULL AND void_actor IS NULL AND void_reason IS NULL) OR
        (void_at IS NOT NULL AND void_actor IS NOT NULL AND void_reason IS NOT NULL)));
CREATE UNIQUE INDEX IF NOT EXISTS daily_allowance_active ON daily_allowance(employee_id,day) WHERE void_at IS NULL;
CREATE INDEX IF NOT EXISTS daily_allowance_history ON daily_allowance(employee_id,day,id);
CREATE TABLE IF NOT EXISTS allowance_evidence (
 allowance_id INTEGER PRIMARY KEY REFERENCES daily_allowance(id),
 filename TEXT NOT NULL, media_type TEXT NOT NULL CHECK(media_type IN ('application/pdf','image/png','image/jpeg')), sha256 TEXT NOT NULL,
 content BLOB NOT NULL CHECK(length(content) BETWEEN 1 AND 2097152));
CREATE TABLE IF NOT EXISTS allowance_evidence_access (
 id INTEGER PRIMARY KEY, allowance_id INTEGER NOT NULL REFERENCES allowance_evidence(allowance_id),
 actor TEXT NOT NULL REFERENCES account(username), downloaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS allowance_evidence_access_subject ON allowance_evidence_access(allowance_id,id);
"""


class Evidence(Input):
    filename: Annotated[str, StringConstraints(strip_whitespace=True,min_length=5,max_length=120)]
    content_b64: SecretStr


class Allowance(Input):
    day: date
    kind: Literal["day", "minutes"]
    minutes: int | None = Field(default=None,strict=True,ge=1,le=1440)
    reason: TEXT
    evidence: Evidence | None = None

    @model_validator(mode="after")
    def coherent(self):
        if (self.kind=="minutes") != (self.minutes is not None):
            raise ValueError("Informe minutos somente para abono parcial.")
        return self


class Void(Input):
    reason: TEXT


def evidence_record(evidence):
    if not evidence:
        return None
    name=evidence.filename
    encoded=evidence.content_b64.get_secret_value()
    if (not name.isprintable() or name[0]=="." or "/" in name or "\\" in name or
            len(encoded)>4*((MAX_EVIDENCE+2)//3)):
        raise HTTPException(422,"Nome inválido ou anexo acima de 2 MiB.")
    try:
        content=b64decode(encoded,validate=True)
    except (ValueError,Base64Error):
        raise HTTPException(422,"Conteúdo do anexo inválido.") from None
    if not 0<len(content)<=MAX_EVIDENCE:
        raise HTTPException(422,"O anexo deve ter entre 1 byte e 2 MiB.")
    suffix=name.rsplit(".",1)[-1].lower()
    if suffix=="pdf" and content.startswith(b"%PDF-") and content.rstrip().endswith(b"%%EOF"):
        kind="application/pdf"
    elif suffix=="png" and content.startswith(b"\x89PNG\r\n\x1a\n") and content.endswith(b"IEND\xaeB\x60\x82"):
        kind="image/png"
    elif suffix in ("jpg","jpeg") and content.startswith(b"\xff\xd8\xff") and content.endswith(b"\xff\xd9"):
        kind="image/jpeg"
    else:
        raise HTTPException(422,"Use PDF, PNG ou JPEG com extensão e conteúdo correspondentes.")
    return name,kind,sha256(content).hexdigest(),content


def active(db, eid, lo, hi):
    return {r["day"]:r for r in db.execute(
        "SELECT id,day,kind,minutes FROM daily_allowance WHERE employee_id=? AND day BETWEEN ? AND ? AND void_at IS NULL",
        (eid,lo,hi))}


def apply(result, allowance, *, blocked):
    applied=0
    if not blocked:
        deficit=max(0,-result["balance"])
        applied=deficit if allowance["kind"]=="day" else min(allowance["minutes"],deficit)
        balance=result["balance"]+applied
        result.update(balance=balance,extra=max(0,balance))
        if allowance["kind"]=="day" or applied and balance>=0:
            result.update(late=0,early=0)
    return {"id":allowance["id"],"kind":allowance["kind"],"requested_minutes":allowance["minutes"],
            "applied_minutes":applied,"accounted_worked":result["worked"]+applied,
            "state":"blocked" if blocked else "applied" if applied else "no_deficit"}


def require_open(db,eid,day):
    if db.execute("SELECT 1 FROM closing WHERE employee_id=? AND month=?",(eid,day[:7])).fetchone():
        raise HTTPException(409,"Competência fechada. Nenhum abono foi alterado.")


def mount(api,config,actor,scope,person):
    @api.get("/people/{employee_id}/allowances")
    def history(company_id:int,employee_id:int,month:MONTH,user=Depends(actor)):
        lo,hi=month_range(month)
        with connect(config.database) as db:
            db.execute("BEGIN")
            _,may_write=scope(db,user,company_id);person(db,company_id,employee_id)
            rows=list(db.execute("SELECT id,day,kind,minutes,reason,actor,created_at,void_actor,void_reason,void_at "
                                 "FROM daily_allowance WHERE employee_id=? AND day BETWEEN ? AND ? ORDER BY day DESC,id DESC",
                                 (employee_id,lo.isoformat(),hi.isoformat())))
            records=[dict(r) for r in rows]
            if may_write:
                length = "COALESCE(e.object_size,length(e.content))" if hasattr(db, "objects") else "length(e.content)"
                files={r["allowance_id"]:{"filename":r["filename"],"media_type":r["media_type"],"sha256":r["sha256"],"bytes":r["size"]}
                    for r in db.execute(f"""SELECT e.allowance_id,e.filename,e.media_type,e.sha256,{length} AS size
                    FROM allowance_evidence e JOIN daily_allowance a ON a.id=e.allowance_id
                    WHERE a.employee_id=? AND a.day BETWEEN ? AND ?""",(employee_id,lo.isoformat(),hi.isoformat()))}
                for record in records:
                    if record["id"] in files:
                        record["evidence"]=files[record["id"]]
            closed=db.execute("SELECT 1 FROM closing WHERE employee_id=? AND month=?",(employee_id,month)).fetchone()
            return {"allowances":records,"closed":bool(closed),
                    "can_write":op.choices(db,user,company_id,may_write)[op.TREAT]}

    @api.post("/people/{employee_id}/allowances",status_code=201)
    def add(company_id:int,employee_id:int,data:Allowance,user=Depends(actor)):
        day=data.day.isoformat()
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            scope(db,user,company_id,True);e=person(db,company_id,employee_id)
            op.require(db,user,company_id,op.TREAT)
            if day<e["admitted"] or e["dismissed"] and day>e["dismissed"]:
                raise HTTPException(422,"Data fora do vínculo.")
            require_open(db,employee_id,day)
            if db.execute("SELECT 1 FROM absence WHERE employee_id=? AND ? BETWEEN start AND \"end\"",
                          (employee_id,day)).fetchone():
                raise HTTPException(409,"Já existe ausência ou férias nesta data.")
            if db.execute("SELECT 1 FROM daily_allowance WHERE employee_id=? AND day=? AND void_at IS NULL",
                          (employee_id,day)).fetchone():
                raise HTTPException(409,"Já existe abono ativo no dia. Anule o lançamento incorreto antes de refazer.")
            attachment=evidence_record(data.evidence)
            rec=db.execute("INSERT INTO daily_allowance(employee_id,day,kind,minutes,reason,actor) VALUES (?,?,?,?,?,?)",
                            (employee_id,day,data.kind,data.minutes,data.reason,user["username"]))
            if attachment:
                objects = getattr(db, "objects", None)
                if objects:
                    filename,media_type,digest,raw = attachment
                    key = objects.put(company_id, "allowance", digest, raw)
                    db.execute("""INSERT INTO allowance_evidence(allowance_id,filename,media_type,sha256,object_key,object_size)
                                  VALUES (?,?,?,?,?,?)""", (rec.lastrowid,filename,media_type,digest,key,len(raw)))
                else:
                    db.execute("INSERT INTO allowance_evidence(allowance_id,filename,media_type,sha256,content) VALUES (?,?,?,?,?)",
                               (rec.lastrowid,*attachment))
            return {"id":rec.lastrowid}

    @api.get("/people/{employee_id}/allowances/{allowance_id}/evidence")
    def download_evidence(company_id:int,employee_id:int,allowance_id:int,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            scope(db,user,company_id,True);person(db,company_id,employee_id)
            metadata = ",e.object_key,e.object_size" if hasattr(db, "objects") else ""
            row=db.execute(f"""SELECT e.filename,e.media_type,e.sha256,e.content{metadata} FROM allowance_evidence e
                JOIN daily_allowance a ON a.id=e.allowance_id WHERE a.employee_id=? AND a.id=?""",(employee_id,allowance_id)).fetchone()
            if not row:
                raise HTTPException(404,"Anexo indisponível.")
            raw = read_file(db, row, company_id, "allowance", "content")
            db.execute("INSERT INTO allowance_evidence_access(allowance_id,actor) VALUES (?,?)",
                       (allowance_id,user["username"]))
            ext={"application/pdf":"pdf","image/png":"png","image/jpeg":"jpg"}[row["media_type"]]
            return Response(raw,media_type="application/octet-stream",headers={
                "Content-Disposition":f"attachment; filename=\"abono-{allowance_id}.{ext}\"; filename*=UTF-8''{quote(row['filename'],safe='')}",
                "X-Content-SHA256":row["sha256"],
                "Content-Security-Policy":"default-src 'none'; sandbox",
                "Cache-Control":"no-store",
            })

    @api.post("/people/{employee_id}/allowances/{allowance_id}/void")
    def void(company_id:int,employee_id:int,allowance_id:int,data:Void,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            scope(db,user,company_id,True);person(db,company_id,employee_id)
            op.require(db,user,company_id,op.TREAT)
            row=db.execute("SELECT day,void_at FROM daily_allowance WHERE employee_id=? AND id=?",
                           (employee_id,allowance_id)).fetchone()
            if not row:
                raise HTTPException(404,"Abono indisponível.")
            require_open(db,employee_id,row["day"])
            if row["void_at"]:
                raise HTTPException(409,"Abono já anulado.")
            db.execute("UPDATE daily_allowance SET void_at=CURRENT_TIMESTAMP,void_actor=?,void_reason=? WHERE id=?",
                       (user["username"],data.reason,allowance_id))
            return {"id":allowance_id}
