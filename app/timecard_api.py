import csv
import io
import json
import sqlite3
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Response

from . import timebank, operational_permissions as op
from .db import connect
from .establishments import authorize_company
from .timecard import Absence, Closing, Employee, Holiday, MONTH, Schedule, card, display_punch


def router(config, actor, _authorize=None):
    api = APIRouter(prefix="/api/v1/companies/{company_id}")

    def scope(db, user, cid, write=False):
        # Employee, REP, payroll-related records and reports are company-scoped, not device-scoped.
        may_write=authorize_company(db, user, cid, write)
        c=db.execute("SELECT * FROM company WHERE id=?", (cid,)).fetchone()
        if not c:
            raise HTTPException(404,"Empresa indisponível")
        return c,may_write

    def person(db,cid,eid):
        r=db.execute("SELECT * FROM employee WHERE company_id=? AND id=?", (cid,eid)).fetchone()
        if not r:
            raise HTTPException(404,"Colaborador indisponível")
        return r

    @api.get("/people")
    def people(company_id:int,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            _,may_write=scope(db,user,company_id)
            return {"can_write":may_write,"operational_permissions":op.choices(db,user,company_id,may_write),
                    "whole_company":True,"people":[dict(r) for r in db.execute("SELECT id,name,identifier,admitted,dismissed FROM employee WHERE company_id=? ORDER BY name,id",(company_id,))]}

    @api.post("/people",status_code=201)
    def add_person(company_id:int,data:Employee,user=Depends(actor)):
        with connect(config.database) as db:
            scope(db,user,company_id,True)
            try:
                id_=db.execute("INSERT INTO employee(company_id,name,identifier,admitted,dismissed) VALUES (?,?,?,?,?)",
                    (company_id,data.name,data.identifier,data.admitted.isoformat(),data.dismissed.isoformat() if data.dismissed else None)).lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409,"Identificador já cadastrado nesta empresa")
            return {"id":id_}

    @api.post("/people/{employee_id}/schedules",status_code=201)
    def add_schedule(company_id:int,employee_id:int,data:Schedule,user=Depends(actor)):
        with connect(config.database) as db:
            scope(db,user,company_id,True); person(db,company_id,employee_id)
            try:
                rec=db.execute("INSERT INTO fixed_schedule(employee_id,effective,name,days,tolerance_in,tolerance_out,actor) VALUES (?,?,?,?,?,?,?)",
                   (employee_id,data.effective.isoformat(),data.name,json.dumps([d.model_dump() for d in data.days]),data.tolerance_in,data.tolerance_out,user["username"])).lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409,"Já existe jornada com essa vigência")
            return {"id":rec}

    @api.post("/holidays",status_code=201)
    def add_holiday(company_id:int,data:Holiday,user=Depends(actor)):
        with connect(config.database) as db:
            scope(db,user,company_id,True)
            try:
                rec=db.execute("INSERT INTO holiday(company_id,day,name,actor) VALUES (?,?,?,?)",
                    (company_id,data.day.isoformat(),data.name,user["username"])).lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409,"Já existe feriado nessa data")
            return {"id":rec}

    @api.post("/people/{employee_id}/absences",status_code=201)
    def add_absence(company_id:int,employee_id:int,data:Absence,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            scope(db,user,company_id,True); person(db,company_id,employee_id)
            op.require(db,user,company_id,op.TREAT)
            if db.execute("SELECT 1 FROM absence WHERE employee_id=? AND start<=? AND \"end\" >=?",(employee_id,data.end.isoformat(),data.start.isoformat())).fetchone():
                raise HTTPException(409,"Sobreposição de ocorrências: confira o período")
            rec=db.execute("INSERT INTO absence(employee_id,start,\"end\",kind,reason,actor) VALUES (?,?,?,?,?,?)",
                 (employee_id,data.start.isoformat(),data.end.isoformat(),data.kind,data.reason,user["username"])).lastrowid
            return {"id":rec}

    @api.get("/people/{employee_id}/card")
    def timecard(company_id:int,employee_id:int,month:MONTH,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            c,may_write=scope(db,user,company_id); e=person(db,company_id,employee_id)
            state,_,sha=card(db,c,e,month)
            saved=db.execute("SELECT id,sha256,actor,created_at FROM closing WHERE employee_id=? AND month=?",(employee_id,month)).fetchone()
            return {"card":state,"sha256":sha,"closing":dict(saved) if saved else None,
                    "can_close":op.choices(db,user,company_id,may_write)[op.CLOSE]}

    @api.post("/people/{employee_id}/close",status_code=201)
    def close(company_id:int,employee_id:int,data:Closing,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            c,_=scope(db,user,company_id,True)
            op.require(db,user,company_id,op.CLOSE)
            e=person(db,company_id,employee_id)
            state,serial,sha=card(db,c,e,data.month)
            if data.expected_hash!=sha:
                raise HTTPException(409,"O cartão mudou. Atualize a conferência.")
            if state["issues"] or not state["days"]:
                raise HTTPException(409,"Competência vazia ou com pendências. Confira antes de fechar.")
            prior=db.execute("SELECT id,sha256 FROM closing WHERE employee_id=? AND month=?",(employee_id,data.month)).fetchone()
            if prior:
                if prior["sha256"]==sha:
                    return dict(prior)
                raise HTTPException(409,"Existe fechamento anterior. O retrato original foi preservado.")
            rec=db.execute("INSERT INTO closing(employee_id,month,snapshot,sha256,actor) VALUES (?,?,?,?,?)",
                    (employee_id,data.month,serial,sha,user["username"])).lastrowid
            return {"id":rec,"sha256":sha}

    @api.get("/people/{employee_id}/closings/{closing_id}")
    def closed(company_id:int,employee_id:int,closing_id:int,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            scope(db,user,company_id); person(db,company_id,employee_id)
            r=db.execute("SELECT id,snapshot,sha256,created_at,actor FROM closing WHERE employee_id=? AND id=?",(employee_id,closing_id)).fetchone()
            if not r: raise HTTPException(404,"Fechamento indisponível")
            return {"id":r["id"],"sha256":r["sha256"],"created_at":r["created_at"],"actor":r["actor"],"card":json.loads(r["snapshot"])}

    @api.get("/people/{employee_id}/closings/{closing_id}/csv")
    def closed_csv(company_id:int,employee_id:int,closing_id:int,user=Depends(actor)):
        saved=closed(company_id,employee_id,closing_id,user)
        stream=io.StringIO(newline=""); out=csv.writer(stream,delimiter=";")
        allowance_column=any("allowance" in row for row in saved["card"]["days"])
        headline=["Data","Marcações","Previsto (min)","Trabalhado (min)","Saldo (min)","Extra (min)","Atraso (min)","Saída antecipada (min)"]
        out.writerow([*headline,"Abonado (min)"] if allowance_column else headline)
        for d in saved["card"]["days"]:
            values=[d["day"]," / ".join(display_punch(p) for p in d["punches"]),*(d[k] for k in ("expected","worked","balance","extra","late","early"))]
            out.writerow([*values,d.get("allowance",{}).get("applied_minutes",0)] if allowance_column else values)
        return Response(stream.getvalue().encode("utf-8-sig"),media_type="text/csv",
                  headers={"Content-Disposition":f'attachment; filename="cartao-conferencia-{closing_id}.csv"'})
    @api.get("/people/{employee_id}/time-bank")
    def bank(company_id:int,employee_id:int,month:MONTH,start:date|None=None,end:date|None=None,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            c,_=scope(db,user,company_id); e=person(db,company_id,employee_id)
            return timebank.view(db,c,e,month,start,end)[0]

    @api.post("/people/{employee_id}/time-bank/reconcile")
    def reconcile_bank(company_id:int,employee_id:int,data:timebank.Reconcile,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            c,_=scope(db,user,company_id,True); e=person(db,company_id,employee_id)
            return timebank.reconcile(db,c,e,data,user["username"])

    @api.post("/people/{employee_id}/time-bank/adjustments",status_code=201)
    def adjust_bank(company_id:int,employee_id:int,data:timebank.Adjustment,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            c,_=scope(db,user,company_id,True); e=person(db,company_id,employee_id)
            return timebank.adjust(db,c,e,data,user["username"])

    @api.get("/people/{employee_id}/time-bank/history")
    def bank_history(company_id:int,employee_id:int,month:MONTH,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            scope(db,user,company_id); person(db,company_id,employee_id)
            return timebank.history(db,company_id,employee_id,month)

    @api.get("/people/{employee_id}/time-bank/compensations")
    def preview_compensation(company_id:int,employee_id:int,day:date,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            c,_=scope(db,user,company_id); e=person(db,company_id,employee_id)
            return timebank.compensation_preview(db,c,e,day)

    @api.post("/people/{employee_id}/time-bank/compensations",status_code=201)
    def post_compensation(company_id:int,employee_id:int,data:timebank.Compensation,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            c,_=scope(db,user,company_id,True); e=person(db,company_id,employee_id)
            return timebank.compensate(db,c,e,data,user["username"])

    @api.post("/people/{employee_id}/time-bank/compensations/{compensation_id}/reverse",status_code=201)
    def reverse_compensation(company_id:int,employee_id:int,compensation_id:int,data:timebank.Reversal,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            c,_=scope(db,user,company_id,True); e=person(db,company_id,employee_id)
            return timebank.compensate(db,c,e,data,user["username"],compensation_id)

    from . import scheduling
    scheduling.mount(api,config,actor,scope,person)
    from . import manual_api
    manual_api.mount(api,config,actor,scope,person)
    from . import punch_grid
    punch_grid.mount(api,config,actor,scope,person)
    from . import rep_export_api
    rep_export_api.mount(api,config,actor,scope,person)
    from . import close_batch
    close_batch.mount(api,config,actor,scope)
    from . import reports
    reports.mount(api,config,actor,scope,person)
    from . import period_hours
    period_hours.mount(api,config,actor,scope,person)
    from . import bank_batch
    bank_batch.mount(api,config,actor,scope)
    from . import allowances
    allowances.mount(api,config,actor,scope,person)
    return api
