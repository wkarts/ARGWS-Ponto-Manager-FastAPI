"""Relatórios mensais operacionais (consulta). Sem formato legal/REP nem fechamento novo."""
import csv
import hashlib
import io
import json
import unicodedata
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Query, Response

from .db import connect
from .timecard import MONTH, card, display_punch

Kind = Literal["hours", "issues", "closings"]
Format = Literal["json", "csv"]
Cursor = Annotated[int, Query(ge=0, le=9223372036854775807)]
Limit = Annotated[int, Query(ge=1, le=25)]
FIELDS = ("expected", "worked", "balance", "extra", "late", "early")
COLUMNS = ("Previsto (min)", "Trabalhado (min)", "Saldo (min)", "Extra (min)", "Atraso (min)", "Saída antecipada (min)")
TITLES = {"hours": "Horas", "issues": "Pendências", "closings": "Arquivo de fechamentos"}


def _safe_cell(value):
    # Só números já tipados pela aplicação entram como números (p.ex. -30 min).
    # Preserve campos como dados mesmo se uma planilha normalizar espaços/controles.
    if not isinstance(value, str):
        return value
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Cf") else c for c in value)
    return "'" + text if unicodedata.normalize("NFKC", text).lstrip().startswith(("=", "+", "-", "@")) else text


def _csv_content(report, item=None):
    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=";", quoting=csv.QUOTE_ALL)
    columns = ["Empresa", "Competência", "Relatório operacional", "Origem", "Colaborador", "ID colaborador",
               "Fechamento", "Fechado em (UTC)", "Responsável", "SHA-256", "Empresa no retrato"]
    leading = [report["company"], report["month"], TITLES[report["kind"]]]
    def write(values):
        writer.writerow([_safe_cell(v) for v in values])
    def identity(r):
        return [r["source"], r["employee"], r["employee_id"], r["closing_id"], r["created_at"], r["actor"], r["sha256"], r["snapshot_company"] if r["closing_id"] else ""]
    if item is None:
        write(columns + list(COLUMNS) + ["Pendências (quantidade)"])
        for r in report["rows"]:
            write(leading + identity(r) + [r["totals"][f] for f in FIELDS] + [r["issue_count"]])
        suffix = f'lote-apos-{report["after"]}'
    else:
        write(columns + ["Dia", "Situação", "Marcações (hora local)"] + list(COLUMNS) + ["Pendências"])
        for d in item["days"]:
            write(leading + identity(item) + [d["day"], d["label"], " / ".join(d["punches"])]
                  + [d["totals"][f] for f in FIELDS] + [" | ".join(d["issues"])])
        suffix = f'item-{item["key"]}'
    return out.getvalue().encode("utf-8-sig"), f'operacional-{report["kind"]}-{report["month"]}-{suffix}.csv'


def _csv(report, item=None):
    raw,name=_csv_content(report,item)
    return Response(raw,media_type="text/csv",headers={"Content-Disposition":f'attachment; filename="{name}"'})


def _item(company, employee_id, state, sha, closing=None, detail=False, only_issues=False):
    result = {"key": closing["id"] if closing else employee_id, "employee_id": employee_id,
              "employee": state["employee"], "source": "Retrato fechado" if closing else "Cartão atual",
              "sha256": sha, "closing_id": closing["id"] if closing else None,
              "actor": closing["actor"] if closing else None, "created_at": closing["created_at"] if closing else None,
              "totals": {f: state["totals"][f] for f in FIELDS}, "issue_count": len(state["issues"]),
              "snapshot_company": state["company"] if closing else company["name"]}
    if detail:
        result["days"] = [{"day": d["day"], "label": d["label"], "punches": [display_punch(p) for p in d["punches"]],
                           "issues": d["issues"], "totals": {f:d[f] for f in FIELDS}}
                          for d in state["days"] if not only_issues or d["issues"]]
    return result


def _saved(company, row, detail=False):
    raw = row["snapshot"]
    if hashlib.sha256(raw.encode()).hexdigest() != row["sha256"]:
        raise HTTPException(409, "Retrato com divergência de integridade; confira o arquivo de fechamento.")
    return _item(company, row["employee_id"], json.loads(raw), row["sha256"], closing=row, detail=detail)


CLOSINGS = """SELECT c.id,c.employee_id,c.snapshot,c.sha256,c.actor,c.created_at FROM employee e
    JOIN closing c ON c.employee_id=e.id WHERE e.company_id=? AND c.month=?"""


def _page(db,company,kind,month,after,limit):
    company_id=company["id"]
    result = {"kind":kind, "company":company["name"], "company_id":company_id, "month":month,
              "after":after, "limit":limit, "rows":[], "next_after":None}
    if kind == "closings":
        items = db.execute(CLOSINGS+" AND c.id>? ORDER BY c.id LIMIT ?",(company_id,month,after,limit+1)).fetchall()
    else:
        # Sem filtrar por vínculo ativo no SQL: o motor também identifica
        # batidas fora da vigência. Nunca varrer até achar N pendências.
        items = db.execute("SELECT * FROM employee WHERE company_id=? AND id>? ORDER BY id LIMIT ?",
                           (company_id,after,limit+1)).fetchall()
    result["scanned"] = min(limit,len(items))
    if len(items)>limit:
        result["next_after"] = items[limit-1]["id"]
    for row in items[:limit]:
        if kind == "closings":
            result["rows"].append(_saved(company,row))
            continue
        state,_,sha = card(db,company,row,month)
        if state["days"] and (kind != "issues" or state["issues"]):
            result["rows"].append(_item(company,row["id"],state,sha))
    return result


def _detail(db,company,kind,item_id,month,person):
    company_id=company["id"]
    if not 1 <= item_id <= 9223372036854775807:
        raise HTTPException(404,"Item indisponível neste relatório")
    if kind=="closings":
        row = db.execute(CLOSINGS+" AND c.id=?", (company_id,month,item_id)).fetchone()
        if row is None:
            raise HTTPException(404,"Item indisponível neste relatório")
        result = _saved(company,row,True)
    else:
        employee = person(db,company_id,item_id)
        state,_,sha = card(db,company,employee,month)
        if not state["days"] or (kind=="issues" and not state["issues"]):
            raise HTTPException(404,"Item indisponível neste relatório")
        result = _item(company,item_id,state,sha,detail=True,only_issues=kind=="issues")
    meta = {"kind":kind,"month":month,"company":company["name"],"company_id":company_id}
    return meta,result


def mount(api, config, actor, scope, person):
    from .legacy_closing_api import mount as mount_legacy
    from .report_archive import mount as mount_archive
    mount_legacy(api,config,actor,scope)

    def render_archive(db,company,data):
        if data.item_id is not None:
            return _csv_content(*_detail(db,company,data.kind,data.item_id,data.month,person))
        result=_page(db,company,data.kind,data.month,data.after,data.limit)
        if not result["rows"]:
            raise HTTPException(409,"O lote não contém resultados para arquivar.")
        return _csv_content(result)

    mount_archive(api,config,actor,scope,render_archive)

    @api.get("/reports/{kind}")
    def page(company_id:int, kind:Kind, month:MONTH, after:Cursor=0, limit:Limit=10,
             format:Format="json", user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            company,may_write=scope(db,user,company_id)
            result=_page(db,company,kind,month,after,limit)
        if format=="csv":
            return _csv(result)
        can_archive=may_write and bool(result["rows"])
        return dict(result,archive_access=may_write,can_archive=can_archive,
                    archive_sha256=hashlib.sha256(_csv_content(result)[0]).hexdigest() if can_archive else None)

    @api.get("/reports/{kind}/{item_id}")
    def detail(company_id:int, kind:Kind, item_id:int, month:MONTH, format:Format="json", user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            company,may_write=scope(db,user,company_id)
            meta,result=_detail(db,company,kind,item_id,month,person)
        if format=="csv":
            return _csv(meta,result)
        return dict(meta,item=result,can_archive=may_write,
                    archive_sha256=hashlib.sha256(_csv_content(meta,result)[0]).hexdigest() if may_write else None)
