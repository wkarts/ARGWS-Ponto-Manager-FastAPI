"""Reasoned one-day allowances. An allowance is never a punch or worked time."""
from datetime import date
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import Field, model_validator

from .db import connect
from .timecard import Input, MONTH, TEXT, month_range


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
"""


class Allowance(Input):
    day: date
    kind: Literal["day", "minutes"]
    minutes: int | None = Field(default=None,strict=True,ge=1,le=1440)
    reason: TEXT

    @model_validator(mode="after")
    def coherent(self):
        if (self.kind=="minutes") != (self.minutes is not None):
            raise ValueError("Informe minutos somente para abono parcial.")
        return self


class Void(Input):
    reason: TEXT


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
            scope(db,user,company_id);person(db,company_id,employee_id)
            rows=db.execute("SELECT id,day,kind,minutes,reason,actor,created_at,void_actor,void_reason,void_at "
                            "FROM daily_allowance WHERE employee_id=? AND day BETWEEN ? AND ? ORDER BY day DESC,id DESC",
                            (employee_id,lo.isoformat(),hi.isoformat()))
            closed=db.execute("SELECT 1 FROM closing WHERE employee_id=? AND month=?",(employee_id,month)).fetchone()
            return {"allowances":[dict(r) for r in rows],"closed":bool(closed)}

    @api.post("/people/{employee_id}/allowances",status_code=201)
    def add(company_id:int,employee_id:int,data:Allowance,user=Depends(actor)):
        day=data.day.isoformat()
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            scope(db,user,company_id,True);e=person(db,company_id,employee_id)
            if day<e["admitted"] or e["dismissed"] and day>e["dismissed"]:
                raise HTTPException(422,"Data fora do vínculo.")
            require_open(db,employee_id,day)
            if db.execute("SELECT 1 FROM absence WHERE employee_id=? AND ? BETWEEN start AND end",
                          (employee_id,day)).fetchone():
                raise HTTPException(409,"Já existe ausência ou férias nesta data.")
            if db.execute("SELECT 1 FROM daily_allowance WHERE employee_id=? AND day=? AND void_at IS NULL",
                          (employee_id,day)).fetchone():
                raise HTTPException(409,"Já existe abono ativo no dia. Anule o lançamento incorreto antes de refazer.")
            rec=db.execute("INSERT INTO daily_allowance(employee_id,day,kind,minutes,reason,actor) VALUES (?,?,?,?,?,?)",
                            (employee_id,day,data.kind,data.minutes,data.reason,user["username"]))
            return {"id":rec.lastrowid}

    @api.post("/people/{employee_id}/allowances/{allowance_id}/void")
    def void(company_id:int,employee_id:int,allowance_id:int,data:Void,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            scope(db,user,company_id,True);person(db,company_id,employee_id)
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
