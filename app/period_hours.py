"""Relatório de horas por intervalo civil. Não grava apuração ou fechamento."""
import csv
from datetime import date
import io
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Query, Response

from .db import connect
from .reports import COLUMNS, FIELDS, _safe_cell
from .timecard import card

Key = Annotated[int, Query(ge=1, le=9223372036854775807)]
Cursor = Annotated[int, Query(ge=0, le=9223372036854775807)]
Limit = Annotated[int, Query(ge=1, le=10)]
Status = Literal["all", "active", "inactive"]


def _months(start, end):
    if start < date(1900, 1, 1) or end > date(9998, 12, 31) or not 0 <= (end - start).days <= 61:
        raise HTTPException(422, "Informe um intervalo válido de até 62 dias, incluindo as duas datas.")
    current = start.replace(day=1)
    while current <= end:
        yield current.isoformat()[:7]
        current = date(current.year + (current.month == 12), current.month % 12 + 1, 1)


def _as_csv(data):
    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(["Empresa", "Início", "Fim", "Origem", "Colaborador", *COLUMNS, "Dias com pendência"])
    for row in data["rows"]:
        cells = [data["company"], data["start"], data["end"], "Cartão atual (conferência)", row["employee"],
                 *[row["totals"][field] for field in FIELDS], row["issue_days"]]
        writer.writerow([_safe_cell(value) for value in cells])
    return Response(out.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="horas-{data["start"]}-{data["end"]}-apos-{data["after"]}.csv"'})


def mount(api, config, actor, scope, person):
    @api.get("/period-hours")
    def report(company_id: int, start: date, end: date, employee_id: Key | None = None,
               after: Cursor = 0, limit: Limit = 10, status: Status = "all",
               format: Literal["json", "csv"] = "json", user=Depends(actor)):
        months = tuple(_months(start, end))
        lo, hi = start.isoformat(), end.isoformat()
        with connect(config.database) as db:
            db.execute("BEGIN")
            company, _ = scope(db, user, company_id)
            if employee_id is not None:
                person(db, company_id, employee_id)
            clause = "company_id=? AND id>?"
            args = [company_id, after]
            if employee_id is not None:
                clause += " AND id=?"
                args.append(employee_id)
            if status == "active":
                clause += " AND admitted<=? AND (dismissed IS NULL OR dismissed>=?)"
                args += [hi, hi]
            elif status == "inactive":
                clause += " AND (admitted>? OR dismissed<?)"
                args += [hi, hi]
            records = db.execute("SELECT * FROM employee WHERE " + clause + " ORDER BY id LIMIT ?",
                                 (*args, limit + 1)).fetchall()
            rows = []
            for e in records[:limit]:
                days = []
                sources = []
                for month in months:
                    snapshot, _, sha = card(db, company, e, month)
                    sources.append({"month": month, "sha256": sha})
                    days.extend(d for d in snapshot["days"] if lo <= d["day"] <= hi)
                if not days:
                    continue
                rows.append({"employee_id": e["id"], "employee": e["name"],
                             "totals": {field: sum(d[field] for d in days) for field in FIELDS},
                             "issue_days": sum(bool(d["issues"]) for d in days),
                             "source_months": sources})
            data = {"company": company["name"], "company_id": company_id,
                    "start": lo, "end": hi, "source": "current_card", "status_at_end": status,
                    "rows": rows, "scanned": min(len(records), limit), "after": after,
                    "next_after": records[limit - 1]["id"] if len(records) > limit else None,
                    "page_totals": {field: sum(r["totals"][field] for r in rows) for field in FIELDS}}
        return _as_csv(data) if format == "csv" else data
