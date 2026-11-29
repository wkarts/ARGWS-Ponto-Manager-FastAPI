"""Versioned, scope-bound REP operation catalog. No proxy, URL, raw command or LAN egress."""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import time
from typing import Annotated, Literal
import unicodedata
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field, StringConstraints, TypeAdapter, model_validator
from starlette.concurrency import run_in_threadpool

from .db import connect
from functools import partial

from .establishments import authorize_company, scope_device
from .company_bridge import eligible, v3_post
from .push_commands import Claim, LEASE_SECONDS, QUEUE_SECONDS, _expire as expire_v1, _lease_hash, _mutate, _read
from .push_receiver import _bearer, _establishment, _known_token, _rep
from .timecard import Input

PREFIX = "/api/v2/ponto-manager/conector"
Operation = Literal["get_status","get_employee","upsert_employee","remove_employee","get_employer","upsert_employer","synchronize_clock"]
Status = Literal["ok","denied","unavailable","uncertain"]
OPS = tuple(Operation.__args__)
MUTATIONS = {"upsert_employee","remove_employee","upsert_employer","synchronize_clock"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS rep_bridge_command (
 id TEXT PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES company(id),
 establishment_id INTEGER NOT NULL REFERENCES establishment(id),
 device_id INTEGER NOT NULL REFERENCES device(id), rep_uid TEXT NOT NULL,
 actor TEXT NOT NULL REFERENCES account(username), request_id TEXT NOT NULL, request_hash TEXT NOT NULL,
 operation TEXT NOT NULL, state TEXT NOT NULL
  CHECK(state IN ('pending','running','ok','denied','unavailable','uncertain','expired')),
 employee_id INTEGER REFERENCES employee(id), remote_id TEXT,
 payload TEXT, result TEXT, result_hash TEXT,
 lease_hash BLOB, lease_until INTEGER, ready_at INTEGER NOT NULL, deadline INTEGER NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, completed_at TEXT,
 review_actor TEXT REFERENCES account(username), review_reason TEXT, reviewed_at TEXT,
 UNIQUE(device_id,request_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS rep_bridge_open ON rep_bridge_command(device_id)
 WHERE state IN ('pending','running');
CREATE INDEX IF NOT EXISTS rep_bridge_history ON rep_bridge_command(device_id,ready_at DESC,id);
CREATE TABLE IF NOT EXISTS rep_bridge_employee (
 device_id INTEGER NOT NULL REFERENCES device(id), rep_uid TEXT NOT NULL,
 employee_id INTEGER NOT NULL REFERENCES employee(id), remote_id TEXT NOT NULL, remote_key TEXT NOT NULL,
 PRIMARY KEY(device_id,rep_uid,employee_id), UNIQUE(device_id,rep_uid,remote_key)
);
CREATE TABLE IF NOT EXISTS rep_bridge_capability (
 device_id INTEGER PRIMARY KEY REFERENCES device(id), rep_uid TEXT NOT NULL, operations TEXT NOT NULL,
 reported_at INTEGER NOT NULL
);
"""
Id = Annotated[int,Field(strict=True,gt=0,le=9223372036854775807)]
RemoteId = Annotated[str,StringConstraints(pattern=r"^[0-9]{1,12}$")]
EmployerId = Annotated[str,StringConstraints(pattern=r"^[0-9]{1,14}$")]
Tax = Annotated[str,StringConstraints(pattern=r"^(?:[0-9]{11}|[0-9]{14})$")]
Line = Annotated[str,StringConstraints(min_length=1,max_length=150)]


class Intent(Input):
    request_id: UUID
    operation: Operation
    employee_id: Id | None = None
    rep_employee_id: RemoteId | None = None
    rep_employer_id: EmployerId | None = None
    confirmation: Annotated[str,StringConstraints(max_length=100)] | None = None

    @model_validator(mode="after")
    def fields(self):
        employee=self.operation in {"get_employee","upsert_employee","remove_employee"}
        if employee != (self.employee_id is not None and self.rep_employee_id is not None) or (
                not employee and (self.employee_id is not None or self.rep_employee_id is not None)):
            raise ValueError("Selecione colaborador e identificador do REP somente para operação de colaborador.")
        if (self.operation=="upsert_employer") != (self.rep_employer_id is not None):
            raise ValueError("Há ID da empresa no REP somente para gravar o empregador.")
        if (self.operation in MUTATIONS) != (self.confirmation is not None):
            raise ValueError("Confirmação explícita obrigatória para gravar no relógio.")
        return self


class Capabilities(Claim):
    operations: list[Operation] = Field(max_length=len(OPS))


class Complete(Claim):
    lease_token: UUID
    status: Status
    result: dict


class EmployeeResult(Input):
    id: RemoteId
    registration: Annotated[str,StringConstraints(max_length=32)]
    name: Annotated[str,StringConstraints(min_length=1,max_length=52)]
    active: bool = Field(strict=True)


class EmployerResult(Input):
    id: EmployerId
    tax_id: Tax | None = None
    legal_name: Line
    trade_name: Annotated[str,StringConstraints(max_length=150)] | None = None
    address: Annotated[str,StringConstraints(max_length=100)] | None = None
    cno: Annotated[str,StringConstraints(pattern=r"^[0-9]{1,14}$")] | None = None
    cei: Annotated[str,StringConstraints(pattern=r"^[0-9]{1,14}$")] | None = None
    active: bool = Field(strict=True)


class Acknowledge(Input):
    reason: Annotated[str,StringConstraints(strip_whitespace=True,min_length=10,max_length=200)]


def _norm(value,max_bytes):
    value=unicodedata.normalize("NFC",value).strip()
    if not 1<=len(value.encode("utf-8"))<=max_bytes or any(
            unicodedata.category(c) in {"Cc","Cf","Cs","Zl","Zp"} or c in "[]+|;" for c in value):
        raise ValueError("Texto inválido ou acima do limite permitido pelo REP")
    return value


def _json(v):
    return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(",",":"))


def _checksum(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _iso(value):
    return datetime.fromtimestamp(value,timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")


def _tick(db,device,now):
    db.execute("""UPDATE rep_bridge_command SET state=CASE
                    WHEN state='pending' THEN 'expired'
                    WHEN operation IN ('get_status','get_employee','get_employer') THEN 'unavailable' ELSE 'uncertain' END,
                    payload=NULL, completed_at=CURRENT_TIMESTAMP
          WHERE device_id=? AND (state='pending' AND deadline<=? OR state='running' AND lease_until<=?)""",
               (device,now,now))


def v2_is_open(db, device_id, now):
    _tick(db,device_id,now)
    return bool(db.execute("""SELECT 1 FROM rep_bridge_command
        WHERE device_id=? AND state IN ('pending','running')""",(device_id,)).fetchone())


def _device(db,user,did,write=False):
    d=scope_device(db,user,did,write)
    authorize_company(db,user,d["company_id"],write)
    return d


def _check_admin(user):
    if not user["administrator"]:
        raise HTTPException(404,"Operação indisponível.")


def _phrase(device,data):
    subject=data.rep_employee_id or data.rep_employer_id or "-"
    return f"CONFIRMAR {device['id']} {data.operation} {subject}"


def _key(value):
    # The supported Henry API trims padding; treat two encodings as the same
    # identity, never grant access or create another binding from an alias.
    return value.lstrip("0") or "0"


def _mapped(db,d,employee_id,remote_id):
    return db.execute("""SELECT employee_id,remote_key FROM rep_bridge_employee
        WHERE device_id=? AND rep_uid=? AND (employee_id=? OR remote_key=?)""",
        (d["id"],d["connector_uuid"],employee_id,_key(remote_id))).fetchall()


def _unique_registration(db,company,registration):
    return db.execute("""SELECT count(*) FROM rep_employee p JOIN employee e ON e.id=p.employee_id
        WHERE e.company_id=? AND p.registration=?""",(company,registration)).fetchone()[0]==1


def _build(db,d,data):
    op=data.operation
    if op in {"get_status","get_employer","synchronize_clock"}:
        return {}
    if op=="upsert_employer":
        row=db.execute("""SELECT c.name,r.document FROM company c JOIN rep_company r ON r.company_id=c.id WHERE c.id=?""",
                       (d["company_id"],)).fetchone()
        if not row:
            raise HTTPException(409,"Cadastre os dados de exportação da empresa antes de enviar.")
        if _key(data.rep_employer_id)!=_key(row["document"]):
            raise HTTPException(409,"O identificador no REP deve ser o documento exato do empregador desta empresa.")
        return {"id":data.rep_employer_id,"tax_id":TypeAdapter(Tax).validate_python(row["document"]),
                "legal_name":_norm(row["name"],150),"active":True}
    r=db.execute("""SELECT e.id,e.name,e.admitted,e.dismissed,p.registration,p.pis,p.included
        FROM employee e LEFT JOIN rep_employee p ON p.employee_id=e.id WHERE e.company_id=? AND e.id=?""",
        (d["company_id"],data.employee_id)).fetchone()
    if not r:
        raise HTTPException(404,"Colaborador indisponível para o equipamento.")
    links=_mapped(db,d,data.employee_id,data.rep_employee_id)
    exact=len(links)==1 and (links[0]["employee_id"],links[0]["remote_key"])==(data.employee_id,_key(data.rep_employee_id))
    if links and not exact:
        raise HTTPException(409,"O identificador do REP já tem outro vínculo confirmado.")
    if op=="remove_employee" and not exact:
        raise HTTPException(409,"Confirme primeiro este colaborador usando a consulta ao equipamento.")
    if op=="get_employee":
        return {"employee_id":data.rep_employee_id}
    if op=="remove_employee":
        if not r["registration"] or not _unique_registration(db,d["company_id"],r["registration"]):
            raise HTTPException(409,"A remoção exige matrícula inequívoca para confirmar a identidade no relógio.")
        return {"employee_id":data.rep_employee_id,"expected_name":_norm(r["name"],52),
                "expected_registration":_norm(r["registration"],32)}
    if not r["included"] or not r["registration"]:
        raise HTTPException(409,"Inclua o colaborador e informe sua matrícula no cadastro de exportação REP.")
    if not _unique_registration(db,d["company_id"],r["registration"]):
        raise HTTPException(409,"Há outra pessoa da empresa com a mesma matrícula de exportação REP.")
    from .timebank import today
    date=today(db,d["company_id"]).isoformat()
    if date<r["admitted"] or (r["dismissed"] and date>r["dismissed"]):
        raise HTTPException(409,"O vínculo não está vigente; nenhum cadastro foi enviado.")
    employee={"id":data.rep_employee_id,"registration":_norm(r["registration"],32),
            "name":_norm(r["name"],52),"active":True}
    if r["pis"]:
        if _key(r["pis"])!=_key(data.rep_employee_id):
            raise HTTPException(409,"O PIS cadastrado e o identificador do REP precisam ser a mesma pessoa.")
        employee["pis"]=TypeAdapter(RemoteId).validate_python(r["pis"])
    return employee


def _history(row, detail=False, now=None):
    result={k:row[k] for k in ("id","operation","state","employee_id","created_at","completed_at","reviewed_at")}
    now=int(time.time()) if now is None else now
    if result["state"]=="pending" and row["deadline"]<=now:
        result["state"]="expired"
    elif result["state"]=="running" and row["lease_until"]<=now:
        result["state"]="uncertain" if row["operation"] in MUTATIONS else "unavailable"
    if detail:
        result["result"]=json.loads(row["result"]) if row["result"] else None
    return result


def _claim(db, token, data, now,*,resolve=_establishment):
    uid=str(data.rep_id)
    eid=resolve(db,token,uid)
    d=_rep(db,eid,uid)
    _tick(db,d["id"],now)
    expire_v1(db,d["id"],now)
    if db.execute("SELECT 1 FROM connector_command WHERE device_id=? AND state IN ('pending','running')",(d["id"],)).fetchone():
        return None
    row=db.execute("""SELECT * FROM rep_bridge_command WHERE device_id=? AND establishment_id=? AND rep_uid=?
        AND company_id=? AND state='pending' AND deadline>?""",(d["id"],eid,uid,d["company_id"],now)).fetchone()
    if row is None:
        return None
    lease=uuid4()
    expiry=min(now+LEASE_SECONDS,row["deadline"])
    db.execute("UPDATE rep_bridge_command SET state='running',lease_hash=?,lease_until=? WHERE id=?",
               (_lease_hash(lease),expiry,row["id"]))
    return {"command_id":row["id"],"rep_id":uid,"lease_token":str(lease),"lease_expires_at":_iso(expiry),
            "operation":row["operation"],"payload":json.loads(row["payload"])}


def _capabilities(db,token,data,now,*,resolve=_establishment):
    eid=resolve(db,token,str(data.rep_id))
    device=_rep(db,eid,str(data.rep_id))
    if len(set(data.operations))!=len(data.operations):
        raise HTTPException(422,"Catálogo repetido.")
    db.execute("""INSERT INTO rep_bridge_capability VALUES(?,?,?,?) ON CONFLICT(device_id)
        DO UPDATE SET rep_uid=excluded.rep_uid,operations=excluded.operations,reported_at=excluded.reported_at""",
        (device["id"],str(data.rep_id),_json(sorted(data.operations)),now))
    return {"reported":True}


def _object(result, key):
    if set(result)!={key}:
        raise ValueError
    return result[key]


def _result(db,row,data):
    raw=data.result
    op=row["operation"]
    if data.status!="ok" or op in MUTATIONS:
        if raw:
            raise ValueError
        return {}
    if op=="get_status":
        online=_object(raw,"online")
        if type(online) is not bool:
            raise ValueError
        return {"online":online}
    if op=="get_employer":
        info=_object(raw,"employer")
        if info is None:
            return {"employer":None}
        v=EmployerResult.model_validate(info)
        # Deliberately omit document, address and registration fragments from cloud audit/history.
        return {"employer":{"id":v.id,"legal_name":_norm(v.legal_name,150),"active":v.active}}
    info=_object(raw,"employee")
    if info is None:
        return {"employee":None}
    v=EmployeeResult.model_validate(info)
    if _key(v.id)!=_key(row["remote_id"]):
        raise ValueError
    # A lookup of a name that doesn't match the selected company employee must not authorize deletion
    # or bring another person's details into this tenant's history.
    person=db.execute("""SELECT e.name,p.registration FROM employee e
        JOIN rep_employee p ON p.employee_id=e.id WHERE e.id=? AND e.company_id=?""",
                      (row["employee_id"],row["company_id"])).fetchone()
    if (not person or not v.registration or not person["registration"] or
            not _unique_registration(db,row["company_id"],person["registration"]) or
            _norm(v.name,52).casefold()!=_norm(person["name"],52).casefold() or
            _norm(v.registration,32)!=_norm(person["registration"],32)):
        return {"employee":None,"match":False}
    return {"employee":{"id":v.id,"name":_norm(v.name,52),"registration":_norm(v.registration,32),"active":v.active},"match":True}


def _complete(db,token,command_id,data,now,*,resolve=_establishment):
    eid=resolve(db,token,str(data.rep_id))
    device=_rep(db,eid,str(data.rep_id))
    row=db.execute("""SELECT * FROM rep_bridge_command WHERE id=? AND company_id=? AND
                 device_id=? AND establishment_id=? AND rep_uid=?""",
                 (command_id,device["company_id"],device["id"],eid,str(data.rep_id))).fetchone()
    if row is None:
        raise HTTPException(404,"Comando indisponível para este REP.")
    if row["lease_hash"] is None or not hmac.compare_digest(_lease_hash(data.lease_token),row["lease_hash"]):
        raise HTTPException(409,"Concessão inválida ou desatualizada.")
    digest=_checksum([data.status,data.result])
    if row["result_hash"] is not None:
        if not hmac.compare_digest(digest,row["result_hash"]):
            raise HTTPException(409,"Comando já concluído com outro resultado.")
        return {"command_id":command_id,"status":"accepted"}
    if row["state"]!="running" or row["lease_until"]<=now or row["deadline"]<=now:
        raise HTTPException(409,"Concessão vencida; confirme no equipamento sem reexecutar.")
    try:
        result=_result(db,row,data)
    except (ValueError,TypeError):
        raise HTTPException(422,"Resultado fora do formato seguro desta operação.") from None
    op=row["operation"]
    if data.status=="ok" and (op=="upsert_employee" or (op=="get_employee" and result.get("match") is True)):
        links=_mapped(db,device,row["employee_id"],row["remote_id"])
        if links and (len(links)!=1 or (links[0]["employee_id"],links[0]["remote_key"])!=(row["employee_id"],_key(row["remote_id"]))):
            raise HTTPException(409,"Vínculo alterado durante a operação; confira a trilha do REP.")
        db.execute("INSERT OR IGNORE INTO rep_bridge_employee VALUES(?,?,?,?,?)",
                   (row["device_id"],row["rep_uid"],row["employee_id"],row["remote_id"],_key(row["remote_id"])))
    elif data.status=="ok" and op=="remove_employee":
        db.execute("""DELETE FROM rep_bridge_employee WHERE device_id=? AND rep_uid=? AND employee_id=? AND remote_key=?""",
                   (row["device_id"],row["rep_uid"],row["employee_id"],_key(row["remote_id"])))
    db.execute("""UPDATE rep_bridge_command SET state=?,payload=NULL,result=?,result_hash=?,
        completed_at=CURRENT_TIMESTAMP WHERE id=?""",(data.status,_json(result),digest,command_id))
    return {"command_id":command_id,"status":"accepted"}


def online_router(config,*,prefix=PREFIX,known=_known_token,resolve=_establishment,company_scope=False):
    online=APIRouter(prefix=prefix)

    async def ingress(request,model,fn,*args):
        token=_bearer(request)
        await run_in_threadpool(known,config,token)
        if company_scope:
            v3_post(request)
        data=await _read(request,model,limit=4096)
        return await run_in_threadpool(_mutate,config,partial(fn,resolve=resolve),token,*args,data)

    @online.post("/capabilities")
    async def advertise(request:Request):
        return await ingress(request,Capabilities,_capabilities)

    @online.post("/commands/claim")
    async def claim(request:Request):
        result=await ingress(request,Claim,_claim)
        return Response(status_code=204,headers={"Cache-Control":"no-store"}) if result is None else result

    @online.post("/commands/{command_id}/complete")
    async def complete(command_id:UUID,request:Request):
        return await ingress(request,Complete,_complete,str(command_id))

    return online


def panel_router(config,actor):
    panel=APIRouter(prefix="/api/v1/devices/{did}/rep-bridge")

    @panel.get("")
    def overview(did:int,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            d=_device(db,user,did)
            now=int(time.time())
            reported=db.execute("""SELECT operations,reported_at FROM rep_bridge_capability
                      WHERE device_id=? AND rep_uid=? AND reported_at>=?""",(did,d["connector_uuid"],now-900)).fetchone()
            history=[]
            for row in db.execute("""SELECT * FROM rep_bridge_command WHERE device_id=? AND rep_uid=?
                ORDER BY ready_at DESC,rowid DESC LIMIT 30""",(did,d["connector_uuid"])):
                history.append(_history(row,now=now))
            return {"enabled":eligible(db,d),
                    "can_mutate":bool(user["administrator"]),"can_request":authorize_company(db,user,d["company_id"]),
                    "reported":json.loads(reported["operations"]) if reported else None,
                    "operations":list(OPS),"history":history}

    @panel.get("/commands/{cid}")
    def individual(did:int,cid:UUID,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN")
            d=_device(db,user,did,True)
            r=db.execute("SELECT * FROM rep_bridge_command WHERE id=? AND device_id=? AND rep_uid=?",
                         (str(cid),did,d["connector_uuid"])).fetchone()
            if not r:
                raise HTTPException(404,"Comando indisponível.")
            return _history(r,detail=True)

    @panel.post("/commands",status_code=202)
    def enqueue(did:int,data:Intent,user=Depends(actor)):
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            d=_device(db,user,did,True)
            op=data.operation
            if op in MUTATIONS:
                _check_admin(user)
                if data.confirmation!=_phrase(d,data):
                    raise HTTPException(422,"Confirme a operação, o equipamento e o identificador.")
            if not eligible(db,d):
                raise HTTPException(409,"Vincule o REP e habilite o Bridge da empresa ou o receptor do estabelecimento.")
            now=int(time.time())
            _tick(db,did,now)
            basis=_checksum([user["username"],d["establishment_id"],d["connector_uuid"],
                data.model_dump(mode="json",exclude={"confirmation"})])
            prior=db.execute("SELECT * FROM rep_bridge_command WHERE device_id=? AND request_id=?",
                             (did,str(data.request_id))).fetchone()
            if prior:
                if prior["request_hash"]!=basis:
                    raise HTTPException(409,"Identificador já utilizado com outros dados.")
                return _history(prior)
            if op in MUTATIONS and db.execute("""SELECT 1 FROM rep_bridge_command WHERE device_id=? AND rep_uid=?
              AND state='uncertain' AND operation IN ('upsert_employee','remove_employee','upsert_employer','synchronize_clock')
              AND reviewed_at IS NULL""",(did,d["connector_uuid"])).fetchone():
                raise HTTPException(409,"Há uma gravação incerta. Confira no equipamento e registre a revisão antes de nova gravação.")
            capability=db.execute("""SELECT operations FROM rep_bridge_capability WHERE device_id=? AND rep_uid=? AND reported_at>=?""",
                                  (did,d["connector_uuid"],now-900)).fetchone()
            if capability and op not in json.loads(capability["operations"]):
                raise HTTPException(409,"O Conector não anunciou esta operação para o equipamento.")
            expire_v1(db,did,now)
            if db.execute("SELECT 1 FROM connector_command WHERE device_id=? AND state IN ('pending','running')",(did,)).fetchone() or                 db.execute("SELECT 1 FROM rep_bridge_command WHERE device_id=? AND state IN ('pending','running')",(did,)).fetchone():
                raise HTTPException(409,"Já existe uma operação aberta para este REP.")
            try:
                payload=_build(db,d,data)
            except ValueError:
                raise HTTPException(422,"Dados do cadastro fora do formato permitido no REP.") from None
            key=str(uuid4())
            command=db.execute("""INSERT INTO rep_bridge_command(id,company_id,establishment_id,device_id,rep_uid,actor,
                request_id,request_hash,operation,state,employee_id,remote_id,payload,ready_at,deadline)
                VALUES(?,?,?,?,?,?,?,?,?,'pending',?,?,?,?,?) RETURNING *""",
                (key,d["company_id"],d["establishment_id"],did,d["connector_uuid"],user["username"],str(data.request_id),
                 basis,op,data.employee_id,data.rep_employee_id,_json(payload),now,now+QUEUE_SECONDS)).fetchone()
            return _history(command)

    @panel.post("/commands/{cid}/acknowledge")
    def acknowledge(did:int,cid:UUID,data:Acknowledge,user=Depends(actor)):
        _check_admin(user)
        with connect(config.database) as db:
            db.execute("BEGIN IMMEDIATE")
            d=_device(db,user,did,True)
            _tick(db,did,int(time.time()))
            r=db.execute("""UPDATE rep_bridge_command SET review_actor=?,review_reason=?,reviewed_at=CURRENT_TIMESTAMP
                WHERE id=? AND device_id=? AND rep_uid=? AND state='uncertain' AND reviewed_at IS NULL RETURNING id""",
                (user["username"],data.reason,str(cid),did,d["connector_uuid"])).fetchone()
            if not r:
                raise HTTPException(404,"Operação incerta indisponível ou já revisada.")
            return {"id":r["id"],"reviewed":True}

    return panel


def routers(config,actor):
    return online_router(config),panel_router(config,actor)
