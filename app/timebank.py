"""Banco revisável para o cartão diurno. Não é fechamento ou folha."""
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import Field, StringConstraints

from .timecard import Input, MONTH, card, month_range

DIGEST = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
REASON = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]


class Reconcile(Input):
    month: MONTH
    start: date
    end: date
    expected_hash: DIGEST
    replace: bool = False
    reason: REASON


class Adjustment(Input):
    day: date
    minutes: int = Field(strict=True, ge=-1440, le=1440)
    request_id: UUID
    reason: REASON


class Compensation(Input):
    day: date
    operation: Literal["consume_credit", "cover_debit"]
    amount: int = Field(strict=True, gt=0, le=100000)
    expected_hash: DIGEST
    request_id: UUID
    reason: REASON


class Reversal(Input):
    day: date
    expected_hash: DIGEST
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
CREATE TABLE IF NOT EXISTS timebank_automatic_history (
 original_id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, employee_id INTEGER NOT NULL,
 day TEXT NOT NULL, minutes INTEGER NOT NULL, source_hash TEXT NOT NULL, reason TEXT NOT NULL,
 actor TEXT NOT NULL REFERENCES account(username), created_at TEXT NOT NULL,
 replacement_id INTEGER, audit_id INTEGER NOT NULL REFERENCES timebank_audit(id),
 FOREIGN KEY(company_id,employee_id) REFERENCES employee(company_id,id)
);
CREATE INDEX IF NOT EXISTS timebank_automatic_history_scope ON timebank_automatic_history(company_id,employee_id,day);
CREATE TABLE IF NOT EXISTS timebank_compensation (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, employee_id INTEGER NOT NULL, day TEXT NOT NULL,
 operation TEXT NOT NULL CHECK(operation IN ('consume_credit','cover_debit','reverse')),
 minutes INTEGER NOT NULL CHECK(minutes<>0),
 balance_before INTEGER NOT NULL, balance_after INTEGER NOT NULL CHECK(balance_after=balance_before+minutes),
 source_hash TEXT NOT NULL, reverses_id INTEGER,
 request_id TEXT NOT NULL, reason TEXT NOT NULL, actor TEXT NOT NULL REFERENCES account(username),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(company_id,employee_id) REFERENCES employee(company_id,id),
 FOREIGN KEY(company_id,employee_id,reverses_id) REFERENCES timebank_compensation(company_id,employee_id,id),
 UNIQUE(company_id,employee_id,id), UNIQUE(company_id,employee_id,request_id), UNIQUE(reverses_id),
 CHECK((operation='reverse' AND reverses_id IS NOT NULL)
    OR (reverses_id IS NULL AND ((operation='consume_credit' AND minutes<0) OR (operation='cover_debit' AND minutes>0))))
);
CREATE INDEX IF NOT EXISTS timebank_compensation_scope ON timebank_compensation(company_id,employee_id,day,id);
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
    state, closing, closing_state = _card_and_closing(db, company, employee, month)
    days = [d for d in state["days"] if bounds[0] <= d["day"] <= bounds[1]]
    issues = [f"{d['day']}: {problem}" for d in days for problem in d["issues"]]
    # O cartão tem uma grade contínua. No extrato, folga sem fato não lança;
    # feriado/ausência sem batida ainda é um fato e guarda a linha neutra.
    from .organization import holidays_for
    holidays = holidays_for(db, scope[0], scope[1], *bounds)
    absences = list(db.execute("SELECT start,\"end\" FROM absence WHERE employee_id=? AND start<=? AND \"end\" >=?",
                              (scope[1],bounds[1],bounds[0])))
    relevant = [d for d in days if d["expected"] or d["planned"] or d["punches"] or d["day"] in holidays or
                any(r["start"] <= d["day"] <= r["end"] for r in absences)]
    expected = {d["day"]: {"minutes": d["balance"], "source_hash": _hash(d)} for d in relevant}
    active_entries = [_entry(r) for r in db.execute("""SELECT id,day,kind,minutes,source_hash,reason,actor,created_at
        FROM timebank_entry WHERE company_id=? AND employee_id=? AND day BETWEEN ? AND ? ORDER BY day,id""", (*scope, *bounds))]
    records = [_compensation_entry(r) for r in db.execute("""SELECT s.*, r.id AS reversal_id
        FROM timebank_compensation s LEFT JOIN timebank_compensation r ON r.reverses_id=s.id
        WHERE s.company_id=? AND s.employee_id=? AND s.day BETWEEN ? AND ? ORDER BY s.day,s.id""", (*scope, *bounds))]
    # IDs de duas tabelas podem coincidir e permanecem estáveis dentro de sua origem.
    entries = sorted(active_entries+records, key=lambda r:(r["day"],r["kind"],r["id"]))
    opening = _opening_balance(db, scope, bounds[0])
    combined = _totals(entries)
    conflicts = _compensation_conflicts(db, scope, bounds[1]) if hi >= lo else []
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
        "carry": {"opening": opening, "movement": combined["balance"], "closing": opening + combined["balance"] if hi >= lo else None,
                  "compensation_conflicts": conflicts},
        "candidate": [_entry(dict(day=day, **r)) for day,r in expected.items()] if not blocked else [],
        "totals": {"automatic": _totals(current.values()), "manual": _totals(r for r in entries if r["kind"] == "manual"),
                   "compensation": _totals(records), "combined": combined}}
    return result, before, expected


def _audit(db, scope, action, start, end, actor, reason, changes):
    return db.execute("""INSERT INTO timebank_audit(company_id,employee_id,action,start,"end",actor,reason,changes)
        VALUES(?,?,?,?,?,?,?,?)""", (*scope, action,start,end,actor,reason,_json(changes))).lastrowid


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
    changes, archive = [], []
    existing = {r["day"]:r for r in current["entries"] if r["kind"]=="automatic"}
    for day in sorted(before.keys() | expected.keys()):
        a, b = before.get(day), expected.get(day)
        if a == b:
            continue
        old = existing.get(day)
        db.execute("DELETE FROM timebank_entry WHERE company_id=? AND employee_id=? AND kind='automatic' AND day=?", (*scope,day))
        new_id = None
        if b:
            new_id = db.execute("""INSERT INTO timebank_entry(company_id,employee_id,day,kind,minutes,source_hash,actor,reason)
                VALUES(?,?,?,'automatic',?,?,?,?)""", (*scope,day,b["minutes"],b["source_hash"],actor,data.reason)).lastrowid
        changes.append({"day":day,"before":a,"after":b,"before_entry_id":old["id"] if old else None,"after_entry_id":new_id})
        if old:
            archive.append((old["id"],*scope,day,old["minutes"],old["source_hash"],old["reason"],old["actor"],old["created_at"],new_id))
    audit_id = _audit(db,scope,"reconcile",current["start"],current["end"],actor,data.reason,changes)
    db.executemany("""INSERT INTO timebank_automatic_history(original_id,company_id,employee_id,day,minutes,
        source_hash,reason,actor,created_at,replacement_id,audit_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        [(*row,audit_id) for row in archive])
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


def _card_and_closing(db, company, employee, month):
    state, _, sha = card(db, company, employee, month)
    closing = db.execute("SELECT id,sha256 FROM closing WHERE employee_id=? AND month=?",
                         (employee["id"],month)).fetchone()
    return state, closing, ("open" if not closing else "matches" if closing["sha256"] == sha else "diverged")


def _compensation_entry(row):
    return _entry({k:row[k] for k in ("id","day","operation","minutes","actor","reason","created_at",
                  "balance_before","balance_after","reverses_id","reversal_id")} | {"kind":"compensation"})


def _opening_balance(db, scope, start):
    return db.execute("""SELECT COALESCE((SELECT SUM(minutes) FROM timebank_entry WHERE company_id=?
                            AND employee_id=? AND day<?),0)
                           + COALESCE((SELECT SUM(minutes) FROM timebank_compensation WHERE company_id=?
                            AND employee_id=? AND day<?),0)""", (*scope,start,*scope,start)).fetchone()[0]


def _ledger(db, scope, day):
    return db.execute("""SELECT day,id,minutes,0 AS rank,source_hash,NULL AS operation,NULL AS pair_id
          FROM timebank_entry WHERE company_id=? AND employee_id=? AND day<=?
        UNION ALL SELECT s.day,s.id,s.minutes,1,NULL,s.operation,COALESCE(rr.id,s.reverses_id)
          FROM timebank_compensation s LEFT JOIN timebank_compensation rr ON rr.reverses_id=s.id
          WHERE s.company_id=? AND s.employee_id=? AND s.day<=? ORDER BY day,rank,id""", (*scope,day,*scope,day))


def _ledger_state(db, scope, day, digest=False):
    total, conflicts = 0, []
    basis = hashlib.sha256() if digest else None
    for row in _ledger(db, scope, day):
        if basis:
            basis.update((_json(list(row))+"\n").encode())
        # Estorno ocorre na mesma data contábil. Par cancelado é visível no
        # extrato, mas não interfere no teste de lastro de outros lançamentos.
        if row["pair_id"] is not None:
            continue
        delta = row["minutes"]
        if row["operation"] and (abs(delta)>abs(total) or total*delta >= 0):
            conflicts.append({"id":row["id"],"day":row["day"]})
        total += delta
    return total, conflicts, basis.hexdigest() if basis else None


def _compensation_conflicts(db, scope, day):
    return _ledger_state(db,scope,day)[1]


def _valid_compensation_day(db, company_id, employee, day):
    return (day < today(db, company_id) and employee["admitted"] <= day.isoformat()
            and (not employee["dismissed"] or day.isoformat() <= employee["dismissed"]))


def compensation_preview(db, company, employee, day):
    scope = company["id"], employee["id"]
    d = day.isoformat()
    since = f"{day.year:04d}-{day.month:02d}"
    _, closing, closure = _card_and_closing(db, company, employee, since)
    total, conflicts, basis = _ledger_state(db,scope,d,digest=True)
    chronologically_later = db.execute("""SELECT 1 FROM timebank_compensation s
        WHERE s.company_id=? AND s.employee_id=? AND s.day>? AND s.reverses_id IS NULL
        AND NOT EXISTS(SELECT 1 FROM timebank_compensation r WHERE r.reverses_id=s.id) LIMIT 1""", (*scope,d)).fetchone()
    reason = (
        "Use uma data concluída dentro do vínculo." if not _valid_compensation_day(db,scope[0],employee,day) else
        "Cartão atual diverge do fechamento imutável desta competência." if closure=="diverged" else
        "Revise ou estorne compensações que perderam lastro após alteração do extrato." if conflicts else
        "Há compensação vigente com data posterior. Revise o histórico antes de lançar retroativamente." if chronologically_later else
        "Não há saldo a compensar nesta data." if not total else None
    )
    return {"day":d,"balance":total,"operation":"consume_credit" if total>0 else "cover_debit" if total<0 else None,
            "max_amount":min(abs(total),100000),"blocked_reason":reason,"compensation_conflicts":conflicts,
            "closing_status":closure,"expected_hash":_hash([scope,d,total,basis,dict(closing) if closing else None,closure])}


def _posted(db, scope, field, value):
    assert field in {"id","request_id"}  # internal column name, never request input
    return db.execute(f"""SELECT s.*,r.id AS reversal_id FROM timebank_compensation s
        LEFT JOIN timebank_compensation r ON r.reverses_id=s.id WHERE s.company_id=? AND s.employee_id=? AND s.{field}=?""",
                      (*scope,value)).fetchone()


def compensate(db, company, employee, data, actor, reverses_id=None):
    scope = company["id"], employee["id"]
    day = data.day.isoformat()
    request_id = str(data.request_id)
    operation = "reverse" if reverses_id is not None else data.operation
    prior = _posted(db,scope,"request_id",request_id)
    if prior:
        if ((prior["day"],prior["actor"],prior["operation"],prior["reason"],prior["reverses_id"]) !=
                (day,actor,operation,data.reason,reverses_id)
                or (reverses_id is None and abs(prior["minutes"]) != data.amount)):
            raise HTTPException(409,"Identificador de compensação já usado para outra operação.")
        return _compensation_entry(prior)

    original = None
    if reverses_id is not None:
        original = _posted(db,scope,"id",reverses_id)
        if not original or original["operation"]=="reverse":
            raise HTTPException(404,"Compensação indisponível.")
        if original["reversal_id"] is not None:
            raise HTTPException(409,"A compensação já foi estornada.")
        if day != original["day"]:
            raise HTTPException(422,"Use a mesma data efetiva da compensação original.")
    if not _valid_compensation_day(db,scope[0],employee,data.day):
        raise HTTPException(422,"Use uma data concluída dentro do vínculo.")
    preview = compensation_preview(db,company,employee,data.day)
    if data.expected_hash != preview["expected_hash"]:
        raise HTTPException(409,"O saldo de referência mudou. Atualize a prévia.")
    balance = preview["balance"]
    if original:
        delta = -original["minutes"]
    else:
        if preview["blocked_reason"]:
            raise HTTPException(409,preview["blocked_reason"])
        if operation != preview["operation"] or data.amount > preview["max_amount"]:
            raise HTTPException(409,"Direção ou minutos excedem o saldo disponível nesta data.")
        delta = -data.amount if balance>0 else data.amount
    rec = db.execute("""INSERT INTO timebank_compensation(company_id,employee_id,day,operation,minutes,balance_before,
       balance_after,source_hash,reverses_id,request_id,reason,actor) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
       (*scope,day,operation,delta,balance,balance+delta,preview["expected_hash"],reverses_id,request_id,data.reason,actor)).lastrowid
    return _compensation_entry(_posted(db,scope,"id",rec))


def history(db, company_id, employee_id, month):
    lo, hi = [val.isoformat() for val in month_range(month)]
    rows = db.execute("""SELECT h.original_id,h.day,h.minutes,h.source_hash,h.reason,h.actor,h.created_at,
        h.replacement_id,a.actor AS replaced_by,a.reason AS replacement_reason,a.created_at AS replaced_at
        FROM timebank_automatic_history h JOIN timebank_audit a ON a.id=h.audit_id
        WHERE h.company_id=? AND h.employee_id=? AND h.day BETWEEN ? AND ? ORDER BY h.day,h.original_id""",
                      (company_id,employee_id,lo,hi))
    return [dict(row) for row in rows]
