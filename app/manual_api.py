from datetime import date
from typing import Annotated

from fastapi import Depends, Query

from . import manual
from . import operational_permissions as op
from .db import connect
from .timecard import MONTH


def mount(api, config, actor, scope, person):
    @api.get("/people/{employee_id}/punch-amendments")
    def get(company_id:int, employee_id:int, month:MONTH, day:date|None=None,
            before:Annotated[int|None,Query(gt=0,le=9223372036854775807)]=None, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            _,base_write=scope(db,user,company_id)
            employee=person(db,company_id,employee_id)
            return dict(manual.inspect(db,company_id,employee,month,day,before),
                        can_write=op.choices(db,user,company_id,base_write)[op.TREAT])

    @api.post("/people/{employee_id}/punch-amendments")
    def apply(company_id:int, employee_id:int, data:manual.Batch, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            scope(db,user,company_id,True)
            op.require(db,user,company_id,op.TREAT)
            employee=person(db,company_id,employee_id)
            return manual.apply(db,company_id,employee,data,user["username"])
