"""Company-scoped, read-only access to the imported desktop archive."""
import re
import sqlite3
from typing import Annotated

from fastapi import Depends, HTTPException, Path, Query, Response

from .db import connect
from .migration_closing import _digest, _json, authentic, has_archive
from .timecard import MONTH


Id=Annotated[int,Path(ge=1,le=9223372036854775807)]
Cursor=Annotated[int,Query(ge=0,le=9223372036854775807)]
Limit=Annotated[int,Query(ge=1,le=25)]
_HEX=re.compile(r"^[a-f0-9]{64}$")
QUERY="""SELECT a.*,e.name AS employee FROM legacy_closing_archive a JOIN employee e
    ON e.id=a.employee_id AND e.company_id=a.company_id WHERE a.company_id=? AND a.month=?"""
BAD="Arquivo histórico com divergência de integridade."


def _available(db):
    try:
        return has_archive(db)
    except (sqlite3.Error,ValueError):
        raise HTTPException(409,BAD) from None


def _file(name,raw,sha):
    return Response(raw,media_type="application/octet-stream",headers={
        "Content-Disposition":f'attachment; filename="{name}"',
        "X-Content-SHA256":sha,"Cache-Control":"no-store","X-Content-Type-Options":"nosniff",
    })


def mount(api,config,actor,scope):
    @api.get("/reports/legacy-closings")
    def list_archives(company_id:int,month:MONTH,after:Cursor=0,limit:Limit=10,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            company,can_download=scope(db,user,company_id)
            rows=[];next_after=None
            if _available(db):
                # Exclude the original snapshot column from list reads.
                sql=QUERY.replace("a.*","a.id,a.company_id,a.employee_id,a.month,a.metadata,a.snapshot_sha,a.audit_sha,a.record_sha,a.imported_at")
                query=db.execute(sql+" AND a.id>? ORDER BY a.id LIMIT ?",(company_id,month,after,limit+1)).fetchall()
                if len(query)>limit:
                    next_after=query[limit-1]["id"]
                for row in query[:limit]:
                    try:
                        m=_json(row["metadata"])
                        if (m["target_company_id"],m["target_employee_id"],m["month"])!=(company_id,row["employee_id"],month):
                            raise ValueError
                        if (not (_HEX.fullmatch(row["snapshot_sha"]) and _HEX.fullmatch(row["audit_sha"]))
                            or _digest([m,row["snapshot_sha"],row["audit_sha"]])!=row["record_sha"]):
                            raise ValueError
                        totals={k:m["totals"][k] for k in ("expected","worked","balance","late","extra","time_bank")}
                        if any(type(x) is not int for x in totals.values()) or type(m["days"]) is not int:
                            raise ValueError
                        rows.append({"id":row["id"],"employee":row["employee"],"employee_id":row["employee_id"],
                          "month":month,"totals":totals,"days":m["days"],"source_created_at":m["source_created_at"],
                          "source_updated_at":m["source_updated_at"],"imported_at":row["imported_at"],
                          "sha256":row["snapshot_sha"],"external_report_referenced":m["external_report_referenced"]})
                    except (ValueError,KeyError,TypeError,RecursionError):
                        raise HTTPException(409,BAD) from None
            return {"company":company["name"],"month":month,"rows":rows,"next_after":next_after,"can_download":can_download}

    def verified(db,cid,month,item_id):
        row=db.execute(QUERY+" AND a.id=?",(cid,month,item_id)).fetchone() if _available(db) else None
        if not row:
            raise HTTPException(404,"Retrato histórico indisponível")
        try:
            meta,audits=authentic(db,row)
        except (sqlite3.Error,ValueError,KeyError,TypeError,RecursionError,UnicodeError):
            raise HTTPException(409,BAD) from None
        return row,meta,audits

    @api.get("/reports/legacy-closings/{item_id}")
    def audit_list(company_id:int,item_id:Id,month:MONTH,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            scope(db,user,company_id,True)
            row,meta,audits=verified(db,company_id,month,item_id)
            return {"id":row["id"],"month":month,"sha256":row["snapshot_sha"],"audit_sha256":row["audit_sha"],
                    "source_backup_sha256":meta["origin_sha256"],"source_closing_id":meta["source_closing_id"],
                    "audit":[{"source_id":a["source_id"],"action":a["action"],"at":a["source_at"],
                              "sha256":a["sha256"]} for a in audits]}

    @api.get("/reports/legacy-closings/{item_id}/snapshot")
    def download(company_id:int,item_id:Id,month:MONTH,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            scope(db,user,company_id,True)
            row,_,_=verified(db,company_id,month,item_id)
            return _file(f"retrato-legado-{month}-{item_id}.json",row["snapshot"],row["snapshot_sha"])

    @api.get("/reports/legacy-closings/{item_id}/audit/{source_id}")
    def evidence(company_id:int,item_id:Id,source_id:Id,month:MONTH,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            scope(db,user,company_id,True)
            _,_,audits=verified(db,company_id,month,item_id)
            hit=next((a for a in audits if a["source_id"]==source_id),None)
            if not hit:
                raise HTTPException(404,"Evento histórico indisponível")
            return _file(f"trilha-legada-{month}-{item_id}-{source_id}.json",hit["payload"],hit["sha256"])
