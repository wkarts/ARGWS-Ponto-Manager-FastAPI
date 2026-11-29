"""Monthly reconciliation for explicitly supported daytime schedules.

Minutes are local civil minutes (same contract as the Manager Rust engine),
never decimal hours. Reports are review documents, not payroll exports.
"""
import calendar
import json
from collections import defaultdict
from datetime import date, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

TEXT = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
HM = Annotated[str, StringConstraints(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
WORKER = Annotated[str, StringConstraints(pattern=r"^[0-9]{11,12}$")]
MONTH = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{3}-(0[1-9]|1[0-2])$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Employee(Input):
    name: TEXT
    identifier: WORKER
    admitted: date
    dismissed: date | None = None

    @model_validator(mode="after")
    def dates(self):
        if self.dismissed and self.dismissed < self.admitted:
            raise ValueError("Desligamento anterior à admissão")
        return self


class Day(Input):
    weekday: int = Field(ge=1, le=7)
    times: list[HM] = Field(min_length=2, max_length=4)

    @model_validator(mode="after")
    def daytime(self):
        if len(self.times) not in (2, 4) or sorted(set(self.times)) != self.times:
            raise ValueError("Use um ou dois pares diurnos em ordem. Virada de dia não habilitada.")
        return self


class Schedule(Input):
    name: TEXT
    effective: date
    days: list[Day] = Field(min_length=1, max_length=7)
    tolerance_in: int = Field(default=5, ge=0, le=120)
    tolerance_out: int = Field(default=5, ge=0, le=120)

    @model_validator(mode="after")
    def unique_day(self):
        if len({d.weekday for d in self.days}) != len(self.days):
            raise ValueError("Dia da semana duplicado")
        return self


class Holiday(Input):
    day: date
    name: TEXT


class Absence(Input):
    kind: Literal["vacation", "justified"]
    start: date
    end: date
    reason: TEXT

    @model_validator(mode="after")
    def valid_range(self):
        if self.end < self.start:
            raise ValueError("Período invertido")
        return self


class Closing(Input):
    month: MONTH
    expected_hash: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


TIME_SCHEMA = """
CREATE TABLE IF NOT EXISTS employee (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES company(id), identifier TEXT NOT NULL,
 name TEXT NOT NULL, admitted TEXT NOT NULL, dismissed TEXT, UNIQUE(company_id,identifier));
CREATE TABLE IF NOT EXISTS fixed_schedule (
 id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employee(id), effective TEXT NOT NULL,
 name TEXT NOT NULL, days TEXT NOT NULL, tolerance_in INTEGER NOT NULL, tolerance_out INTEGER NOT NULL,
 actor TEXT NOT NULL, UNIQUE(employee_id,effective));
CREATE TABLE IF NOT EXISTS holiday (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES company(id), day TEXT NOT NULL,
 name TEXT NOT NULL, actor TEXT NOT NULL, UNIQUE(company_id,day));
CREATE TABLE IF NOT EXISTS absence (
 id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employee(id), start TEXT NOT NULL,
 end TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('vacation','justified')), reason TEXT NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS closing (
 id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employee(id), month TEXT NOT NULL,
 snapshot TEXT NOT NULL, sha256 TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(employee_id,month));

CREATE TABLE IF NOT EXISTS schedule_extension(
 schedule_id INTEGER PRIMARY KEY REFERENCES fixed_schedule(id), mode TEXT NOT NULL,
 parameters TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS schedule_notice(
 employee_id INTEGER PRIMARY KEY REFERENCES employee(id), start TEXT NOT NULL, end TEXT NOT NULL,
 work_through TEXT, arrangement TEXT NOT NULL, reason TEXT NOT NULL,
 actor TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);

CREATE INDEX IF NOT EXISTS mark_worker_day ON mark(worker,local_day,device_id);
CREATE INDEX IF NOT EXISTS review_latest ON review(device_id,nsr,id DESC);
"""


def month_range(month):
    y, m = map(int, month.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def minute(t):
    h, m = map(int, t.split(":"))
    return 60 * h + m


def calc(times, punches, t_in, t_out):
    def paired(points):
        return sum(minute(b)-minute(a) for a,b in zip(points[::2],points[1::2]))
    expected, worked = paired(times), paired(punches)
    late = max(0, minute(punches[0])-minute(times[0])) if times and punches else 0
    early = max(0, minute(times[-1])-minute(punches[-1])) if times and punches else 0
    return dict(expected=expected, worked=worked, balance=worked-expected, extra=max(0, worked-expected),
                late=late if late>t_in else 0, early=early if early>t_out else 0,
                inconsistent=bool(len(punches)%2))


def card(db, company, employee, month):
    import hashlib
    from .scheduling import week_window, resolve, notice_plan
    from .organization import holidays_for
    from .manual import active_marks
    lo, hi = month_range(month)
    eid = employee["id"]
    marks = defaultdict(list)
    offsets = defaultdict(set)
    weeks = defaultdict(list)
    edge_lo = date.fromordinal(week_window(lo)[0]).isoformat()
    edge_hi = date.fromordinal(week_window(hi)[1]).isoformat()
    for mark in db.execute("""SELECT m.nsr,m.device_id,m.occurred_at,m.local_day,d.timezone
        FROM mark m JOIN device d ON d.id=m.device_id
        WHERE d.company_id=? AND m.worker=? AND m.local_day BETWEEN ? AND ?
        AND COALESCE((SELECT decision FROM review r WHERE r.device_id=m.device_id AND r.nsr=m.nsr ORDER BY id DESC LIMIT 1),'accept')<>'ignore'""",
        (company["id"],employee["identifier"],edge_lo,edge_hi)):
        stamp=datetime.fromisoformat(mark["occurred_at"]).astimezone(ZoneInfo(mark["timezone"]))
        offsets[mark["local_day"]].add(stamp.utcoffset())
        marks[mark["local_day"]].append((stamp.strftime("%H:%M"), mark["device_id"],mark["nsr"],mark["timezone"],"afd"))
    for mark in active_marks(db,eid,edge_lo,edge_hi):
        offsets[mark["local_day"]].add(datetime.fromisoformat(mark["occurred_at"]).utcoffset())
        marks[mark["local_day"]].append((mark["time"],0,mark["id"],mark["timezone"],"manual"))
    schedules = list(db.execute("""SELECT s.*,x.mode,x.parameters FROM fixed_schedule s
        LEFT JOIN schedule_extension x ON x.schedule_id=s.id WHERE employee_id=? AND effective<=?
        ORDER BY effective""",(eid,edge_hi)))
    schedules = [(r, {d["weekday"]:d["times"] for d in json.loads(r["days"])}) for r in schedules]
    for key in marks:
        weeks[week_window(date.fromisoformat(key))[0]].append(key)
    notice = db.execute("SELECT * FROM schedule_notice WHERE employee_id=?", (eid,)).fetchone()
    extended = False
    holidays = holidays_for(db,company["id"],eid,lo.isoformat(),hi.isoformat())
    absences = list(db.execute("SELECT * FROM absence WHERE employee_id=? AND start<=? AND end>=? ORDER BY id", (eid,hi.isoformat(),lo.isoformat())))
    days, issues = [], []
    for day in range(1,hi.day+1):
        d=date(lo.year,lo.month,day); s=d.isoformat()
        active = employee["admitted"]<=s and (not employee["dismissed"] or employee["dismissed"]>=s)
        punches = sorted(marks[s])
        if not active and not punches:
            continue
        refs=[{"time":t,"device":dev,"nsr":key} if source=="afd" else
              {"time":t,"source":"manual","manual_id":key} for t,dev,key,_,source in punches]
        times = [r["time"] for r in refs]
        rules = next(((r,ds) for r,ds in reversed(schedules) if r["effective"]<=s),None)
        absence=next((r for r in absences if r["start"]<=s<=r["end"]),None)
        issues_today=[]
        if not active:
            issues_today.append("Marcação fora do vínculo")
        if not rules:
            issues_today.append("Sem jornada vigente")
        if len({tz for _,_,_,tz,_ in punches})>1:
            issues_today.append("Fusos distintos no mesmo dia")
        if len(set(times))!=len(times):
            issues_today.append("Horários coincidentes: conferir origem")
        row, pattern = rules if rules else ({}, {})
        plan = pattern.get(d.isoweekday(),[]) if active and s not in holidays else []
        label = holidays.get(s) or ("Jornada" if plan else "Folga")
        mode = row["mode"] if rules else None
        has_notice = bool(notice and notice["start"]<=s and active)
        detail = {}
        if mode or has_notice:
            extended = True
            detail["regime"] = mode or "fixed"
            if active and mode:
                week_keys=weeks[week_window(d)[0]] if mode=="day_worker" else []
                next_effective=next((r["effective"] for r,_ in schedules if r["effective"]>row["effective"]),None)
                candidates=[key for key in week_keys if employee["admitted"]<=key and
                            (not employee["dismissed"] or key<=employee["dismissed"]) and
                            row["effective"]<=key and (not next_effective or key<next_effective)]
                plan, rule_label=resolve(d,mode,json.loads(row["parameters"]),pattern,bool(times),len(candidates))
                if rule_label:
                    label=rule_label
                    if mode=="day_worker" and any(len(marks[key])%2 or len(offsets[key])>1 or
                            len({t[3] for t in marks[key]})>1 or
                            len({t[0] for t in marks[key]})!=len(marks[key]) for key in candidates):
                        issues_today.append("Folga inferida de semana com marcações pendentes; revisar dias de origem")
                elif s in holidays:
                    plan=[]; label=holidays[s]
                else:
                    label="Jornada" if plan else "Folga"
            if len(offsets[s])>1:
                issues_today.append("Mudança de deslocamento UTC no dia; conferir a duração real")
        contractual = sum(minute(b)-minute(a) for a,b in zip(plan[::2],plan[1::2]))
        credit_cap=0
        if has_notice:
            if absence:
                issues_today.append("Aviso e ocorrência no mesmo dia; revisar a sobreposição")
            else:
                plan,credit_cap,notice_label,notice_issue=notice_plan(notice,s,plan)
                if notice_label:
                    label=notice_label
                if notice_issue:
                    issues_today.append(notice_issue)
                if s>notice["end"]:
                    contractual=0
                    if times:
                        issues_today.append("Marcação após o término do aviso")
        if (mode or has_notice) and len(plan)==4 and len(times)==2:
            issues_today.append("Intervalo previsto sem dois pares de marcações")
        result = calc(plan,times,row["tolerance_in"] if rules else 0,row["tolerance_out"] if rules else 0)
        if has_notice and not absence:
            credit = min(credit_cap,max(0,contractual-result["worked"]))
            balance = result["worked"]+credit-contractual
            result.update(expected=contractual,balance=balance,extra=max(0,balance))
            detail["notice_credit"]=credit
        if absence and absence["kind"]=="vacation":
            result = calc([],[],0,0); label="Férias"
        elif absence:
            label="Ausência justificada"
            result.update(balance=max(result["balance"],0),late=0,early=0)
        if result["inconsistent"] or ((mode or has_notice) and len(times)%2):
            issues_today.append("Quantidade ímpar de marcações")
        if issues_today:
            issues.extend(f"{s}: {issue}" for issue in issues_today)
        days.append(dict(day=s,label=label,schedule=row["name"] if rules else None,planned=plan,
                         punches=refs,issues=issues_today,**detail,**result))
    totals={k:sum(d[k] for d in days) for k in ("expected","worked","balance","extra","late","early")}
    snapshot=dict(version=1,scope="Conferência · jornada fixa diurna",month=month,company=company["name"],
                  employee=employee["name"],identifier=employee["identifier"],days=days,totals=totals,issues=issues)
    if extended:
        snapshot.update(version=2,scope="Conferência · jornadas diurnas e regras por vigência")
    serial=json.dumps(snapshot,sort_keys=True,ensure_ascii=False,separators=(",",":"))
    return snapshot,serial,hashlib.sha256(serial.encode()).hexdigest()
