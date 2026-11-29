"""Bounded, explicit multi-employee closing with one transaction."""
from hashlib import sha256
import json
from typing import Annotated

from fastapi import Depends, HTTPException
from pydantic import Field, StringConstraints, model_validator

from . import operational_permissions as op
from .db import connect
from .timebank import today
from .timecard import Input, MONTH, card, month_range

ID = Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]
DIGEST = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class Batch(Input):
    month: MONTH
    employees: list[ID] = Field(min_length=1, max_length=25)

    @model_validator(mode="after")
    def unique(self):
        if len(self.employees) != len(set(self.employees)):
            raise ValueError("Não repita o colaborador no mesmo lote.")
        return self


class Confirm(Batch):
    expected_hash: DIGEST


def preview(db, company, data):
    ids = sorted(data.employees)
    people = db.execute(
        f"SELECT * FROM employee WHERE company_id=? AND id IN ({','.join('?' * len(ids))}) ORDER BY id",
        (company["id"], *ids),
    ).fetchall()
    if len(people) != len(ids):
        raise HTTPException(404, "Seleção de colaboradores indisponível para esta empresa.")
    # Use the least advanced civil date among the company's devices.
    finished = month_range(data.month)[1] < today(db, company["id"])
    rows, snapshots, basis = [], {}, []
    for e in people:
        state, serial, digest = card(db, company, e, data.month)
        prior = db.execute("SELECT id,sha256,snapshot FROM closing WHERE employee_id=? AND month=?",
                           (e["id"], data.month)).fetchone()
        prior_status = None
        if prior and sha256(prior["snapshot"].encode()).hexdigest() != prior["sha256"]:
            prior_status = "integridade"
        elif prior and prior["sha256"] != digest:
            prior_status = "divergente"
        if prior_status:
            status = prior_status
        elif not finished:
            status = "em_andamento"
        elif prior:
            status = "fechado"
        elif not state["days"]:
            status = "sem_dados"
        elif state["issues"]:
            status = "pendencias"
        else:
            status = "pronto"
            snapshots[e["id"]] = (serial, digest)
        rows.append(dict(employee_id=e["id"], employee=e["name"], status=status,
                         issues=len(state["issues"]), totals=state["totals"],
                         closing_id=prior["id"] if prior else None))
        # Recording the same immutable document must not change the replay key.
        basis.append((e["id"], digest, prior_status))
    digest = sha256(json.dumps([company["id"], data.month, finished, basis],
                               separators=(",",":")).encode()).hexdigest()
    return dict(month=data.month, company=company["name"], rows=rows,
                expected_hash=digest, can_close=all(r["status"] in ("pronto","fechado") for r in rows)),snapshots


def mount(api, config, actor, scope):
    @api.post("/closing-batches/preview")
    def inspect(company_id:int,data:Batch,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            company, may_write=scope(db,user,company_id)
            response,_=preview(db,company,data)
            return dict(response,may_write=op.choices(db,user,company_id,may_write)[op.CLOSE])

    @api.post("/closing-batches")
    def commit(company_id:int,data:Confirm,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            company,_=scope(db,user,company_id,True)
            op.require(db,user,company_id,op.CLOSE)
            response,snapshots=preview(db,company,data)
            if response["expected_hash"]!=data.expected_hash:
                raise HTTPException(409,"A conferência mudou. Atualize a prévia do lote.")
            if not response["can_close"]:
                raise HTTPException(409,"Lote bloqueado: confira as pendências e a competência. Nada foi fechado.")
            for row in response["rows"]:
                eid=row["employee_id"]
                if eid not in snapshots:
                    continue
                serial, digest = snapshots[eid]
                saved=db.execute("""INSERT INTO closing(employee_id,month,snapshot,sha256,actor)
                  VALUES(?,?,?,?,?)""",(eid,data.month,serial,digest,user["username"]))
                row.update(closing_id=saved.lastrowid,status="fechado")
            return dict(response,created=len(snapshots))
