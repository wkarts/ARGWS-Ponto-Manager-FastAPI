"""Transação de conciliação automática para seleção explícita de vínculos."""
from datetime import date
import json
from uuid import UUID

from fastapi import Depends, HTTPException
from pydantic import Field, model_validator

from . import timebank
from .close_batch import ID
from .db import connect
from .timecard import Input, MONTH, month_range

SCHEMA = """
CREATE TABLE IF NOT EXISTS timebank_batch_receipt (
 company_id INTEGER NOT NULL REFERENCES company(id), request_id TEXT NOT NULL,
 fingerprint TEXT NOT NULL, actor TEXT NOT NULL REFERENCES account(username),
 response TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(company_id, request_id)
);
"""


class Selection(Input):
    month: MONTH
    start: date
    end: date
    employees: list[ID] = Field(min_length=1,max_length=10)

    @model_validator(mode="after")
    def bounds(self):
        lo, hi = month_range(self.month)
        if not lo <= self.start <= self.end <= hi:
            raise ValueError("O recorte deve estar inteiramente na competência.")
        if len(set(self.employees))!=len(self.employees):
            raise ValueError("Não repita o colaborador no mesmo lote.")
        return self


class Confirm(Selection):
    expected_hash: timebank.DIGEST
    reason: timebank.REASON
    replace: bool = False
    request_id: UUID


def preflight(db,company,data):
    ids=sorted(data.employees)
    people=db.execute("SELECT * FROM employee WHERE company_id=? AND id IN ("+
                      ",".join("?" for _ in ids)+") ORDER BY id",(company["id"],*ids)).fetchall()
    if len(people)!=len(ids):
        raise HTTPException(404,"Seleção indisponível nesta empresa.")
    cards=[]; wire=[]; fingerprint=[]
    for e in people:
        view,existing,desired=timebank.view(db,company,e,data.month,data.start,data.end)
        change=sum(existing.get(day)!=desired.get(day) for day in existing.keys()|desired.keys())
        blocked=view["blocked_reason"]
        scope=company["id"],e["id"]
        last=db.execute("SELECT MAX(day) FROM timebank_compensation WHERE company_id=? AND employee_id=?",
                        scope).fetchone()[0]
        through=max(data.end.isoformat(),last) if last else data.end.isoformat()
        _,conflicts,ledger=timebank._ledger_state(db,scope,through,digest=True) if last else (0,[],None)
        if conflicts or view["carry"]["compensation_conflicts"]:
            blocked=blocked or "Existe compensação sem lastro. Confira o extrato individual."
        replace=any(desired.get(day)!=row for day,row in existing.items())
        row={"employee_id":e["id"],"employee":e["name"],
             "status":"blocked" if blocked else "update" if change else "current",
             "blocked_reason":blocked,"changed_days":change,"requires_replace":replace,
             "before":view["totals"]["automatic"],"planned":timebank._totals(desired.values()),
             "candidate_days":len(view["candidate"])}
        cards.append((e,view,through,bool(last)));wire.append(row)
        fingerprint.append([row,view["expected_hash"],view["carry"],view["totals"],ledger])
    key=timebank._hash([company["id"],data.month,data.start.isoformat(),data.end.isoformat(),fingerprint])
    return {"company":company["name"],"month":data.month,"start":data.start.isoformat(),
            "end":data.end.isoformat(),"rows":wire,"expected_hash":key,
            "can_apply":not any(r["blocked_reason"] for r in wire),
            "requires_replace":any(r["requires_replace"] for r in wire)},cards


def apply(db,company,data,actor):
    key=str(data.request_id)
    value=data.model_dump(mode="json",exclude={"request_id"})
    value["employees"].sort()
    fingerprint=timebank._hash(value)
    prior=db.execute("SELECT * FROM timebank_batch_receipt WHERE company_id=? AND request_id=?",
                     (company["id"],key)).fetchone()
    if prior:
        if prior["actor"]!=actor or prior["fingerprint"]!=fingerprint:
            raise HTTPException(409,"Identificador usado para outro lote.")
        return json.loads(prior["response"])
    plan,cards=preflight(db,company,data)
    if plan["expected_hash"]!=data.expected_hash:
        raise HTTPException(409,"O lote mudou. Atualize a prévia.")
    if not plan["can_apply"]:
        raise HTTPException(409,"Lote com pendências. Nenhum vínculo foi conciliado.")
    if plan["requires_replace"] and not data.replace:
        raise HTTPException(409,"Confirme explicitamente a substituição dos automáticos divergentes.")
    successes=[]
    for employee,view,through,has_compensation in cards:
        individual=timebank.Reconcile(month=data.month,start=data.start,end=data.end,
                                      expected_hash=view["expected_hash"],replace=data.replace,reason=data.reason)
        result=timebank.reconcile(db,company,employee,individual,actor)
        if has_compensation and timebank._compensation_conflicts(db,(company["id"],employee["id"]),through):
            raise HTTPException(409,"O lote tiraria o lastro de uma compensação. Nada foi gravado.")
        successes.append({"employee_id":employee["id"],"changed_days":result["changed"],
                          "automatic":result["totals"]["automatic"]})
    response={"request_id":key,"company":company["name"],"rows":successes,
              "changed_days":sum(r["changed_days"] for r in successes),
              "changed_employees":sum(bool(r["changed_days"]) for r in successes)}
    db.execute("INSERT INTO timebank_batch_receipt(company_id,request_id,fingerprint,actor,response) VALUES(?,?,?,?,?)",
               (company["id"],key,fingerprint,actor,timebank._json(response)))
    return response


def mount(api,config,actor,scope):
    @api.post("/time-bank-batches/preview")
    def inspect(company_id:int,data:Selection,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            company,may_write=scope(db,user,company_id)
            return dict(preflight(db,company,data)[0],may_write=may_write)

    @api.post("/time-bank-batches")
    def commit(company_id:int,data:Confirm,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            company,_=scope(db,user,company_id,True)
            return apply(db,company,data,user["username"])
