"""Local administrative operations; never disclose credentials or contact equipment."""
import json
import re
import sqlite3
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, SecretStr, model_validator
from .auth import hash_password
from . import operational_permissions as op
from .db import connect
from .timecard import Input, TEXT

SCHEMA = """
CREATE TABLE IF NOT EXISTS configuration_audit (
 id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL, entity TEXT NOT NULL,
 details TEXT NOT NULL, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


class Company(Input):
    name: TEXT


class Account(Input):
    username: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    password: SecretStr


class Password(Input):
    password: SecretStr


class Grant(Input):
    username: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    company_id: int = Field(gt=0)
    role: Literal["viewer","operator","none"]


class Device(Input):
    establishment_id: int = Field(gt=0)
    company_id: int = Field(gt=0)
    name: TEXT
    timezone: str = Field(default="America/Bahia",min_length=1,max_length=64)
    connector_uuid: UUID | None = None  # existing receiver-side wire identity
    connector_device_id: UUID | None = None  # authoritative local inventory identity
    interval_seconds: int = Field(default=0,ge=0,le=86400)

    @model_validator(mode="after")
    def valid(self):
        try:
            ZoneInfo(self.timezone)
        except (ValueError,ZoneInfoNotFoundError):
            raise ValueError("Fuso horário IANA inválido")
        if self.interval_seconds and (not (self.connector_uuid or self.connector_device_id) or self.interval_seconds<60):
            raise ValueError("Agendamento exige um UUID e intervalo mínimo de 60 segundos.")
        return self


class InventoryIdentity(Input):
    company_id: int = Field(gt=0)
    establishment_id: int = Field(gt=0)
    connector_device_id: UUID


class Interval(Input):
    interval_seconds: int = Field(ge=0,le=86400)


def admin_router(config,actor):
    api=APIRouter(prefix="/api/v1/admin")

    def admin(me=Depends(actor)):
        if not me["administrator"]: raise HTTPException(404,"Recurso indisponível")
        return me["username"]

    def audit(db,who,action,entity,details):
        db.execute("INSERT INTO configuration_audit(actor,action,entity,details) VALUES (?,?,?,?)",
                   (who,action,str(entity),json.dumps(details,ensure_ascii=False)))

    def passhash(secret):
        p=secret.get_secret_value()
        if not p.isascii() or not 14<=len(p)<=128:
            raise HTTPException(422,"Use uma senha ASCII de 14 a 128 caracteres.")
        return hash_password(p)

    @api.get("/configuration")
    def configuration(who=Depends(admin)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            tables={
                "companies":"SELECT id,name FROM company ORDER BY name",
                "users":"SELECT username,administrator FROM account ORDER BY username",
                "grants":"SELECT username,company_id,role FROM membership ORDER BY company_id,username",
                "devices":"""SELECT d.id,d.company_id,d.establishment_id,d.name,d.timezone,d.connector_uuid,
                    i.local_uuid AS connector_device_id,d.interval_seconds,d.last_nsr FROM device d
                    LEFT JOIN connector_device_identity i ON i.device_id=d.id ORDER BY d.company_id,d.name""",
            }
            return {**{k:[dict(x) for x in db.execute(q)] for k,q in tables.items()},
                    "operational_policies":op.list_policies(db)}

    @api.post("/companies",status_code=201)
    def company(data:Company,who=Depends(admin)):
        with connect(config.database) as db:
            try: key=db.execute("INSERT INTO company(name) VALUES (?)",(data.name,)).lastrowid
            except sqlite3.IntegrityError: raise HTTPException(409,"Empresa já cadastrada")
            audit(db,who,"company.create",key,{"name":data.name})
            return {"id":key}

    @api.post("/users",status_code=201)
    def user(data:Account,who=Depends(admin)):
        hashed=passhash(data.password)
        with connect(config.database) as db:
            try: db.execute("INSERT INTO account(username,password_hash) VALUES (?,?)",(data.username,hashed))
            except sqlite3.IntegrityError: raise HTTPException(409,"Usuário já cadastrado")
            audit(db,who,"account.create",data.username,{})
            return {"username":data.username}

    @api.post("/users/{username}/password")
    def rotate(username:str,data:Password,who=Depends(admin)):
        hashed=passhash(data.password)
        with connect(config.database) as db:
            if not db.execute("UPDATE account SET password_hash=? WHERE username=?",(hashed,username)).rowcount:
                raise HTTPException(404,"Usuário indisponível")
            audit(db,who,"account.password.rotate",username,{})
            return {"username":username}

    @api.post("/grants")
    def grant(data:Grant,who=Depends(admin)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            user=db.execute("SELECT administrator FROM account WHERE username=?",(data.username,)).fetchone()
            if not user or not db.execute("SELECT 1 FROM company WHERE id=?",(data.company_id,)).fetchone():
                raise HTTPException(404,"Usuário ou empresa indisponível")
            if user["administrator"]:
                raise HTTPException(422,"O administrador da instalação não depende de vínculo de empresa.")
            if data.role=="none":
                db.execute("DELETE FROM membership WHERE company_id=? AND username=?",(data.company_id,data.username))
            else:
                db.execute("""INSERT INTO membership(username,company_id,role) VALUES (?,?,?)
                   ON CONFLICT(username,company_id) DO UPDATE SET role=excluded.role""",(data.username,data.company_id,data.role))
            audit(db,who,"membership.set",data.username,{"company_id":data.company_id,"role":data.role})
            return {"role":data.role}

    @api.post("/operational-policy")
    def policy(data:op.Policy,who=Depends(admin)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            user=db.execute("SELECT administrator FROM account WHERE username=?",(data.username,)).fetchone()
            company=db.execute("SELECT 1 FROM company WHERE id=?",(data.company_id,)).fetchone()
            if user is None or company is None:
                raise HTTPException(404,"Usuário ou empresa indisponível")
            if user["administrator"]:
                raise HTTPException(422,"O administrador conserva o acesso de instalação.")
            before,after=op.set_policy(db,data)
            audit(db,who,"operational_policy.set",data.username,
                  {"company_id":data.company_id,"before":before,"rules":after})
            return {"company_id":data.company_id,"username":data.username,"rules":after}

    @api.post("/devices",status_code=201)
    def device(data:Device,who=Depends(admin)):
        with connect(config.database) as db:
            if not db.execute("SELECT 1 FROM establishment WHERE id=? AND company_id=?",(data.establishment_id,data.company_id)).fetchone():
                raise HTTPException(404,"Estabelecimento indisponível para esta empresa")
            if data.interval_seconds:
                raise HTTPException(422,"Cadastre o equipamento com coleta desligada e programe depois de verificar o Conector deste local.")
            try:
                wire_id=data.connector_uuid or data.connector_device_id
                key=db.execute("INSERT INTO device(company_id,establishment_id,name,connector_uuid,timezone,interval_seconds) VALUES (?,?,?,?,?,?)",
                    (data.company_id,data.establishment_id,data.name,str(wire_id) if wire_id else None,data.timezone,data.interval_seconds)).lastrowid
                if data.connector_device_id:
                    db.execute("INSERT INTO connector_device_identity(device_id,local_uuid) VALUES(?,?)",
                               (key,str(data.connector_device_id)))
            except sqlite3.IntegrityError:raise HTTPException(409,"Nome ou UUID já utilizado")
            audit(db,who,"device.create",key,{"company_id":data.company_id,"establishment_id":data.establishment_id,"interval_seconds":data.interval_seconds})
            return {"id":key}

    @api.put("/devices/{device_id}/connector-identity")
    def bind_inventory_identity(device_id:int,data:InventoryIdentity,who=Depends(admin)):
        """Attest a local inventory UUID without altering a legacy wire ID or history."""
        local_id=str(data.connector_device_id)
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("""SELECT d.connector_uuid,i.local_uuid FROM device d
                JOIN establishment e ON e.id=d.establishment_id AND e.company_id=d.company_id
                LEFT JOIN connector_device_identity i ON i.device_id=d.id
                WHERE d.id=? AND d.company_id=? AND d.establishment_id=?""",
                (device_id,data.company_id,data.establishment_id)).fetchone()
            if row is None:
                raise HTTPException(404,"Equipamento indisponível neste estabelecimento")
            if row["local_uuid"]==local_id:
                return {"id":device_id,"connector_device_id":local_id}
            if row["local_uuid"] is not None:
                raise HTTPException(409,"Identidade local já confirmada; alteração não aplicada")
            try:
                if row["connector_uuid"] is None:
                    db.execute("UPDATE device SET connector_uuid=? WHERE id=?",(local_id,device_id))
                db.execute("INSERT INTO connector_device_identity(device_id,local_uuid) VALUES(?,?)",
                           (device_id,local_id))
            except sqlite3.IntegrityError:
                raise HTTPException(409,"UUID já utilizado") from None
            audit(db,who,"device.inventory_identity",device_id,
                  {"company_id":data.company_id,"establishment_id":data.establishment_id})
            return {"id":device_id,"connector_device_id":local_id}

    @api.post("/devices/{device_id}/interval")
    def schedule(device_id:int,data:Interval,who=Depends(admin)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM device WHERE id=?",(device_id,)).fetchone()
            if not row:raise HTTPException(404,"Equipamento indisponível")
            if data.interval_seconds and (not row["connector_uuid"] or data.interval_seconds<60):
                raise HTTPException(422,"É necessário vínculo ao Conector e intervalo de 60 segundos ou mais.")
            if data.interval_seconds:
                raise HTTPException(410,"Programe a coleta no Conector local, não no servidor web.")
            db.execute("UPDATE device SET interval_seconds=?,next_run=0 WHERE id=?",(data.interval_seconds,device_id))
            audit(db,who,"device.interval",device_id,{"old":row["interval_seconds"],"new":data.interval_seconds})
            return {"interval_seconds":data.interval_seconds}
    return api
