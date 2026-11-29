import time
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import bootstrap
from .afd import LIMIT, InvalidAfd, persist
from .auth import DUMMY, check_password
from .config import Config
from .db import connect, initialize
from .worker import enqueue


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
        yield

    app = FastAPI(title="Ponto Manager Web", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    basic = HTTPBasic(auto_error=False)
    static = Path(__file__).parent / "static"
    app.mount("/assets", StaticFiles(directory=static / "assets", check_dir=False), name="assets")
    challenge = {"WWW-Authenticate": 'Basic realm="Ponto Manager Web"'}

    @app.middleware("http")
    async def protections(request, call):
        if request.method in {"POST", "PATCH", "PUT", "DELETE"} and request.headers.get("sec-fetch-site") not in (None, "same-origin"):
            return Response(status_code=403)
        if request.method in {"POST", "PATCH", "PUT", "DELETE"}:
            length = request.headers.get("content-length")
            if length is None:
                return Response(status_code=411)
            if not length.isdigit() or int(length) > LIMIT:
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

    def actor(credentials: HTTPBasicCredentials | None = Depends(basic)):
        if not credentials:
            raise HTTPException(401, "Autenticação necessária", headers=challenge)
        with connect(config.database) as db:
            account = db.execute("SELECT * FROM account WHERE username=?", (credentials.username,)).fetchone()
        valid = check_password(credentials.password, account["password_hash"] if account else DUMMY)
        if not (account and valid):
            raise HTTPException(401, "Credencial inválida", headers=challenge)
        return account

    def authorize(db, user, company_id, write=False):
        role = db.execute("SELECT role FROM membership WHERE username=? AND company_id=?", (user["username"], company_id)).fetchone()
        can_write = bool(user["administrator"] or (role and role["role"] == "operator"))
        if not (can_write or (role and not write)):
            raise HTTPException(404, "Recurso indisponível")
        return can_write

    def device_for(db, user, device_id, write=False):
        device = db.execute("SELECT * FROM device WHERE id=?", (device_id,)).fetchone()
        if not device:
            raise HTTPException(404, "Recurso indisponível")
        authorize(db, user, device["company_id"], write)
        return device

    app.include_router(bootstrap.router(config))

    @app.get("/", dependencies=[Depends(bootstrap.before_home(config))])
    def home(user=Depends(actor)):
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
            rows = db.execute("""SELECT c.id,c.name FROM company c
                WHERE ? OR EXISTS(SELECT 1 FROM membership m WHERE m.company_id=c.id AND m.username=?)
                ORDER BY c.name""", (user["administrator"], user["username"])).fetchall()
            return {"companies": [dict(row) for row in rows], "administrator": bool(user["administrator"])}

    @app.get("/api/v1/companies/{company_id}/devices")
    def devices(company_id: int, user=Depends(actor)):
        with connect(config.database) as db:
            can_write = authorize(db, user, company_id)
            return [dict(r, can_write=can_write) for r in db.execute("""SELECT id,name,timezone,last_nsr,interval_seconds,
                    connector_uuid IS NOT NULL AND ? AS connected FROM device WHERE company_id=? ORDER BY name""",
                    (bool(config.connector_url and config.connector_key), company_id))]

    @app.get("/api/v1/devices/{device_id}/marks")
    def marks(device_id: int, day: date | None = None, after_nsr: int = 0, user=Depends(actor)):
        with connect(config.database) as db:
            device_for(db, user, device_id)
            return [dict(r) for r in db.execute("""SELECT nsr,worker,occurred_at,local_day,
                (SELECT decision FROM review r WHERE r.device_id=m.device_id AND r.nsr=m.nsr ORDER BY r.id DESC LIMIT 1) AS decision
                FROM mark m WHERE device_id=? AND (? IS NULL OR local_day=?) AND nsr>? ORDER BY nsr LIMIT 500""",
                (device_id, day.isoformat() if day else None, day.isoformat() if day else None, after_nsr))]

    @app.post("/api/v1/devices/{device_id}/marks/{nsr}/review", status_code=201)
    def review(device_id: int, nsr: int, data: Review, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            device_for(db, user, device_id, True)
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
            device_for(db, user, device_id)
            row = db.execute("SELECT original,sha256 FROM afd WHERE device_id=? AND id=?", (device_id, afd_id)).fetchone()
            if not row:
                raise HTTPException(404, "Arquivo indisponível")
            return Response(row["original"], media_type="application/octet-stream",
                 headers={"Content-Disposition": f'attachment; filename="AFD-{afd_id}.txt"', "X-Content-SHA256": row["sha256"]})

    @app.post("/api/v1/devices/{device_id}/afd", status_code=201)
    async def import_afd(device_id: int, request: Request, user=Depends(actor)):
        from starlette.concurrency import run_in_threadpool

        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415, "Envie o AFD como application/octet-stream")
        def check_access():
            with connect(config.database) as db:
                device_for(db, user, device_id, True)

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
                return persist(db, device, request.headers.get("x-afd-filename", "afd.txt"), bytes(buf), user["username"])

        try:
            return await run_in_threadpool(save)
        except InvalidAfd as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/v1/devices/{device_id}/collect", status_code=202)
    def collect(device_id: int, user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            device = device_for(db, user, device_id, True)
            if not (device["connector_uuid"] and config.connector_url and config.connector_key):
                raise HTTPException(409, "Configure o vínculo e o Conector")
            return {"id": enqueue(db, device_id, user["username"], int(time.time()))}

    @app.get("/api/v1/devices/{device_id}/jobs")
    def jobs(device_id: int, user=Depends(actor)):
        with connect(config.database) as db:
            device_for(db, user, device_id)
            return [dict(r) for r in db.execute("""SELECT id,status,attempts,error,notice,afd_id,created_at
                    FROM job WHERE device_id=? ORDER BY id DESC LIMIT 100""", (device_id,))]

    from .timecard_api import router
    app.include_router(router(config,actor,authorize))

    from .admin import admin_router
    app.include_router(admin_router(config,actor))

    from .organization_api import organization_router
    app.include_router(organization_router(config,actor,authorize))

    return app


app = create_app()
