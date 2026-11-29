"""Endpoints de organização sem aceitar empresa/escopo pelo corpo."""
import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException

from .db import connect
from .establishments import authorize_company
from .organization import Assign, CatalogChange, CatalogItem, ContextHoliday, HolidayChange, LINKS
from .timecard import MONTH, month_range


def organization_router(config, actor, _authorize=None):
    api = APIRouter(prefix="/api/v1")
    base = "/companies/{company_id}/organization"

    def company(db, user, company_id, write=False):
        can_write = authorize_company(db,user,company_id,write)
        if not db.execute("SELECT 1 FROM company WHERE id=?", (company_id,)).fetchone():
            raise HTTPException(404, "Empresa indisponível")
        return can_write

    def master(user):
        if not user["administrator"]:
            raise HTTPException(404, "Recurso indisponível")

    def employee(db, company_id, employee_id):
        row = db.execute("SELECT admitted,dismissed FROM employee WHERE company_id=? AND id=?",
                         (company_id,employee_id)).fetchone()
        if not row:
            raise HTTPException(404, "Colaborador indisponível")
        return row

    def catalog(db, company_id, item_id, kind=None):
        r = db.execute("SELECT id,kind,name,active FROM org_catalog WHERE company_id=? AND id=?",
                       (company_id,item_id)).fetchone()
        if not r or kind and (r["kind"] != kind or not r["active"]):
            raise HTTPException(404, "Cadastro de organização indisponível")
        return dict(r)

    def audit(db, company_id, action, id_, user, before, after):
        db.execute("""INSERT INTO org_history(company_id,action,entity_id,actor,before,after) VALUES(?,?,?,?,?,?)""",
                   (company_id,action,id_,user["username"],json.dumps(before,ensure_ascii=False) if before else None,
                    json.dumps(after,ensure_ascii=False)))

    def rows(db, sql, params):
        return [dict(row) for row in db.execute(sql, params)]

    @api.get(base)
    def organization(company_id:int,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            write = company(db,user,company_id)
            return {"can_write": write, "whole_company":True, "can_write_global": bool(user["administrator"]),
                    "catalog": rows(db,"SELECT id,kind,name,active FROM org_catalog WHERE company_id=? ORDER BY kind,name,id",(company_id,))}

    @api.post(base+"/catalog",status_code=201)
    def create_catalog(company_id:int,data:CatalogItem,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            company(db,user,company_id,True)
            try:
                id_ = db.execute("INSERT INTO org_catalog(company_id,kind,name,actor) VALUES(?,?,?,?)",
                                 (company_id,data.kind,data.name,user["username"])).lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409,"Já existe cadastro com esse nome neste tipo.")
            result = catalog(db,company_id,id_)
            audit(db,company_id,"catalog_create",id_,user,None,result)
            return result

    @api.patch(base+"/catalog/{item_id}")
    def update_catalog(company_id:int,item_id:int,data:CatalogChange,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            company(db,user,company_id,True)
            prior = catalog(db,company_id,item_id)
            try:
                db.execute("UPDATE org_catalog SET name=?,active=? WHERE company_id=? AND id=?",
                           (data.name,data.active,company_id,item_id))
            except sqlite3.IntegrityError:
                raise HTTPException(409,"Já existe cadastro com esse nome neste tipo.")
            result = catalog(db,company_id,item_id)
            if result != prior:
                audit(db,company_id,"catalog_update",item_id,user,prior,result)
            return result

    @api.get(base+"/people/{employee_id}/assignments")
    def assignments(company_id:int,employee_id:int,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            company(db,user,company_id)
            employee(db,company_id,employee_id)
            return rows(db,"""SELECT id,effective,department_id,function_id,cost_center_id,actor,created_at
                FROM org_assignment WHERE company_id=? AND employee_id=? ORDER BY effective DESC""",(company_id,employee_id))

    @api.post(base+"/people/{employee_id}/assignments",status_code=201)
    def create_assignment(company_id:int,employee_id:int,data:Assign,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            company(db,user,company_id,True)
            subject = employee(db,company_id,employee_id)
            day = data.effective.isoformat()
            if day < subject["admitted"] or subject["dismissed"] and day > subject["dismissed"]:
                raise HTTPException(422, "A vigência deve estar dentro do vínculo.")
            for attr, kind in LINKS.items():
                if id_ := getattr(data,attr):
                    catalog(db,company_id,id_,kind)
            try:
                id_ = db.execute("""INSERT INTO org_assignment(company_id,employee_id,effective,department_id,function_id,cost_center_id,actor)
                   VALUES(?,?,?,?,?,?,?)""",(company_id,employee_id,day,data.department_id,data.function_id,data.cost_center_id,user["username"])).lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409,"Já existe lotação com essa vigência.")
            result = data.model_dump(mode="json") | {"id":id_}
            audit(db,company_id,"assign",id_,user,None,result | {"employee_id":employee_id})
            return result

    def save_holiday(db, company_id, user, data):
        if data.department_id:
            catalog(db,company_id,data.department_id,"department")
        try:
            id_ = db.execute("INSERT INTO org_holiday(company_id,day,name,scope,department_id,actor) VALUES(?,?,?,?,?,?)",
                             (company_id,data.day.isoformat(),data.name,data.scope,data.department_id,user["username"])).lastrowid
        except sqlite3.IntegrityError:
            raise HTTPException(409,"Já existe feriado com esse nome, data e alvo.")
        result = data.model_dump(mode="json") | {"id":id_,"active":True}
        audit(db,company_id,"holiday_create",id_,user,None,result)
        return result

    @api.get(base+"/holidays")
    def holiday_list(company_id:int, month:MONTH, user=Depends(actor)):
        lo, hi = [d.isoformat() for d in month_range(month)]
        with connect(config.database) as db:
            db.execute("BEGIN")
            company(db,user,company_id)
            newer = rows(db,"""SELECT id,day,name,scope,department_id,active FROM org_holiday
              WHERE (company_id=? OR company_id IS NULL) AND day BETWEEN ? AND ?""",(company_id,lo,hi))
            legacy = rows(db,"""SELECT id,day,name,'company' AS scope,NULL AS department_id,1 AS active
              FROM holiday WHERE company_id=? AND day BETWEEN ? AND ?""",(company_id,lo,hi))
            return sorted([r | {"legacy": True} for r in legacy] + newer, key=lambda r:(r["day"],r["id"]))

    @api.post(base+"/holidays",status_code=201)
    def create_holiday(company_id:int, data:ContextHoliday, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            company(db,user,company_id,True)
            if data.scope == "global":
                raise HTTPException(422,"Feriado global exige rota dedicada ao administrador.")
            return save_holiday(db,company_id,user,data)

    @api.post("/organization/global-holidays",status_code=201)
    def create_global(data:ContextHoliday,user=Depends(actor)):
        master(user)
        if data.scope != "global":
            raise HTTPException(422,"Somente feriado global nesta rota.")
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            return save_holiday(db,None,user,data)

    def set_holiday(db, company_id, holiday_id, active, user):
        before = db.execute("""SELECT id,day,name,scope,department_id,active FROM org_holiday WHERE (company_id = ? OR (company_id IS NULL AND CAST(? AS BIGINT) IS NULL)) AND id=?""",
                            (company_id,company_id,holiday_id)).fetchone()
        if not before:
            raise HTTPException(404,"Feriado indisponível.")
        after = dict(before) | {"active":active}
        if bool(before["active"]) != active:
            db.execute("UPDATE org_holiday SET active=? WHERE (company_id = ? OR (company_id IS NULL AND CAST(? AS BIGINT) IS NULL)) AND id=?",(active,company_id,company_id,holiday_id))
            audit(db,company_id,"holiday_status",holiday_id,user,dict(before),after)
        return after

    @api.patch(base+"/holidays/{holiday_id}")
    def update_holiday(company_id:int, holiday_id:int, data:HolidayChange, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            company(db,user,company_id,True)
            return set_holiday(db,company_id,holiday_id,data.active,user)

    @api.patch("/organization/global-holidays/{holiday_id}")
    def update_global(holiday_id:int,data:HolidayChange,user=Depends(actor)):
        master(user)
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            return set_holiday(db,None,holiday_id,data.active,user)

    return api
