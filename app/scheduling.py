"""Rules for explicit employee assignments. No default regime inference."""
import json
import sqlite3
from datetime import date
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, HTTPException
from pydantic import Field, StringConstraints, model_validator

from .db import connect
from .timecard import Day, HM, Input, Schedule, TEXT, minute
from .overnight import points

ROTATION = "rotation_12x36"


class CivilHours(Input):
    times: list[HM] = Field(min_length=2, max_length=4)
    offsets: list[Annotated[int,Field(strict=True,ge=0,le=1)]] = Field(min_length=2, max_length=4)

    @model_validator(mode="after")
    def chronological(self):
        p=points(self.times,self.offsets)
        if (len(self.times) not in (2,4) or len(self.times)!=len(self.offsets) or self.offsets[0]!=0 or
                sorted(set(p))!=p or p[-1]-p[0]>=1440):
            raise ValueError("Informe um ou dois pares estritamente em ordem, iniciados em D e com menos de 24h.")
        return self


class NightDay(CivilHours):
    weekday: int = Field(ge=1, le=7)


class NominalDay(Day):
    """A declared load is independent of the civil attendance clock."""
    nominal_minutes: int | None = Field(default=None,strict=True,ge=0,le=1440)


class AdvancedSchedule(Schedule):
    mode: Literal["weekly", "monthly_rest", "day_worker", "overnight", "rotation_12x36"]
    days: list[NominalDay | NightDay] = Field(default_factory=list, max_length=7)
    timezone: Annotated[str, StringConstraints(max_length=80)] | None = None
    margin: int | None = Field(default=None,ge=0,le=180)
    rest_weekday: int | None = Field(default=None, ge=1, le=7)
    rests: int | None = Field(default=None, ge=1, le=4)
    alternate: bool = False
    weekly_limit: int | None = Field(default=None, ge=1, le=7)
    anchor: date | None = None
    rotation: CivilHours | None = None

    @model_validator(mode="after")
    def coherent(self):
        if self.mode in ("overnight", ROTATION):
            if not self.timezone or self.margin is None:
                raise ValueError("O regime requer fuso IANA e margem de registro em minutos.")
            try:
                ZoneInfo(self.timezone)
            except (ZoneInfoNotFoundError,ValueError):
                raise ValueError("Fuso IANA inválido") from None
        elif self.timezone is not None or self.margin is not None:
            raise ValueError("Fuso e margem são exclusivos dos turnos com virada e da escala 12×36.")
        if self.mode == ROTATION:
            if self.days or self.anchor is None or self.anchor > self.effective or self.rotation is None:
                raise ValueError("A escala 12×36 usa um plantão de referência na vigência ou anterior, sem grade semanal.")
            turn = points(self.rotation.times,self.rotation.offsets)
            if turn[-1]-turn[0] != 720:
                raise ValueError("A primeira entrada e a última saída devem abranger 12 horas na escala 12×36.")
        elif not self.days or self.anchor is not None or self.rotation is not None:
            raise ValueError("Informe uma grade semanal sem parâmetros de escala 12×36.")
        if self.mode=="overnight":
            if any(not isinstance(d,NightDay) for d in self.days) or not any(d.offsets[-1]==1 for d in self.days):
                raise ValueError("Turno com virada requer indicação D/D+1 em todos os horários e ao menos uma virada.")
            # Adjacent rules from different vigências are checked on actual dates at reconciliation.
            p={d.weekday:points(d.times,d.offsets) for d in self.days}
            days=sorted(p)
            for i,current in enumerate(days):
                nxt=days[(i+1)%len(days)]
                distance=(nxt-current)%7 or 7
                if p[current][-1]+self.margin >= distance*1440+p[nxt][0]-self.margin:
                    raise ValueError("Janelas de registro dos turnos se sobrepõem; diminua a margem ou ajuste a grade.")
        elif any(isinstance(d,NightDay) for d in self.days):
            raise ValueError("Indicação D/D+1 na grade semanal é exclusiva do modo com virada.")
        if self.mode == "monthly_rest":
            if self.rest_weekday not in {d.weekday for d in self.days} or self.rests is None:
                raise ValueError("Selecione um dia previsto e a quantidade de folgas mensais.")
        elif self.rests is not None or self.rest_weekday is not None or self.alternate:
            raise ValueError("Parâmetros mensais fora do regime de folgas mensais.")
        if (self.mode == "day_worker") != (self.weekly_limit is not None):
            raise ValueError("O limite semanal é exclusivo e obrigatório para diarista.")
        return self


class Notice(Input):
    start: date
    end: date
    work_through: date | None = None
    arrangement: Literal["paid_release", "worked", "reduce_start", "reduce_end"]
    reason: TEXT

    @model_validator(mode="after")
    def coherent(self):
        if self.end < self.start:
            raise ValueError("Término anterior ao início")
        if self.arrangement == "paid_release":
            if self.work_through is not None:
                raise ValueError("Dispensa integral não tem último dia de trabalho")
        elif self.work_through is None or not self.start <= self.work_through <= self.end:
            raise ValueError("Informe o último dia de trabalho dentro do período")
        return self


def mount(api, config, actor, scope, person):
    @api.get("/people/{employee_id}/schedule-history")
    def history(company_id:int, employee_id:int, user=Depends(actor)):
        with connect(config.database) as db:
            scope(db,user,company_id); person(db,company_id,employee_id)
            rows = db.execute("""SELECT s.*,x.mode,x.parameters FROM fixed_schedule s
                            LEFT JOIN schedule_extension x ON x.schedule_id=s.id
                            WHERE s.employee_id=? ORDER BY effective DESC""",(employee_id,))
            rules = [dict(id=r["id"],name=r["name"],effective=r["effective"],days=json.loads(r["days"]),
                          tolerance_in=r["tolerance_in"],tolerance_out=r["tolerance_out"],
                          mode=r["mode"] or "fixed", **json.loads(r["parameters"] or "{}")) for r in rows]
            notice = db.execute("SELECT * FROM schedule_notice WHERE employee_id=?", (employee_id,)).fetchone()
            return {"schedules":rules, "notice":dict(notice) if notice else None}

    @api.post("/people/{employee_id}/schedule-rules",status_code=201)
    def add(company_id:int, employee_id:int, data:AdvancedSchedule, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            scope(db,user,company_id,True); e=person(db,company_id,employee_id)
            start = data.effective.isoformat()
            if start < e["admitted"] or e["dismissed"] and start > e["dismissed"]:
                raise HTTPException(422,"Vigência fora do vínculo.")
            try:
                key = db.execute("""INSERT INTO fixed_schedule(employee_id,effective,name,days,tolerance_in,tolerance_out,actor)
                  VALUES (?,?,?,?,?,?,?)""",(employee_id,start,data.name,json.dumps([d.model_dump(exclude_none=True) for d in data.days]),
                                              data.tolerance_in,data.tolerance_out,user["username"])).lastrowid
            except sqlite3.IntegrityError:
                raise HTTPException(409,"Já existe jornada com essa vigência")
            params = data.model_dump(mode="json",include={"rest_weekday","rests","alternate","weekly_limit","timezone","margin","anchor","rotation"},exclude_none=True)
            db.execute("INSERT INTO schedule_extension VALUES (?,?,?)",(key,data.mode,json.dumps(params)))
            return {"id":key}

    @api.post("/people/{employee_id}/schedule-notice",status_code=201)
    def add_notice(company_id:int, employee_id:int, data:Notice, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            scope(db,user,company_id,True); e=person(db,company_id,employee_id)
            start,end=data.start.isoformat(),data.end.isoformat()
            if start < e["admitted"] or (e["dismissed"] and end != e["dismissed"]):
                raise HTTPException(422,"Confira admissão e término do vínculo antes de registrar o aviso.")
            try:
                db.execute("""INSERT INTO schedule_notice(employee_id,start,"end",work_through,arrangement,reason,actor)
                    VALUES (?,?,?,?,?,?,?)""",(employee_id,start,end,data.work_through.isoformat() if data.work_through else None,
                    data.arrangement,data.reason,user["username"]))
            except sqlite3.IntegrityError:
                raise HTTPException(409,"Este vínculo já tem aviso registrado; não foi substituído.")
            return {"employee_id":employee_id}


def week_window(d):
    # Clamp at the limits allowed by the v1 ISO date type.
    return (max(1,d.toordinal()-d.weekday()), min(date.max.toordinal(),d.toordinal()+6-d.weekday()))


def rest_on(d, params):
    nth = (d.day-1)//7+1
    n = params["rests"]
    if not params.get("alternate"):
        return nth <= n
    return nth in {1:(2,),2:(2,4),3:(1,3,5),4:(1,2,3,4)}[n]


def resolve(d, mode, params, pattern, has_marks, week_worked):
    planned=pattern.get(d.isoweekday(),[])
    if mode=="monthly_rest" and not has_marks and d.isoweekday()==params["rest_weekday"] and rest_on(d,params):
        return [],"Folga mensal alternada" if params["alternate"] else "Folga mensal"
    if mode=="day_worker" and not has_marks and len(pattern)>params["weekly_limit"] and week_worked>=params["weekly_limit"]:
        return [],"Diarista: limite semanal atingido"
    return planned,None


def rotation_works(d, params):
    """A civil date never switches parity at the turn of a week or a month."""
    return (d-date.fromisoformat(params["anchor"])).days % 2 == 0


def notice_plan(n, s, plan):
    """Return adjusted endpoints and credit ceiling; contractual minutes remain unchanged."""
    if s>n["end"]:
        return [],0,"Após término do aviso prévio",None
    if not n["work_through"] or s>n["work_through"]:
        return [],1440,"Aviso prévio: dispensa remunerada",None
    if n["arrangement"] not in ("reduce_start","reduce_end") or not plan:
        return plan,0,None,None
    at_start=n["arrangement"]=="reduce_start"
    index=0 if at_start else -1
    point=minute(plan[index])+(120 if at_start else -120)
    if not (minute(plan[0]) < point < minute(plan[1]) if at_start else minute(plan[-2]) < point < minute(plan[-1])):
        return plan,0,None,"Redução do aviso cruza um intervalo; revisar sem calcular abono"
    adjusted=list(plan)
    adjusted[index]=f"{point//60:02d}:{point%60:02d}"
    return adjusted,120,"Aviso prévio: redução de 2 horas",None
