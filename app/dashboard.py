"""Resumo local de operação. Nunca pede atividade real ao Conector/REP."""
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException

from .db import connect
from .establishments import authorize_company

MAX_DAYS = 62
JOBS = ("pending", "running", "done", "failed")
MARKS = ("unreviewed", "accepted", "ignored")


def _now():
    return datetime.now(timezone.utc)


def _range(start, end, today):
    if start is None and end is None:
        return today - timedelta(days=6), today
    if start is None or end is None:
        raise HTTPException(422, "Informe a data inicial e a final.")
    if end < start or (end-start).days >= MAX_DAYS or end > today:
        raise HTTPException(422, f"Escolha até {MAX_DAYS} dias, sem datas futuras.")
    return start,end


def _series(db, company_id, start, end):
    days = {(start+timedelta(days=i)).isoformat(): {"day": (start+timedelta(days=i)).isoformat(),
            "marks": 0, "afd_receipts": 0, "requests": 0} for i in range((end-start).days+1)}
    by_review = dict.fromkeys(MARKS,0)
    limits = (company_id,start.isoformat(),end.isoformat())
    utc_limits = (company_id,start.isoformat(),(end+timedelta(days=1)).isoformat())

    for row in db.execute("""SELECT m.local_day AS day,COUNT(*) AS count,
        CASE (SELECT r.decision FROM review r WHERE r.device_id=m.device_id AND r.nsr=m.nsr ORDER BY r.id DESC LIMIT 1)
          WHEN 'accept' THEN 'accepted' WHEN 'ignore' THEN 'ignored' ELSE 'unreviewed' END AS review
        FROM device d JOIN mark m ON m.device_id=d.id
        WHERE d.company_id=? AND m.local_day BETWEEN ? AND ?
        GROUP BY m.local_day,review""",limits):
        days[row["day"]]["marks"] += row["count"]
        by_review[row["review"]] += row["count"]
    origins = {"upload":0,"connector":0}
    for row in db.execute("""SELECT substr(p.received_at,1,10) AS day,p.origin,COUNT(*) AS count
          FROM device d JOIN afd a ON a.device_id=d.id JOIN afd_receipt p ON p.afd_id=a.id
          WHERE d.company_id=? AND p.received_at>=? AND p.received_at<? GROUP BY day,p.origin""",utc_limits):
        origins[row["origin"]] += row["count"]
        days[row["day"]]["afd_receipts"] += row["count"]
    unique = db.execute("""SELECT COUNT(DISTINCT a.id) FROM device d JOIN afd a ON a.device_id=d.id
        JOIN afd_receipt p ON p.afd_id=a.id WHERE d.company_id=? AND p.received_at>=? AND p.received_at<?""",utc_limits).fetchone()[0]
    jobs = dict.fromkeys(JOBS,0)
    done_without_file = 0
    for row in db.execute("""SELECT substr(j.created_at,1,10) AS day,j.status,COUNT(*) AS count,
        SUM(CASE WHEN j.status='done' AND j.afd_id IS NULL THEN 1 ELSE 0 END) AS without_file
        FROM device d JOIN job j ON j.device_id=d.id
        WHERE d.company_id=? AND j.created_at>=? AND j.created_at<? GROUP BY day,j.status""",utc_limits):
        days[row["day"]]["requests"] += row["count"]
        jobs[row["status"]] += row["count"]
        done_without_file += row["without_file"]
    recent = db.execute("""SELECT j.status,j.created_at FROM device d JOIN job j ON j.device_id=d.id
        WHERE d.company_id=? AND j.created_at>=? AND j.created_at<? ORDER BY j.created_at DESC,j.id DESC LIMIT 1""",utc_limits).fetchone()
    return (list(days.values()),
            {"total":sum(by_review.values()),**by_review},
            {"files":unique,"receipts":sum(origins.values()),"origins":origins},
            {"total":sum(jobs.values()),**jobs,"done_without_file":done_without_file,"last_request":dict(recent) if recent else None})


def summary(db, company_id, start=None, end=None):
    now = _now()
    start,end = _range(start,end,now.date())
    device = db.execute("""SELECT COUNT(*) AS registered,
        COUNT(DISTINCT connector_uuid) AS linked
        FROM device WHERE company_id=?""",(company_id,)).fetchone()
    queue = db.execute("""SELECT COUNT(CASE WHEN j.status='pending' THEN 1 END) AS pending,
        COUNT(CASE WHEN j.status='running' THEN 1 END) AS running,
        COUNT(CASE WHEN j.status='running' AND j.lease_until<=? THEN 1 END) AS expired
        FROM device d JOIN job j ON j.device_id=d.id WHERE d.company_id=? AND j.status IN ('pending','running')""",
        (int(now.timestamp()),company_id)).fetchone()
    series,marks,files,coletas = _series(db,company_id,start,end)
    receiver = dict(db.execute("""SELECT COUNT(*) AS establishments, COUNT(r.establishment_id) AS enabled
        FROM establishment s LEFT JOIN establishment_receiver r ON r.establishment_id=s.id
        WHERE s.company_id=?""",(company_id,)).fetchone())
    receiver["last_delivery"] = db.execute("""SELECT MAX(x.accepted_at) FROM connector_push_delivery x
        JOIN establishment s ON s.id=x.establishment_id AND s.company_id=x.company_id
        WHERE s.company_id=?""",(company_id,)).fetchone()[0]
    availability = ("not_configured" if not receiver["enabled"] else
                    "received" if receiver["last_delivery"] else "awaiting_delivery")
    missing = []
    if not marks["total"]:
        missing.append("marks")
    if not files["receipts"]:
        missing.append("afd_receipts")
    if not coletas["total"]:
        missing.append("collection_requests")
    return {"period":{"start":start.isoformat(),"end":end.isoformat(),"max_days":MAX_DAYS,"today_utc":now.date().isoformat()},
            "marks":marks,"afd":files,"collections":coletas,"equipment":dict(device),
            "connector_configuration":availability,"receiver":receiver,"legacy_queue":dict(queue),"missing":missing,"daily":series}


def dashboard_router(config, actor, _authorize=None):
    api = APIRouter(prefix="/api/v1/companies/{company_id}")

    @api.get("/dashboard")
    def dashboard(company_id:int,start:date|None=None,end:date|None=None,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            authorize_company(db,user,company_id)
            if not db.execute("SELECT 1 FROM company WHERE id=?", (company_id,)).fetchone():
                raise HTTPException(404,"Empresa indisponível")
            return summary(db,company_id,start,end)

    return api
