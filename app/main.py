import time
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import bootstrap, web_session
from .afd import LIMIT, InvalidAfd, persist
from .object_store import ObjectIntegrityError, ObjectUnavailable, read_file
from .config import Config
from . import operational_permissions as op
from .db import connect, initialize
from . import establishments as units
from . import company_bridge as cb


class Review(BaseModel):
    decision: str = Field(pattern="^(accept|ignore)$")
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason", mode="before")
    @classmethod
    def strip_reason(cls, value):
        return value.strip() if isinstance(value, str) else value


def create_app(config=None):
    config = config or Config.from_env()

    @asynccontextmanager
    async def lifespan(app):
        initialize(config.database)
        objects = getattr(config.database, "objects", None)
        if objects:
            objects.check()
        yield

    app = FastAPI(title="Ponto Manager Web", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    @app.exception_handler(ObjectUnavailable)
    async def objects_unavailable(request, exc):
        return JSONResponse({"detail": "Armazenamento de arquivos indisponível."}, status_code=503)

    @app.exception_handler(ObjectIntegrityError)
    async def objects_integrity(request, exc):
        return JSONResponse({"detail": "A integridade do arquivo não pôde ser confirmada."}, status_code=409)

    static = Path(__file__).parent / "static"
    app.mount("/assets", StaticFiles(directory=static / "assets", check_dir=False), name="assets")

    @app.middleware("http")
    async def protections(request, call):
        if request.method in {"POST", "PATCH", "PUT", "DELETE"} and request.headers.get("sec-fetch-site") not in (None, "same-origin"):
            return Response(status_code=403)
        if request.method in {"POST", "PATCH", "PUT", "DELETE"}:
            length = request.headers.get("content-length")
            if length is None:
                return Response(status_code=411)
            maximum = 4*((LIMIT+2)//3)+4096 if request.url.path in {"/api/v1/ponto-manager/conector/afd",cb.PREFIX+"/afd"} else LIMIT
            if not length.isdigit() or len(length)>12 or int(length)>maximum:
                return Response(status_code=413)
            if request.url.path.startswith("/api/v1/") and not request.url.path.endswith("/afd") and request.headers.get("content-type", "").split(";")[0] != "application/json":
                return Response(status_code=415)
            if request.headers.get("transfer-encoding"):
                return Response(status_code=400)
        response = await call(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers.setdefault("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        return response

    def actor(request: Request):
        return web_session.account_for_request(config,request)

    def authorize(db, user, company_id, write=False):
        role = db.execute("SELECT role FROM membership WHERE username=? AND company_id=?", (user["username"], company_id)).fetchone()
        can_write = bool(user["administrator"] or (role and role["role"] == "operator"))
        if not (can_write or (role and not write)):
            raise HTTPException(404, "Recurso indisponível")
        return can_write

    def device_for(db, user, device_id, write=False):
        return units.scope_device(db,user,device_id,write)

    from .dashboard import dashboard_router
    from .push_receiver import push_router
    app.include_router(dashboard_router(config,actor,authorize))
    app.include_router(push_router(config))
    from .push_commands import command_router
    app.include_router(command_router(config))
    from .bridge_rep import routers as bridge_routers, online_router
    for bridge in bridge_routers(config,actor):
        app.include_router(bridge)
    v3=dict(prefix=cb.PREFIX,known=cb.known,resolve=cb.resolve,company_scope=True)
    app.include_router(push_router(config,**v3))
    app.include_router(command_router(config,**v3))
    app.include_router(online_router(config,**dict(v3,prefix=cb.PREFIX+"/rep")))
    for bridge in cb.routers(config,actor):
        app.include_router(bridge)
    app.include_router(units.router(config,actor))
    app.include_router(bootstrap.router(config))
    app.include_router(web_session.router(config,actor))

    @app.get("/", dependencies=[Depends(bootstrap.before_home(config))])
    def home(request:Request):
        try:
            actor(request)
        except HTTPException as exc:
            if exc.status_code==401 and web_session.pref_browser_login(request):
                return RedirectResponse("/login",status_code=303)
            raise
        page = static / "index.html"
        if not page.is_file():
            raise HTTPException(503, "Interface não compilada")
        return FileResponse(page)

    @app.get("/health/live")
    def liveness():
        return {"status": "ok"}

    @app.get("/api/v1/companies")
    def companies(user=Depends(actor)):
        with connect(config.database) as db:
            rows = db.execute("""SELECT c.id,c.name,(? <> 0 OR EXISTS(SELECT 1 FROM membership m WHERE m.company_id=c.id AND m.username=?)) AS whole_company
                FROM company c WHERE ? <> 0 OR EXISTS(SELECT 1 FROM membership m WHERE m.company_id=c.id AND m.username=?)
                OR EXISTS (SELECT 1 FROM establishment e JOIN establishment_grant g ON g.establishment_id=e.id
                    WHERE e.company_id=c.id AND g.username=?) ORDER BY c.name""", (user["administrator"],user["username"],user["administrator"],user["username"],user["username"]))
            return {"companies": [dict(row,whole_company=bool(row["whole_company"])) for row in rows], "administrator": bool(user["administrator"])}

    def visible_units(db,user,cid):
        companies=db.execute("SELECT id FROM company WHERE id=?",(cid,)).fetchone()
        visible=units.permitted_establishments(db,user,cid)
        whole=bool(user["administrator"] or db.execute("SELECT 1 FROM membership WHERE username=? AND company_id=?",(user["username"],cid)).fetchone())
        if not companies or not (whole or visible):raise HTTPException(404,"Recurso indisponível")
        return whole,visible

    @app.get("/api/v1/companies/{company_id}/establishments")
    def establishments(company_id:int,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            whole,rows=visible_units(db,user,company_id)
            return {"whole_company":whole,"establishments":[dict(id=r["id"],name=r["name"],
                is_headquarters=bool(r["is_headquarters"]),receiver_enabled=units.receiver_enabled(db,r["id"]),
                can_write=units.device_allowed(db,user,r["id"],write=True)) for r in rows]}

    @app.get("/api/v1/companies/{company_id}/devices")
    def devices(company_id: int, establishment_id:int|None=None, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            whole,rows=visible_units(db,user,company_id)
            available={r["id"] for r in rows}
            if establishment_id is not None and establishment_id not in available:
                raise HTTPException(404,"Estabelecimento indisponível")
            # Without explicit selection (old client), restrict to its allowed matrix, never all branches.
            eid=establishment_id if establishment_id is not None else next((r["id"] for r in rows if r["is_headquarters"]),None)
            if eid is None:return []
            allowed=units.device_allowed(db,user,eid,write=True)
            enabled=units.receiver_enabled(db,eid)
            company_bridge_enabled=cb.enabled(db,company_id)
            policy=op.choices(db,user,company_id,allowed)
            return [dict(r,can_write=allowed,can_receive=policy[op.RECEIVE],can_review=policy[op.TREAT],receiver_enabled=enabled,company_bridge_enabled=company_bridge_enabled) for r in db.execute("""SELECT id,name,timezone,last_nsr,establishment_id,
                 connector_uuid IS NOT NULL AS paired FROM device WHERE company_id=? AND establishment_id=? ORDER BY name""",(company_id,eid))]

    @app.get("/api/v1/devices/{device_id}/marks")
    def marks(device_id: int, day: date | None = None, after_nsr: int = 0, user=Depends(actor)):
        with connect(config.database) as db:
            device_for(db, user, device_id)
            return [dict(r) for r in db.execute("""SELECT nsr,worker,occurred_at,local_day,
                (SELECT decision FROM review r WHERE r.device_id=m.device_id AND r.nsr=m.nsr ORDER BY r.id DESC LIMIT 1) AS decision
                FROM mark m WHERE device_id=? AND (CAST(? AS TEXT) IS NULL OR local_day=?) AND nsr>? ORDER BY nsr LIMIT 500""",
                (device_id, day.isoformat() if day else None, day.isoformat() if day else None, after_nsr))]

    @app.post("/api/v1/devices/{device_id}/marks/{nsr}/review", status_code=201)
    def review(device_id: int, nsr: int, data: Review, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            d=device_for(db, user, device_id, True)
            op.require(db,user,d["company_id"],op.TREAT)
            if not db.execute("SELECT 1 FROM mark WHERE device_id=? AND nsr=?", (device_id, nsr)).fetchone():
                raise HTTPException(404, "Marcação indisponível")
            rid = db.execute("INSERT INTO review(device_id,nsr,decision,reason,actor) VALUES (?,?,?,?,?)",
                             (device_id, nsr, data.decision, data.reason, user["username"])).lastrowid
            return {"id": rid}

    @app.get("/api/v1/devices/{device_id}/marks/{nsr}/review")
    def reviews(device_id: int, nsr: int, user=Depends(actor)):
        with connect(config.database) as db:
            device_for(db, user, device_id)
            return [dict(r) for r in db.execute("SELECT decision,reason,actor,created_at FROM review WHERE device_id=? AND nsr=? ORDER BY id DESC LIMIT 100", (device_id, nsr))]

    @app.get("/api/v1/devices/{device_id}/afd")
    def afds(device_id: int, user=Depends(actor)):
        with connect(config.database) as db:
            device_for(db, user, device_id)
            return [dict(r) for r in db.execute("""SELECT a.id,p.filename,a.sha256,p.origin,p.actor,p.received_at AS created_at
                    FROM afd a JOIN afd_receipt p ON p.afd_id=a.id WHERE a.device_id=? ORDER BY a.id DESC,p.origin LIMIT 100""", (device_id,))]

    @app.get("/api/v1/devices/{device_id}/afd/{afd_id}")
    def afd_original(device_id: int, afd_id: int, user=Depends(actor)):
        with connect(config.database) as db:
            device = device_for(db, user, device_id)
            metadata = ",object_key,object_size" if hasattr(db, "objects") else ""
            row = db.execute(f"SELECT original,sha256{metadata} FROM afd WHERE device_id=? AND id=?", (device_id, afd_id)).fetchone()
            if not row:
                raise HTTPException(404, "Arquivo indisponível")
            raw = read_file(db, row, device["company_id"], "afd", "original")
            return Response(raw, media_type="application/octet-stream",
                 headers={"Content-Disposition": f'attachment; filename="AFD-{afd_id}.txt"', "X-Content-SHA256": row["sha256"]})

    @app.post("/api/v1/devices/{device_id}/afd", status_code=201)
    async def import_afd(device_id: int, request: Request, user=Depends(actor)):
        from starlette.concurrency import run_in_threadpool

        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415, "Envie o AFD como application/octet-stream")
        def check_access():
            with connect(config.database) as db:
                device=device_for(db, user, device_id, True)
                op.require(db,user,device["company_id"],op.RECEIVE)

        await run_in_threadpool(check_access)
        buf = bytearray()
        async for chunk in request.stream():
            if len(buf) + len(chunk) > LIMIT:
                raise HTTPException(413, "AFD acima de 8 MiB")
            buf.extend(chunk)

        def save():
            with connect(config.database) as db:
                db.execute("BEGIN IMMEDIATE")
                device = device_for(db, user, device_id, True)
                op.require(db,user,device["company_id"],op.RECEIVE)
                return persist(db, device, request.headers.get("x-afd-filename", "afd.txt"), bytes(buf), user["username"])

        try:
            return await run_in_threadpool(save)
        except InvalidAfd as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/v1/devices/{device_id}/inbox")
    def inbox(device_id:int,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            d=device_for(db,user,device_id)
            key=(d["establishment_id"],device_id,d["connector_uuid"])
            status=db.execute("""SELECT state,received_at FROM connector_push_status WHERE establishment_id=?
                      AND device_id=? AND rep_uid=?""",key).fetchone()
            recent=db.execute("""SELECT delivery_id,sha256,accepted_at,afd_id FROM connector_push_delivery WHERE establishment_id=?
                      AND device_id=? AND rep_uid=? ORDER BY accepted_at DESC,rowid DESC LIMIT 12""",key)
            return {"last_status":dict(status) if status else None,"deliveries":[dict(r) for r in recent]}

    @app.post("/api/v1/devices/{device_id}/collect", status_code=202)
    def collect(device_id: int, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            device = device_for(db, user, device_id, True)
            op.require(db,user,device["company_id"],op.RECEIVE)
            from .push_commands import enqueue_command
            command=enqueue_command(db,device,user["username"])
            return {"id":command}

    @app.get("/api/v1/devices/{device_id}/jobs")
    def jobs(device_id: int, user=Depends(actor)):
        with connect(config.database) as db:
            from .push_commands import command_history
            device_for(db, user, device_id)
            commands=command_history(db,device_id)
            history=[dict(r) for r in db.execute("""SELECT id,status,attempts,error,notice,afd_id,created_at
                    FROM job WHERE device_id=? ORDER BY id DESC LIMIT 100""", (device_id,))]
            return sorted(commands+history,key=lambda x:x["created_at"],reverse=True)[:100]

    from .timecard_api import router
    app.include_router(router(config,actor,authorize))

    from .admin import admin_router
    app.include_router(admin_router(config,actor))

    from .organization_api import organization_router
    app.include_router(organization_router(config,actor,authorize))

    return app


app = create_app()
