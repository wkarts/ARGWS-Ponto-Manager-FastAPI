"""Banco revisável para o cartão diurno. Não é fechamento ou folha."""
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import Field, StringConstraints

from .timecard import Input, MONTH, card, month_range

REASON = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]


class Reconcile(Input):
    month: MONTH
    start: date
    end: date
    expected_hash: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    replace: bool = False
    reason: REASON


class Adjustment(Input):
    day: date
    minutes: int = Field(strict=True, ge=-1440, le=1440)
    request_id: UUID
    reason: REASON


BANK_SCHEMA = """
CREATE UNIQUE INDEX IF NOT EXISTS employee_company_key ON employee(company_id,id);
CREATE TABLE IF NOT EXISTS timebank_entry (
 id INTEGER PRIMARY KEY AUTOINCREMENT, company_id INTEGER NOT NULL,
 employee_id INTEGER NOT NULL, day TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('automatic','manual')), minutes INTEGER NOT NULL,
 source_hash TEXT, request_id TEXT, reason TEXT NOT NULL,
 actor TEXT NOT NULL REFERENCES account(username),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(company_id,employee_id) REFERENCES employee(company_id,id),
 CHECK((kind='automatic' AND source_hash IS NOT NULL AND request_id IS NULL)
    OR (kind='manual' AND source_hash IS NULL AND request_id IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS timebank_entry_period ON timebank_entry(company_id,employee_id,day,id);
CREATE UNIQUE INDEX IF NOT EXISTS timebank_automatic_day
 ON timebank_entry(company_id,employee_id,day) WHERE kind='automatic';
CREATE UNIQUE INDEX IF NOT EXISTS timebank_manual_request
 ON timebank_entry(company_id,employee_id,request_id) WHERE kind='manual';
CREATE TABLE IF NOT EXISTS timebank_audit (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, employee_id INTEGER NOT NULL,
 action TEXT NOT NULL CHECK(action IN ('reconcile','adjust')),
 start TEXT NOT NULL, end TEXT NOT NULL, actor TEXT NOT NULL REFERENCES account(username), reason TEXT NOT NULL,
 changes TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(company_id,employee_id) REFERENCES employee(company_id,id)
);
CREATE INDEX IF NOT EXISTS timebank_audit_period ON timebank_audit(company_id,employee_id,start,end,id);
"""


def _json(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _hash(obj):
    return hashlib.sha256(_json(obj).encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc)


def today(db, company_id):
    zones = [r["timezone"] for r in db.execute("SELECT DISTINCT timezone FROM device WHERE company_id=?", (company_id,))]
    now = _now()
    return min(now.astimezone(ZoneInfo(zone)).date() for zone in (zones or ["America/Bahia"]))


def _period(month, start, end, day_today):
    lo, hi = month_range(month)
    last = min(hi, day_today - timedelta(days=1))
    if (start is None) != (end is None):
        raise HTTPException(422, "Informe as duas datas do recorte.")
    if start is not None and not lo <= start <= end <= hi:
        raise HTTPException(422, "O recorte deve estar inteiramente na competência.")
    # Um GET sem recorte permite navegar no futuro sem lançar dias incompletos.
    return (start or lo), (end or last), last


def _entry(row):
    item = dict(row)
    item["classification"] = "credit" if item["minutes"] > 0 else "debit" if item["minutes"] < 0 else "neutral"
    return item


def _totals(rows):
    credit = debit = 0
    for row in rows:
        credit += max(0, row["minutes"])
        debit += max(0, -row["minutes"])
    return {"credit": credit, "debit": debit, "balance": credit-debit}


def view(db, company, employee, month, start=None, end=None):
    scope = company["id"], employee["id"]
    lo, hi, cutoff = _period(month, start, end, today(db, scope[0]))
    bounds = lo.isoformat(), hi.isoformat()
    state, _, sha = card(db, company, employee, month)
    closing = db.execute("SELECT id,sha256 FROM closing WHERE employee_id=? AND month=?", (scope[1], month)).fetchone()
    closing_state = "open" if not closing else ("matches" if closing["sha256"] == sha else "diverged")
    days = [d for d in state["days"] if bounds[0] <= d["day"] <= bounds[1]]
    issues = [f"{d['day']}: {problem}" for d in days for problem in d["issues"]]
    # O cartão tem uma grade contínua. No extrato, folga sem fato não lança;
    # feriado/ausência sem batida ainda é um fato e guarda a linha neutra.
    from .organization import holidays_for
    holidays = holidays_for(db, scope[0], scope[1], *bounds)
    absences = list(db.execute("SELECT start,end FROM absence WHERE employee_id=? AND start<=? AND end>=?",
                              (scope[1],bounds[1],bounds[0])))
    relevant = [d for d in days if d["expected"] or d["planned"] or d["punches"] or d["day"] in holidays or
                any(r["start"] <= d["day"] <= r["end"] for r in absences)]
    expected = {d["day"]: {"minutes": d["balance"], "source_hash": _hash(d)} for d in relevant}
    entries = [_entry(r) for r in db.execute("""SELECT id,day,kind,minutes,source_hash,reason,actor,created_at
        FROM timebank_entry WHERE company_id=? AND employee_id=? AND day BETWEEN ? AND ? ORDER BY day,id""", (*scope, *bounds))]
    current = {r["day"]: r for r in entries if r["kind"] == "automatic"}
    before = {day: {k: r[k] for k in ("minutes","source_hash")} for day, r in current.items()}
    blocked = (
        "Cartão atual diverge do fechamento imutável." if closing_state == "diverged" else
        "Somente dias concluídos podem ser conciliados." if hi > cutoff else
        "Intervalo sem dias de vínculo." if not days else
        "Existem pendências na apuração do recorte." if issues else
        "Recorte sem jornada, batidas ou ocorrências." if not expected and not current else None
    )
    status = ("blocked" if blocked else "empty" if not current else
              "current" if before == expected else "outdated")
    # Se houver mudança posterior à prévia, revalidar tanto o recorte quanto o
    # registro automático e o fechamento. Um novo ajuste manual não é substituído.
    token = _hash([scope, month, bounds, expected, before, dict(closing) if closing else None, closing_state])
    result = {"month": month, "start": bounds[0], "end": bounds[1] if hi >= lo else None,
        "last_reconcilable_day": cutoff.isoformat() if cutoff >= lo else None,
        "expected_hash": token, "status": status, "blocked_reason": blocked,
        "closing": {"status": closing_state,"id": closing["id"] if closing else None},
        "entries": entries, "issues": issues,
        "candidate": [_entry(dict(day=day, **r)) for day,r in expected.items()] if not blocked else [],
        "totals": {"automatic": _totals(current.values()), "manual": _totals(r for r in entries if r["kind"] == "manual"),
                   "combined": _totals(entries)}}
    return result, before, expected


def _audit(db, scope, action, start, end, actor, reason, changes):
    db.execute("""INSERT INTO timebank_audit(company_id,employee_id,action,start,end,actor,reason,changes)
        VALUES(?,?,?,?,?,?,?,?)""", (*scope, action,start,end,actor,reason,_json(changes)))


def reconcile(db, company, employee, data, actor):
    current, before, expected = view(db, company, employee, data.month, data.start, data.end)
    # Retentativa do mesmo recorte sem mudanças é no-op, mesmo com o token
    # anterior à gravação. Um token velho jamais autoriza mudanças novas.
    if current["blocked_reason"]:
        raise HTTPException(409, current["blocked_reason"])
    if before == expected:
        return dict(current, changed=0)
    if current["expected_hash"] != data.expected_hash:
        raise HTTPException(409, "A conferência mudou. Consulte novamente o banco de horas.")
    if not data.replace and any(expected.get(d) != row for d, row in before.items()):
        raise HTTPException(409, "Existem lançamentos automáticos divergentes; confirme a substituição.")
    scope = company["id"], employee["id"]
    changes = []
    for day in sorted(before.keys() | expected.keys()):
        a, b = before.get(day), expected.get(day)
        if a == b:
            continue
        changes.append({"day":day,"before":a,"after":b})
        db.execute("DELETE FROM timebank_entry WHERE company_id=? AND employee_id=? AND kind='automatic' AND day=?", (*scope,day))
        if b:
            db.execute("""INSERT INTO timebank_entry(company_id,employee_id,day,kind,minutes,source_hash,actor,reason)
                VALUES(?,?,?,'automatic',?,?,?,?)""", (*scope,day,b["minutes"],b["source_hash"],actor,data.reason))
    _audit(db,scope,"reconcile",current["start"],current["end"],actor,data.reason,changes)
    return dict(view(db,company,employee,data.month,data.start,data.end)[0], changed=len(changes))


def adjust(db, company, employee, data, actor):
    scope = company["id"], employee["id"]
    day = data.day.isoformat()
    key = str(data.request_id)
    row = db.execute("""SELECT id,day,minutes,reason,kind,actor,created_at FROM timebank_entry
        WHERE company_id=? AND employee_id=? AND kind='manual' AND request_id=?""",(*scope,key)).fetchone()
    if row:
        if (row["day"],row["minutes"],row["reason"],row["actor"]) != (day,data.minutes,data.reason,actor):
            raise HTTPException(409,"Identificador de ajuste já usado para outra operação.")
        return _entry(row)
    if data.day >= today(db, scope[0]) or day < employee["admitted"] or (employee["dismissed"] and day > employee["dismissed"]):
        raise HTTPException(422,"Data do ajuste deve ser dia concluído dentro do vínculo.")
    entry = db.execute("""INSERT INTO timebank_entry(company_id,employee_id,day,kind,minutes,request_id,reason,actor)
        VALUES(?,?,?,'manual',?,?,?,?)""",(*scope,day,data.minutes,key,data.reason,actor)).lastrowid
    _audit(db,scope,"adjust",day,day,actor,data.reason,{"entry":entry,"minutes":data.minutes})
    return _entry(db.execute("SELECT id,day,minutes,reason,kind,actor,created_at FROM timebank_entry WHERE id=?", (entry,)).fetchone())
