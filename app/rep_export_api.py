from fastapi import Depends, HTTPException, Response

from . import rep_export as rep
from .db import connect


def mount(api, config, actor, scope, person):
    @api.get("/rep-export")
    def overview(company_id: int, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            company,_=scope(db,user,company_id,True)
            profile=db.execute("SELECT document,city,state FROM rep_company WHERE company_id=?", (company_id,)).fetchone()
            roster=db.execute("""SELECT e.id,e.name,e.admitted,e.dismissed,COALESCE(p.included,0) AS included,
                COALESCE(length(p.cpf)>0 AND length(p.registration)>0,0) AS configured,
                COALESCE(length(p.pis)>0,0) AS has_pis
                FROM employee e LEFT JOIN rep_employee p ON e.id=p.employee_id
                WHERE e.company_id=? ORDER BY e.name,e.id""",(company_id,))
            log=db.execute("""SELECT id,actor,brand,kind,reference_day,total,created_at FROM rep_export_log
                WHERE company_id=? ORDER BY id DESC LIMIT 20""",(company_id,))
            return {"company_name":company["name"],"profile":dict(profile) if profile else None,
                    "employees":[dict(r) for r in roster],"history":[dict(r) for r in log]}

    @api.put("/rep-export/company")
    def set_company(company_id: int, data: rep.CompanyProfile, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            scope(db,user,company_id,True)
            db.execute("""INSERT INTO rep_company(company_id,document,city,state,actor) VALUES (?,?,?,?,?)
               ON CONFLICT(company_id) DO UPDATE SET document=excluded.document,city=excluded.city,state=excluded.state,
               actor=excluded.actor,updated_at=CURRENT_TIMESTAMP""",(company_id,data.document,data.city,data.state,user["username"]))
            return {"saved": True}

    @api.get("/rep-export/employees/{employee_id}")
    def employee(company_id: int, employee_id: int, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            scope(db,user,company_id,True)
            person(db,company_id,employee_id)
            row=db.execute("SELECT cpf,pis,registration,included FROM rep_employee WHERE employee_id=?",(employee_id,)).fetchone()
            return dict(row,included=bool(row["included"])) if row else rep.EMPTY

    @api.put("/rep-export/employees/{employee_id}")
    def set_employee(company_id: int, employee_id: int, data: rep.EmployeeProfile, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            scope(db,user,company_id,True)
            person(db,company_id,employee_id)
            db.execute("""INSERT INTO rep_employee(employee_id,cpf,pis,registration,included,actor) VALUES (?,?,?,?,?,?)
                ON CONFLICT(employee_id) DO UPDATE SET cpf=excluded.cpf,pis=excluded.pis,registration=excluded.registration,
                included=excluded.included,actor=excluded.actor,updated_at=CURRENT_TIMESTAMP""",
                (employee_id,data.cpf,data.pis,data.registration,data.included,user["username"]))
            return {"saved": True}

    @api.post("/rep-export/{brand}/{kind}")
    def download(company_id: int, brand: rep.Brand, kind: rep.Kind, data: rep.Export, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            company,_=scope(db,user,company_id,True)
            ref=data.reference_day.isoformat() if data.reference_day else None
            try:
                if kind=="company":
                    record=db.execute("SELECT document,city,state FROM rep_company WHERE company_id=?",(company_id,)).fetchone()
                    if not record:
                        raise HTTPException(409,"Cadastre documento, cidade e UF antes de exportar a empresa")
                    content=rep.company_txt(brand,company_id,company["name"],record)
                    total=1
                    ref=None
                else:
                    if not ref:
                        raise HTTPException(422,"Informe a data de referência dos vínculos")
                    rows=db.execute("""SELECT e.id,e.name,p.registration,p.cpf,p.pis FROM employee e
                        JOIN rep_employee p ON p.employee_id=e.id
                        WHERE e.company_id=? AND p.included=1 AND e.admitted<=? AND (e.dismissed IS NULL OR e.dismissed>=?)
                        ORDER BY e.name,e.id""",(company_id,ref,ref)).fetchall()
                    if not rows:
                        raise HTTPException(409,"Nenhum colaborador marcado para REP com vínculo ativo na data")
                    content=rep.employees_txt(brand,company_id,company["name"],rows)
                    total=len(rows)
            except ValueError as e:
                raise HTTPException(422,str(e)) from None
            db.execute("""INSERT INTO rep_export_log(company_id,actor,brand,kind,reference_day,total) VALUES (?,?,?,?,?,?)""",
                (company_id,user["username"],brand,kind,ref,total))
            return Response(content,media_type="text/plain; charset=utf-8",headers={
                "Content-Disposition": f'attachment; filename="{rep.file_name(brand,kind,company_id)}"',
                "X-Record-Count": str(total),
                "Cache-Control": "no-store",
            })
