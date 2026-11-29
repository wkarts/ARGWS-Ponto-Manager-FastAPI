"""Read and archive native desktop closing snapshots without creating Web closings."""
import argparse
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Annotated, Literal
import unicodedata

from pydantic import Field, StringConstraints, model_validator

from .migration_people import (ID, MAX_MAP, RECEIPT, MigrationError, _connect, _digest, _file_id, _iso, _pairs,
                               _require_offline, _schema, _source_stamp)
from .timecard import Input, MONTH, month_range

SUMMARY_MAX=2*1024*1024
AUDIT_MAX=128*1024
AUDIT_LIMIT=250
BATCH_LIMIT=32*1024*1024
TOTALS={
    "expected":("total_esperado_minutos","horario_esperado_minutos"),
    "worked":("total_trabalhado_minutos","trabalhado_minutos"),
    "balance":("total_saldo_minutos","saldo_minutos"),
    "late":("total_atraso_minutos","atraso_minutos"),
    "extra":("total_extra_minutos","extra_minutos"),
}
SOURCE={
    "empresas":{"id"},"funcionarios":{"id","empresa_id","nome","data_admissao","data_demissao"},
    "fechamentos_mensais":{"id","funcionario_id","empresa_id","ano","mes","data_inicial","data_final","status",
       "resumo_json","relatorio_path","created_at","updated_at","total_banco_horas_minutos",*(pair[0] for pair in TOTALS.values())},
    "audit_logs":{"id","entity_name","action_name","record_id","payload_json","created_at"},
}
TARGET={
    "company":{"id","name"},"employee":{"id","company_id","name","admitted","dismissed"},
    "account":{"username","administrator"},"closing":{"id","employee_id","month","snapshot","sha256"},
    "configuration_audit":{"actor","action","entity","details"},
}
ARCHIVE={
    "legacy_closing_archive":{"id","company_id","employee_id","month","metadata","snapshot","snapshot_sha",
                              "audit_sha","record_sha","imported_by","imported_at"},
    "legacy_closing_audit":{"archive_id","source_id","action","source_at","payload","sha256"},
}
SCHEMA=(
 """CREATE TABLE IF NOT EXISTS legacy_closing_archive (
    id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, employee_id INTEGER NOT NULL,
    month TEXT NOT NULL, metadata TEXT NOT NULL, snapshot BLOB NOT NULL,
    snapshot_sha TEXT NOT NULL CHECK(length(snapshot_sha)=64),
    audit_sha TEXT NOT NULL CHECK(length(audit_sha)=64),
    record_sha TEXT NOT NULL CHECK(length(record_sha)=64),
    imported_by TEXT NOT NULL REFERENCES account(username), imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(company_id,employee_id) REFERENCES employee(company_id,id),
    UNIQUE(company_id,employee_id,month))""",
 """CREATE TABLE IF NOT EXISTS legacy_closing_audit (
    archive_id INTEGER NOT NULL REFERENCES legacy_closing_archive(id),
    source_id INTEGER NOT NULL, action TEXT NOT NULL, source_at TEXT NOT NULL,
    payload BLOB NOT NULL, sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    PRIMARY KEY(archive_id,source_id))""",
 "CREATE INDEX IF NOT EXISTS legacy_closing_period ON legacy_closing_archive(company_id,month,id)",
 *(f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{event} BEFORE {event.upper()} ON {table}
    BEGIN SELECT RAISE(ABORT,'Arquivo histórico imutável'); END"""
    for table in ARCHIVE for event in ("update","delete")),
)


class Entry(Input):
    source_closing_id: ID
    source_employee_id: ID
    target_employee_id: ID
    month: MONTH


class Manifest(Input):
    version: Annotated[int,Field(strict=True,ge=1,le=1)]
    source_company_id: ID
    target_company_id: ID
    actor: Annotated[str,StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,64}$")]
    scope: Literal["reconcile","archive"]
    rows: Annotated[list[Entry],Field(min_length=1,max_length=125)]

    @model_validator(mode="after")
    def person_mapping(self):
        pairs={(r.source_employee_id,r.target_employee_id) for r in self.rows}
        if (len({a for a,b in pairs})!=len(pairs) or len({b for a,b in pairs})!=len(pairs)
           or len({r.source_closing_id for r in self.rows})!=len(self.rows)
           or len({(r.target_employee_id,r.month) for r in self.rows})!=len(self.rows)):
            raise ValueError("IDs/competências duplicados ou vínculo ambíguo")
        return self


@dataclass
class Snapshot:
    row: Entry
    employee: sqlite3.Row
    metadata: dict
    snapshot: bytes
    audit: list

    def hashes(self):
        document=sha256(self.snapshot).hexdigest()
        trail=_digest([[sid,action,source_at,sha256(payload).hexdigest()] for sid,action,source_at,payload in self.audit])
        return document,trail,_digest([self.metadata,document,trail])


def _load(path):
    with path.open("rb") as f:
        raw=f.read(MAX_MAP+1)
    if len(raw)>MAX_MAP:
        raise MigrationError("Mapa acima de 128 KiB")
    try:
        m=Manifest.model_validate(_json(raw))
    except (ValueError,TypeError,UnicodeError,RecursionError):
        raise MigrationError("Mapa v1 inválido; confira os identificadores, a competência e o escopo") from None
    m.rows.sort(key=lambda r:r.source_closing_id)
    return m


def _invalid_json(value):
    raise ValueError("Valor JSON não finito")


def _json(raw):
    return json.loads(raw,object_pairs_hook=_pairs,parse_constant=_invalid_json)


def _bytes_json(value,max_bytes):
    if not isinstance(value,str):
        raise ValueError
    raw=value.encode("utf-8")
    if not 0<len(raw)<=max_bytes:
        raise ValueError
    obj=_json(raw)
    if not isinstance(obj,dict):
        raise ValueError
    return raw,obj


def _integer(value,signed=False):
    if type(value) is not int or not (-2**63 if signed else 0)<=value<2**63:
        raise ValueError
    return value


def _timestamp(value,aware=False):
    if not isinstance(value,str) or len(value)>40 or "T" not in value and " " not in value:
        raise ValueError
    dt=datetime.fromisoformat(value)
    if aware and dt.utcoffset() is None:
        raise ValueError
    return value


def _summary(blob,entry,metadata):
    lo,hi=month_range(entry.month)
    if (_iso(metadata["period_start"]),_iso(metadata["period_end"]))!=(lo,hi):
        raise ValueError
    rows=blob["rows"]
    if not isinstance(rows,list) or len(rows)>hi.day or _integer(blob["total_dias"])!=len(rows):
        raise ValueError
    if _integer(blob["total_funcionarios"])!=int(bool(rows)):
        raise ValueError
    previous=None
    totals={key:0 for key in TOTALS}
    for day in rows:
        cur=_iso(day["data"])
        if not lo<=cur<=hi or previous is not None and cur<=previous or _integer(day["funcionario_id"])!=entry.source_employee_id:
            raise ValueError
        previous=cur
        for key,(_,field) in TOTALS.items():
            totals[key]+=_integer(day[field],signed=key=="balance")
        _integer(day["saida_antecipada_minutos"])
        _integer(day["minutos_abonados"])
        for field in ("mensagens","ocorrencias","batidas"):
            if not isinstance(day[field],list) or any(not isinstance(v,str) for v in day[field]):
                raise ValueError
        for field in ("funcionario_nome","jornada_nome","tipo_jornada"):
            if not isinstance(day[field],str):
                raise ValueError
        if any(type(day[field]) is not bool for field in ("abonado","inconsistente")):
            raise ValueError
    if metadata["days"]!=len(rows):
        raise ValueError
    for key,(source,_) in TOTALS.items():
        if _integer(blob[source],signed=key=="balance")!=totals[key] or metadata["totals"][key]!=totals[key]:
            raise ValueError


def _one(db,sql,args):
    rows=db.execute(sql,args).fetchmany(2)
    return rows[0] if len(rows)==1 else None


def _audit_identity(obj,company_id,entry):
    fields=(("id",entry.source_closing_id),("funcionario_id",entry.source_employee_id),("empresa_id",company_id),
            ("ano",int(entry.month[:4])),("mes",int(entry.month[5:])))
    if any(_integer(obj[k])!=v for k,v in fields):
        raise ValueError


def _source(path,m):
    stamp,content=_source_stamp(path)
    entries=[]
    size=0
    with closing(_connect(path,"mode=ro&immutable=1")) as db:
        _schema(db,SOURCE,"da origem")
        if not _one(db,"SELECT id FROM empresas WHERE id=?",(m.source_company_id,)):
            raise MigrationError("Empresa legada não encontrada")
        for r in m.rows:
            old=_one(db,"""SELECT nome,data_admissao,data_demissao FROM funcionarios WHERE empresa_id=? AND id=?""",
                     (m.source_company_id,r.source_employee_id))
            source=_one(db,"""SELECT id,ano,mes,data_inicial,data_final,status,created_at,updated_at,
                total_esperado_minutos,total_trabalhado_minutos,total_saldo_minutos,total_atraso_minutos,
                total_extra_minutos,total_banco_horas_minutos,resumo_json,
                NOT(COALESCE(relatorio_path,'')='') AS has_html_reference FROM fechamentos_mensais
                WHERE id=? AND empresa_id=? AND funcionario_id=?""",
                (r.source_closing_id,m.source_company_id,r.source_employee_id)) if old else None
            if not source:
                entries.append((r,None,"fechamento_ou_vinculo_fora_do_escopo"))
                continue
            try:
                if (_integer(source["ano"]),_integer(source["mes"]))!=(int(r.month[:4]),int(r.month[5:])) or source["status"]!="fechado":
                    raise ValueError
                raw,blob=_bytes_json(source["resumo_json"],SUMMARY_MAX)
                totals={k:_integer(source[f],signed=k=="balance") for k,(f,_) in TOTALS.items()}
                totals["time_bank"]=_integer(source["total_banco_horas_minutos"],signed=True)
                meta={"version":1,"origin_sha256":content,"source_company_id":m.source_company_id,
                  "source_employee_id":r.source_employee_id,"source_closing_id":r.source_closing_id,
                  "target_company_id":m.target_company_id,"target_employee_id":r.target_employee_id,
                  "period_start":source["data_inicial"],"period_end":source["data_final"],"month":r.month,
                  "status":source["status"],"days":_integer(blob["total_dias"]),"totals":totals,
                  "source_created_at":_timestamp(source["created_at"],aware=True),
                  "source_updated_at":_timestamp(source["updated_at"],aware=True),
                  "external_report_referenced":bool(source["has_html_reference"])}
                _summary(blob,r,meta)
            except (ValueError,KeyError,TypeError,UnicodeError,RecursionError):
                entries.append((r,None,"competencia_ou_resumo_inconsistente"))
                continue
            try:
                audit=[]
                for a in db.execute("""SELECT id,action_name,created_at,payload_json FROM audit_logs
                    WHERE entity_name='fechamentos_mensais' AND record_id=? ORDER BY id LIMIT ?""",
                    (r.source_closing_id,AUDIT_LIMIT+1)):
                    if len(audit)>=AUDIT_LIMIT or a["action_name"]!="generate":
                        raise ValueError
                    evidence,obj=_bytes_json(a["payload_json"],AUDIT_MAX)
                    _audit_identity(obj,m.source_company_id,r)
                    audit.append((_integer(a["id"]),a["action_name"],_timestamp(a["created_at"]),evidence))
            except (ValueError,KeyError,TypeError,UnicodeError,RecursionError):
                entries.append((r,None,"trilha_legada_inconsistente_ou_fora_do_escopo"))
                continue
            size+=len(raw)+sum(len(a[3]) for a in audit)
            if size>BATCH_LIMIT:
                raise MigrationError("Recorte acima de 32 MiB de retratos e trilha")
            entries.append((r,Snapshot(r,old,meta,raw,audit),None))
    if _source_stamp(path)!=(stamp,content):
        raise MigrationError("A cópia do backup mudou durante a leitura")
    return stamp,content,entries


def has_archive(db):
    tables={r[1]:r[2] for r in db.execute("PRAGMA table_list") if r[0]=="main" and r[1] in ARCHIVE}
    if not tables:
        return False
    _schema(db,ARCHIVE,"do arquivo histórico")
    return True


def authentic(db,row):
    """Check bytes, metadata and whole available audit chain before any private download."""
    meta=_json(row["metadata"])
    summary=row["snapshot"]
    if not isinstance(summary,bytes) or len(summary)>SUMMARY_MAX or sha256(summary).hexdigest()!=row["snapshot_sha"]:
        raise MigrationError("Retrato histórico com divergência de integridade")
    entry=Entry(source_closing_id=meta["source_closing_id"],source_employee_id=meta["source_employee_id"],
                target_employee_id=row["employee_id"],month=row["month"])
    if (meta["month"]!=entry.month or meta["status"]!="fechado"
        or (meta["target_company_id"],meta["target_employee_id"])!=(row["company_id"],row["employee_id"])):
        raise MigrationError("Competência histórica divergente")
    _summary(_json(summary),entry,meta)
    entries=[]
    for item in db.execute("""SELECT source_id,action,source_at,payload,sha256 FROM legacy_closing_audit
            WHERE archive_id=? ORDER BY source_id LIMIT ?""",(row["id"],AUDIT_LIMIT+1)):
        payload=item["payload"]
        if len(entries)>=AUDIT_LIMIT or not isinstance(payload,bytes) or len(payload)>AUDIT_MAX or sha256(payload).hexdigest()!=item["sha256"]:
            raise MigrationError("Trilha histórica com divergência de integridade")
        _audit_identity(_json(payload),meta["source_company_id"],entry)
        if item["action"]!="generate":
            raise MigrationError("Ação histórica não reconhecida")
        _timestamp(item["source_at"])
        entries.append(item)
    trail=_digest([[r[0],r[1],r[2],r[4]] for r in entries])
    if trail!=row["audit_sha"] or _digest([meta,row["snapshot_sha"],trail])!=row["record_sha"]:
        raise MigrationError("Retrato ou trilha histórica com divergência de integridade")
    return meta,entries


def _same_employee(source,target):
    try:
        old_end=_iso(source["data_demissao"]) if source["data_demissao"] is not None else None
        new_end=_iso(target["dismissed"]) if target["dismissed"] is not None else None
        norm=lambda value:unicodedata.normalize("NFC",value.strip())
        return (norm(source["nome"])==norm(target["name"]) and _iso(source["data_admissao"])==_iso(target["admitted"])
                and (old_end is None)==(new_end is None)
                and (old_end is None or (old_end-new_end).days in (0,1)))
    except (ValueError,TypeError,AttributeError):
        return False


def _native(db,r,snapshot):
    row=db.execute("SELECT id,snapshot,sha256 FROM closing WHERE employee_id=? AND month=?",(r.target_employee_id,r.month)).fetchone()
    if not row:
        return {"status":"sem_retrato_nativo"}
    try:
        if sha256(row["snapshot"].encode()).hexdigest()!=row["sha256"]:
            raise ValueError
        obj=_json(row["snapshot"])
        if obj["month"]!=r.month:
            raise ValueError
        match=all(_integer(obj["totals"][k],signed=k=="balance")==snapshot.metadata["totals"][k] for k in TOTALS)
        state="totais_comuns_coincidem" if match else "totais_comuns_divergem"
    except (ValueError,KeyError,TypeError,UnicodeError,RecursionError,AttributeError):
        state="integridade_nativa_nao_confirmada"
    return {"status":state,"id":row["id"],"sha256":row["sha256"]}


def run(backup:Path,destination:Path,mapping:Path,expected:str|None=None):
    if expected is not None and not RECEIPT.fullmatch(expected):
        raise MigrationError("Recibo de prévia inválido")
    backup,destination,mapping=(p.resolve(strict=True) for p in (backup,destination,mapping))
    ids=[_file_id(p)[:2] for p in (backup,destination,mapping)]
    if len(set(ids))!=3:
        raise MigrationError("Backup, manifesto e destino devem ser arquivos distintos")
    m=_load(mapping)
    if expected is not None and m.scope!="archive":
        raise MigrationError("Manifesto somente para conferência; gravação bloqueada")
    stamp,content,entries=_source(backup,m)
    with closing(_connect(destination,"mode="+("ro" if expected is None else "rw"))) as db:
        with db:
            db.execute("BEGIN" if expected is None else "BEGIN IMMEDIATE")
            _schema(db,TARGET,"do destino")
            company=_one(db,"SELECT id,name FROM company WHERE id=?",(m.target_company_id,))
            actor=_one(db,"SELECT username,administrator FROM account WHERE username=?",(m.actor,))
            if not company or not actor or actor["administrator"]!=1:
                raise MigrationError("Informe empresa existente e ator administrador no destino")
            archived=has_archive(db)
            rows=[];pending=[];state=[];blocked=0
            for r,snap,err in entries:
                row={"source_closing_id":r.source_closing_id,"month":r.month,"target_employee_id":r.target_employee_id}
                employee=_one(db,"SELECT id,name,admitted,dismissed FROM employee WHERE company_id=? AND id=?",
                              (m.target_company_id,r.target_employee_id)) if snap else None
                native=None; old=None
                if snap and (not employee or not _same_employee(snap.employee,employee)):
                    err="vinculo_destino_incompativel"
                if not err:
                    native=_native(db,r,snap)
                    old=db.execute("SELECT * FROM legacy_closing_archive WHERE company_id=? AND employee_id=? AND month=?",
                                  (m.target_company_id,r.target_employee_id,r.month)).fetchone() if archived else None
                    if old:
                        try:
                            authentic(db,old)
                            if old["record_sha"]!=snap.hashes()[2]:
                                raise MigrationError("Competência já arquivada")
                        except (ValueError,TypeError,KeyError,UnicodeError,RecursionError):
                            err="arquivo_existente_divergente_ou_integro_imutavel"
                if err:
                    blocked+=1
                elif not old:
                    pending.append(snap)
                row.update(status="blocked" if err else "unchanged" if old else "ready",reason=err,native_comparison=native)
                if snap and not err:
                    row.update(snapshot_sha256=snap.hashes()[0],audit_entries=len(snap.audit),
                               external_report_referenced=snap.metadata["external_report_referenced"])
                state.append([dict(employee) if employee else None,old["record_sha"] if old else None,row])
                rows.append(row)
            plan=_digest(["closing-archive-v1",content,m.model_dump(),dict(company),str(destination),ids[1]])
            state_hash=_digest(state)
            result={"mode":"preview" if expected is None else "apply","scope":m.scope,"rows":rows,
                    "blocked":blocked,"inserted":0,"would_insert":len(pending),"receipt":plan+":"+state_hash}
            if expected is not None:
                p,s=expected.split(":")
                if p!=plan or (s!=state_hash and pending):
                    raise MigrationError("Prévia vencida; gere novo recibo")
                if blocked:
                    raise MigrationError("Há divergência de competência, escopo ou integridade; lote inteiro não aplicado")
                if pending and not archived:
                    for statement in SCHEMA:
                        db.execute(statement)
                for snap in pending:
                    a,b,c=snap.hashes()
                    row=db.execute("""INSERT INTO legacy_closing_archive(company_id,employee_id,month,metadata,snapshot,
                        snapshot_sha,audit_sha,record_sha,imported_by) VALUES(?,?,?,?,?,?,?,?,?)""",
                        (m.target_company_id,snap.row.target_employee_id,snap.row.month,json.dumps(snap.metadata,
                         sort_keys=True,separators=(",",":")),snap.snapshot,a,b,c,m.actor)).lastrowid
                    db.executemany("""INSERT INTO legacy_closing_audit(archive_id,source_id,action,source_at,payload,sha256)
                        VALUES(?,?,?,?,?,?)""",((row,sid,action,at,raw,sha256(raw).hexdigest())
                        for sid,action,at,raw in snap.audit))
                    db.execute("INSERT INTO configuration_audit(actor,action,entity,details) VALUES(?,?,?,?)",
                               (m.actor,"migration.closing.archive",str(row),json.dumps({"company_id":m.target_company_id,
                                "employee_id":snap.row.target_employee_id,"month":snap.row.month,"record_sha256":c})))
                    result["inserted"]+=1
            _require_offline(backup)
            if _file_id(backup)!=stamp or _file_id(destination)[:2]!=ids[1]:
                raise MigrationError("A origem ou o destino mudou durante a operação; lote interrompido")
        return result


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    subs=cli.add_subparsers(dest="command",required=True)
    for cmd in ("preview","apply"):
        p=subs.add_parser(cmd)
        p.add_argument("--backup",type=Path,required=True)
        p.add_argument("--destination",type=Path,required=True)
        p.add_argument("--map",type=Path,required=True,dest="mapping")
        if cmd=="apply":
            p.add_argument("--receipt",required=True)
    a=cli.parse_args()
    try:
        print(json.dumps(run(a.backup,a.destination,a.mapping,getattr(a,"receipt",None)),ensure_ascii=False,indent=2))
    except MigrationError as exc:
        cli.exit(2,f"Arquivo interrompido: {exc}\n")
    except (OSError,sqlite3.Error,ValueError,RecursionError):
        cli.exit(2,"Arquivo interrompido por erro SQLite; nenhum lote incompleto foi aplicado.\n")


if __name__=="__main__":
    main()
