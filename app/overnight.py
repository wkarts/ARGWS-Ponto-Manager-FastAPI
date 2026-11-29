"""Explicit civil-day shift ownership and elapsed UTC minutes for cross-day schedules."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .timecard import minute


def now_utc():
    return datetime.now(timezone.utc)


def points(times, offsets):
    return [minute(hm)+1440*offset for hm,offset in zip(times,offsets)]


def relative(day, local):
    return (local.date()-day).days*1440+local.hour*60+local.minute


def local_instant(naive, zone):
    """A configured or implicit civil time has no instant during a gap/fold."""
    a=naive.replace(tzinfo=zone,fold=0)
    b=naive.replace(tzinfo=zone,fold=1)
    if a.utcoffset()!=b.utcoffset() or a.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None)!=naive:
        return None
    return a.astimezone(timezone.utc)


@dataclass(frozen=True)
class Event:
    civil: datetime  # Persisted device-local day/time, including the clock face of an implicit AFD record.
    utc: datetime
    zone: str
    unique: bool


def from_punch(raw_stamp, zone_name, explicit):
    zone=ZoneInfo(zone_name)
    stamp=datetime.fromisoformat(raw_stamp)
    wall=stamp.astimezone(zone)
    civil=(wall if explicit else stamp).replace(tzinfo=None)
    unique=explicit or local_instant(civil,zone)==stamp.astimezone(timezone.utc)
    return Event(civil,stamp.astimezone(timezone.utc),zone_name,unique)


@dataclass(frozen=True)
class Shift:
    anchor: date
    times: list[str]
    offsets: list[int]
    timezone: str
    margin: int

    @property
    def nominal(self):
        return points(self.times,self.offsets)

    @property
    def first(self):
        return max(0,self.nominal[0]-self.margin)

    @property
    def last(self):
        return min(2879,self.nominal[-1]+self.margin)

    def matches(self, event):
        point=relative(self.anchor,event.civil)
        return self.first<=point<=self.last

    def instant(self, point):
        try:
            wall=datetime.combine(self.anchor,time())+timedelta(minutes=point)
            return local_instant(wall,ZoneInfo(self.timezone))
        except OverflowError:
            return None


def distribute(shifts, plans, punches, event_for, rotation_rests=()):
    """Attach once, or leave unallocated with a blocking issue, independently of scan order."""
    anchored={}
    problems={}
    rejected={}
    windows={}
    for key,shift in shifts.items():
        for offset in range(shift.first//1440,shift.last//1440+1):
            ordinal=shift.anchor.toordinal()+offset
            if 1<=ordinal<=date.max.toordinal():
                windows.setdefault(date.fromordinal(ordinal).isoformat(),[]).append(key)
    for day,items in punches.items():
        for item in items:
            event=event_for(item)
            candidates=[key for key in windows.get(day,()) if shifts[key].matches(event)]
            anchor_for_day=shifts.get(day)
            planned=plans.get(day,[])
            # A daytime employee assignment owns a separate, explicit planned window.
            civil_min=event.civil.hour*60+event.civil.minute
            day_candidate=bool(not anchor_for_day and planned and
                               max(0,minute(planned[0])-120)<=civil_min<=min(1439,minute(planned[-1])+120))
            if len(candidates)==1 and not day_candidate:
                key=candidates[0]
                anchored.setdefault(key,[]).append(item)
                if event.zone!=shifts[key].timezone or not event.unique:
                    problems.setdefault(key,set()).add("Batida com fuso divergente ou hora local ambígua no turno")
                continue
            if (not candidates and not anchor_for_day and day not in rotation_rests
                    and (day_candidate or not windows.get(day))):
                anchored.setdefault(day,[]).append(item)
                continue
            message=("Batida disputa duas janelas de jornada; atribuição não efetuada" if candidates else
                     "Batida em folga da escala 12×36; atribuição não efetuada" if day in rotation_rests else
                     "Batida fora da janela do turno; atribuição não efetuada")
            # An unrelated punch later on a rotation rest day is a pending civil-day
            # record, not reason to invalidate the already-paired previous plantão.
            affected=set(candidates) or (set() if day in rotation_rests else set(windows.get(day,())))
            for key in affected | {day}:
                problems.setdefault(key,set()).add(message)
            # For display/audit only; never hand this record to an adjacent day's calculator.
            rejected.setdefault(day,[]).append(item)
    return anchored,problems,rejected


def tally(shift, events, t_in, t_out, *, expected, disabled=False, reference=True, checked_at=None):
    """Expected is nominal contractual time; worked and timing differences use real elapsed time."""
    events=sorted(events,key=lambda e:e.utc)
    nominal=shift.nominal
    issues=[]
    planned=[shift.instant(p) for p in nominal]
    until=shift.instant(shift.last)
    if until is None or any(x is None for x in planned):
        issues.append("Horário previsto ou fim da janela ambíguo/inexistente no fuso do turno")
    if until and (events or expected) and checked_at is not None and checked_at<until+timedelta(minutes=1):
        issues.append("Janela de registro do turno ainda não terminou")
    if len({e.utc for e in events})!=len(events):
        issues.append("Marcações coincidentes no turno")
    if len(events) not in (0,len(nominal)):
        issues.append("Quantidade de marcações não corresponde aos períodos previstos do turno")
    if not all(e.unique and e.zone==shift.timezone for e in events):
        disabled=True
    invalid=bool(issues) or disabled
    worked=0 if invalid else sum(int((b.utc-a.utc).total_seconds()//60) for a,b in zip(events[::2],events[1::2]))
    late=early=0
    if reference and not invalid and events and expected:
        late=max(0,int((events[0].utc-planned[0]).total_seconds()//60))
        early=max(0,int((planned[-1]-events[-1].utc).total_seconds()//60))
    balance=worked-expected
    return dict(expected=expected,worked=worked,balance=balance,extra=max(0,balance),
                late=late if late>t_in else 0,early=early if early>t_out else 0,inconsistent=invalid),issues
