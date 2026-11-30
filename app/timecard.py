"""Monthly reconciliation for explicitly supported schedules.

Legacy schedules use local civil minutes. Cross-day work uses elapsed UTC
minutes with nominal contract minutes; see docs/JORNADAS.md. Reports are review documents, not payroll exports.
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


def display_punch(p):
    return f"{p['local_day']} {p['time']}" if "local_day" in p else p["time"]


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
    from .scheduling import ROTATION, week_window, resolve, notice_plan, rotation_works
    from .overnight import Shift, from_punch, distribute, tally, now_utc
    from .organization import holidays_for
    from .manual import active_marks
    from .allowances import active as active_allowances, apply as apply_allowance
    lo, hi = month_range(month)
    eid = employee["id"]
    allowances = active_allowances(db,eid,lo.isoformat(),hi.isoformat())
    marks = defaultdict(list)
    offsets = defaultdict(set)
    weeks = defaultdict(list)
    prev_edge = week_window(lo)[0]
    next_edge = week_window(hi)[1]
    schedules = list(db.execute("""SELECT s.*,x.mode,x.parameters FROM fixed_schedule s
        LEFT JOIN schedule_extension x ON x.schedule_id=s.id WHERE employee_id=? AND effective<=?
        ORDER BY effective""",(eid,date.fromordinal(min(date.max.toordinal(),next_edge+1)).isoformat())))
    night_enabled = any(r["mode"] in ("overnight", ROTATION) for r in schedules)
    pad = 2 if night_enabled else 0
    edge_lo = date.fromordinal(max(1,prev_edge-pad)).isoformat()
    edge_hi = date.fromordinal(min(date.max.toordinal(),next_edge+pad)).isoformat()
    events = {}
    def event_for(item):
        return events[(item[4],item[1],item[2])]
    for mark in db.execute("""SELECT m.nsr,m.device_id,m.occurred_at,m.local_day,d.timezone,m.raw_line
        FROM mark m JOIN device d ON d.id=m.device_id
        WHERE d.company_id=? AND m.worker=? AND m.local_day BETWEEN ? AND ?
        AND COALESCE((SELECT decision FROM review r WHERE r.device_id=m.device_id AND r.nsr=m.nsr ORDER BY id DESC LIMIT 1),'accept')<>'ignore'""",
        (company["id"],employee["identifier"],edge_lo,edge_hi)):
        stamp=datetime.fromisoformat(mark["occurred_at"]).astimezone(ZoneInfo(mark["timezone"]))
        offsets[mark["local_day"]].add(stamp.utcoffset())
        civil_day=mark["local_day"]
        hm=stamp.strftime("%H:%M")
        if night_enabled:
            evt=from_punch(mark["occurred_at"],mark["timezone"],mark["raw_line"][20:21]==b"T")
            events[("afd",mark["device_id"],mark["nsr"])]=evt
            # In a gap the round-trip may skip to the next clock time. Preserve the persisted business day here.
        marks[civil_day].append((hm,mark["device_id"],mark["nsr"],mark["timezone"],"afd"))
    for mark in active_marks(db,eid,edge_lo,edge_hi):
        offsets[mark["local_day"]].add(datetime.fromisoformat(mark["occurred_at"]).utcoffset())
        marks[mark["local_day"]].append((mark["time"],0,mark["id"],mark["timezone"],"manual"))
        if night_enabled:
            events[("manual",0,mark["id"])]=from_punch(mark["occurred_at"],mark["timezone"],True)
    records = [(r,{x["weekday"]:x for x in json.loads(r["days"])}, json.loads(r["parameters"] or "{}")) for r in schedules]
    schedule_by_day = {}
    turns, night_issues, unassigned = {}, {}, {}
    plans={}
    rotation_rests=set()
    for ordinal in range(date.fromisoformat(edge_lo).toordinal(),date.fromisoformat(edge_hi).toordinal()+1):
        d=date.fromordinal(ordinal)
        key=d.isoformat()
        pair=next((record for record in reversed(records) if record[0]["effective"]<=key),None)
        if not pair:
            continue
        row,pattern,params=pair
        entry=pattern.get(d.isoweekday())
        schedule_by_day[key]=(row,{w:v["times"] for w,v in pattern.items()},params,entry)
        if key < employee["admitted"] or employee["dismissed"] and key>employee["dismissed"]:
            continue
        if row["mode"]==ROTATION:
            if rotation_works(d,params):
                entry=params["rotation"]
            else:
                rotation_rests.add(key)
                continue
        if not entry:
            continue
        if row["mode"] in ("overnight",ROTATION):
            turns[key]=Shift(d,entry["times"],entry["offsets"],params["timezone"],params["margin"])
        else:
            plans[key]=entry["times"]
    checked_at = now_utc() if turns else None
    if turns or rotation_rests:
        assigned,night_issues,unassigned=distribute(turns,plans,marks,event_for,rotation_rests)
        marks=defaultdict(list,assigned)
        offsets=defaultdict(set)
        for key,values in marks.items():
            for item in values:
                event=event_for(item)
                offsets[key].add(event.utc.astimezone(ZoneInfo(event.zone)).utcoffset())
    for key in marks:
        weeks[week_window(date.fromisoformat(key))[0]].append(key)
    notice = db.execute("SELECT * FROM schedule_notice WHERE employee_id=?", (eid,)).fetchone()
    extended = night_report = rotation_report = False
    holidays = holidays_for(db,company["id"],eid,edge_lo,edge_hi)
    absences = list(db.execute("SELECT * FROM absence WHERE employee_id=? AND start<=? AND \"end\" >=? ORDER BY id", (eid,edge_hi,edge_lo)))
    def absence_on(key):
        return next((r for r in absences if r["start"]<=key<=r["end"]),None)
    def punch_ref(item,shift=False):
        t,dev,key,_,source=item
        ref={"time":t,"device":dev,"nsr":key} if source=="afd" else {"time":t,"source":"manual","manual_id":key}
        if shift:
            event=event_for(item)
            ref.update(time=event.civil.strftime("%H:%M"),local_day=event.civil.date().isoformat(),utc=event.utc.isoformat())
        return ref
    days, issues = [], []
    for day in range(1,hi.day+1):
        d=date(lo.year,lo.month,day); s=d.isoformat()
        active = employee["admitted"]<=s and (not employee["dismissed"] or employee["dismissed"]>=s)
        punches = sorted(marks[s])
        if not active and not punches and not unassigned.get(s) and s not in night_issues:
            continue
        refs=[punch_ref(item,s in turns) for item in punches]
        times = [r["time"] for r in refs]
        rules = schedule_by_day.get(s)
        absence=absence_on(s)
        issues_today=[]
        if not active:
            issues_today.append("Marcação fora do vínculo")
        if not rules:
            issues_today.append("Sem jornada vigente")
        if len({tz for _,_,_,tz,_ in punches})>1:
            issues_today.append("Fusos distintos no mesmo dia")
        if s not in turns and len(set(times))!=len(times):
            issues_today.append("Horários coincidentes: conferir origem")
        row, pattern, params, entry = rules if rules else ({}, {}, {}, None)
        plan = pattern.get(d.isoweekday(),[]) if active and s not in holidays else []
        label = holidays.get(s) or ("Jornada" if plan else "Folga")
        mode = row["mode"] if rules else None
        has_notice = bool(notice and notice["start"]<=s and active)
        detail = {}
        if mode==ROTATION:
            rotation_report=True
            detail["rotation_anchor"]=params["anchor"]
            detail["rotation_day"]="plantao" if s in turns else "folga" if s in rotation_rests else "fora_do_vinculo"
        if s in unassigned or s in night_issues or mode=="overnight":
            night_report=True
            issues_today.extend(sorted(night_issues.get(s,())))
            if s in unassigned:
                detail["unassigned_punches"]=[punch_ref(item,True) for item in sorted(unassigned[s])]
        if s in turns:
            shift=turns[s]
            actual=sorted(punches,key=lambda item:event_for(item).utc)
            refs=[punch_ref(item,True) for item in actual]
            nominal=shift.nominal
            expected=sum(b-a for a,b in zip(nominal[::2],nominal[1::2])) if s not in holidays else 0
            label=holidays.get(s) or ("Plantão · escala 12×36" if mode==ROTATION else "Turno com virada" if shift.offsets[-1] else "Jornada")
            next_day=date.fromordinal(d.toordinal()+1).isoformat() if d<date.max else None
            disabled=bool(issues_today)
            if mode==ROTATION and s in holidays:
                issues_today.append("Plantão 12×36 em feriado; revisar a regra aplicável antes de apurar")
                disabled=True
            if shift.offsets[-1] and (not next_day or
                    (employee["dismissed"] and employee["dismissed"]<next_day) or
                    next_day in holidays or (next_day and absence_on(next_day)) or
                    (notice and notice["start"]<=next_day if next_day else False)):
                issues_today.append("Turno cruza data com término ou ocorrência; não apurar automaticamente")
                disabled=True
            if has_notice:
                shift_label="plantão 12×36" if mode==ROTATION else "turno com virada"
                issues_today.append(f"Aviso prévio em {shift_label}; não apurar automaticamente")
                disabled=True
            if absence:
                shift_label="plantão 12×36" if mode==ROTATION else "turno com virada"
                issues_today.append(f"Ocorrência no {shift_label}; não apurar automaticamente")
                disabled=True
            result,checks=tally(shift,[event_for(item) for item in actual],row["tolerance_in"],row["tolerance_out"],
                                expected=expected,disabled=disabled,reference=s not in holidays,checked_at=checked_at)
            issues_today.extend(checks)
            if s in allowances:
                detail["allowance"]=apply_allowance(result,allowances[s],blocked=bool(issues_today or has_notice or absence))
            issues.extend(f"{s}: {issue}" for issue in issues_today)
            days.append(dict(day=s,label=label,schedule=row["name"],planned=shift.times,punches=refs,issues=issues_today,
                             regime=mode,planned_day_offsets=shift.offsets,timezone=shift.timezone,**detail,**result))
            continue
        if mode or has_notice:
            extended = True
            detail["regime"] = mode or "fixed"
            if active and mode:
                week_keys=weeks[week_window(d)[0]] if mode=="day_worker" else []
                next_effective=next((r["effective"] for r,_,_ in records if r["effective"]>row["effective"]),None)
                candidates=[key for key in week_keys if employee["admitted"]<=key and
                            (not employee["dismissed"] or key<=employee["dismissed"]) and
                            row["effective"]<=key and (not next_effective or key<next_effective)]
                plan, rule_label=resolve(d,mode,params,pattern,bool(times),len(candidates))
                if mode==ROTATION:
                    label=holidays.get(s) or "Folga · escala 12×36"
                elif rule_label:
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
        nominal = entry.get("nominal_minutes") if entry and plan else None
        contractual = nominal or sum(minute(b)-minute(a) for a,b in zip(plan[::2],plan[1::2]))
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
        notice_applies = has_notice and not absence
        if nominal or notice_applies:
            credit = min(credit_cap,max(0,contractual-result["worked"]))
            balance = result["worked"]+credit-contractual
            result.update(expected=contractual,balance=balance,extra=max(0,balance))
            if notice_applies:
                detail["notice_credit"]=credit
        if absence and absence["kind"]=="vacation":
            result = calc([],[],0,0); label="Férias"
        elif absence:
            label="Ausência justificada"
            result.update(balance=max(result["balance"],0),late=0,early=0)
        if result["inconsistent"] or ((mode or has_notice) and len(times)%2):
            issues_today.append("Quantidade ímpar de marcações")
        if mode==ROTATION and s in unassigned:
            result["inconsistent"]=True
        if s in allowances:
            detail["allowance"]=apply_allowance(result,allowances[s],blocked=bool(issues_today or has_notice or absence))
        if issues_today:
            issues.extend(f"{s}: {issue}" for issue in issues_today)
        days.append(dict(day=s,label=label,schedule=row["name"] if rules else None,planned=plan,
                         punches=refs,issues=issues_today,**detail,**result))
    totals={k:sum(d[k] for d in days) for k in ("expected","worked","balance","extra","late","early")}
    snapshot=dict(version=1,scope="Conferência · jornada fixa diurna",month=month,company=company["name"],
                  employee=employee["name"],identifier=employee["identifier"],days=days,totals=totals,issues=issues)
    if extended:
        snapshot.update(version=2,scope="Conferência · jornadas diurnas e regras por vigência")
    if night_report:
        snapshot.update(version=3,scope="Conferência · jornadas por vigência com virada de dia")
    if allowances:
        snapshot.update(version=4,scope=snapshot["scope"]+" · abonos por dia")
    if rotation_report:
        snapshot.update(version=5,scope="Conferência · escala 12×36 por vigência"+(" · abonos por dia" if allowances else ""))
    serial=json.dumps(snapshot,sort_keys=True,ensure_ascii=False,separators=(",",":"))
    return snapshot,serial,hashlib.sha256(serial.encode()).hexdigest()
