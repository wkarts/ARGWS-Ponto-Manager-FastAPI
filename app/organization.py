"""Organização por empresa, lotação histórica e feriados com precedência."""
from datetime import date
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .timecard import Input, TEXT

KIND = Literal["department", "function", "cost_center"]
SCOPE = Literal["global", "company", "department", "operational"]
Positive = Annotated[int, Field(strict=True, gt=0)]
LINKS = {"department_id": "department", "function_id": "function", "cost_center_id": "cost_center"}
PRIORITY = {"global": 0, "company": 1, "operational": 2, "department": 3}


class CatalogItem(Input):
    kind: KIND
    name: TEXT


class CatalogChange(Input):
    name: TEXT
    active: bool


class Assign(Input):
    effective: date
    department_id: Positive | None = None
    function_id: Positive | None = None
    cost_center_id: Positive | None = None


class ContextHoliday(Input):
    day: date
    name: TEXT
    scope: SCOPE
    department_id: Positive | None = None

    @model_validator(mode="after")
    def context(self):
        if self.scope == "department" and self.department_id is None:
            raise ValueError("Selecione um departamento.")
        if self.scope in ("global", "company") and self.department_id is not None:
            raise ValueError("Este escopo não aceita departamento.")
        return self


class HolidayChange(Input):
    active: bool


SCHEMA = """
CREATE UNIQUE INDEX IF NOT EXISTS employee_company_key ON employee(company_id,id);
CREATE TABLE IF NOT EXISTS org_catalog (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES company(id),
 kind TEXT NOT NULL CHECK(kind IN ('department','function','cost_center')),
 name TEXT NOT NULL COLLATE NOCASE, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
 actor TEXT NOT NULL REFERENCES account(username), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(company_id,id), UNIQUE(company_id,kind,name));
CREATE TABLE IF NOT EXISTS org_assignment (
 id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL, company_id INTEGER NOT NULL,
 effective TEXT NOT NULL, department_id INTEGER, function_id INTEGER, cost_center_id INTEGER,
 actor TEXT NOT NULL REFERENCES account(username), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(company_id,employee_id) REFERENCES employee(company_id,id),
 FOREIGN KEY(company_id,department_id) REFERENCES org_catalog(company_id,id),
 FOREIGN KEY(company_id,function_id) REFERENCES org_catalog(company_id,id),
 FOREIGN KEY(company_id,cost_center_id) REFERENCES org_catalog(company_id,id),
 UNIQUE(company_id,employee_id,effective));
CREATE TABLE IF NOT EXISTS org_holiday (
 id INTEGER PRIMARY KEY, company_id INTEGER REFERENCES company(id), day TEXT NOT NULL, name TEXT NOT NULL,
 scope TEXT NOT NULL CHECK(scope IN ('global','company','department','operational')),
 department_id INTEGER, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
 actor TEXT NOT NULL REFERENCES account(username), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(company_id,department_id) REFERENCES org_catalog(company_id,id),
 CHECK((scope='global' AND company_id IS NULL AND department_id IS NULL)
    OR (scope='company' AND company_id IS NOT NULL AND department_id IS NULL)
    OR (scope='department' AND company_id IS NOT NULL AND department_id IS NOT NULL)
    OR (scope='operational' AND company_id IS NOT NULL)));
CREATE INDEX IF NOT EXISTS org_holiday_scope_day ON org_holiday(company_id,day,active);
CREATE UNIQUE INDEX IF NOT EXISTS org_holiday_target_name ON org_holiday(
 COALESCE(company_id,-1), day, scope, COALESCE(department_id,-1), name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS org_history (
 id INTEGER PRIMARY KEY, company_id INTEGER REFERENCES company(id),
 action TEXT NOT NULL, entity_id INTEGER NOT NULL, actor TEXT NOT NULL REFERENCES account(username),
 before TEXT, after TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
"""


def holidays_for(db, company_id, employee_id, lo, hi):
    """Resolve uma ocorrência por dia para a lotação vigente naquele dia.

    Não consulta fechamento; este continua a ser lido da sua tabela de retratos.
    """
    selected = {row["day"]: ((PRIORITY["company"], 0), row["name"]) for row in db.execute(
        "SELECT day,name FROM holiday WHERE company_id=? AND day BETWEEN ? AND ?", (company_id, lo, hi))}
    assignments = iter(db.execute("""SELECT effective,department_id FROM org_assignment
        WHERE company_id=? AND employee_id=? AND effective<=? ORDER BY effective""", (company_id,employee_id,hi)))
    future = next(assignments, None)
    department = None
    for row in db.execute("""SELECT id,day,name,scope,department_id FROM org_holiday WHERE
            active=1 AND day BETWEEN ? AND ? AND (company_id IS NULL OR company_id=?) ORDER BY day,id""",
            (lo,hi,company_id)):
        while future and future["effective"] <= row["day"]:
            department = future["department_id"]
            future = next(assignments, None)
        if row["department_id"] is not None and row["department_id"] != department:
            continue
        priority = PRIORITY[row["scope"]], row["id"]
        existing = selected.get(row["day"])
        if not existing or existing[0] < priority:
            selected[row["day"]] = (priority,row["name"])
    return {day: value[1] for day,value in selected.items()}
