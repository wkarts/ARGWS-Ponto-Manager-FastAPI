"""Offline comparison and opt-in migration of simple legacy holidays and completed vacations."""
import argparse
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from typing import Annotated, Literal
import unicodedata

from pydantic import Field, StringConstraints, field_validator, model_validator

from .migration_people import (ID, MAX_MAP, RECEIPT, MigrationError, _connect, _digest, _file_id, _iso,
                               _pairs, _require_offline, _schema, _source_stamp)
from .timecard import Input, Holiday

ACT = "migration.calendar."
MAX_ROWS = 50_000
SOURCE = {
    "empresas":{"id"},"funcionarios":{"id","empresa_id","nome","data_admissao","data_demissao"},
    "feriados":{"id","data","descricao","contexto_tipo","empresa_id","departamento_id","regra_jornada",
                "regra_compensacao","observacoes","ativo"},
    "feriados_empresas":{"feriado_id","empresa_id"},"feriados_departamentos":{"feriado_id","departamento_id"},
    "ferias_colaboradores":{"id","funcionario_id","data_inicial","data_final","ativo","status",
                           "cancelado_em","cancelado_por","motivo_cancelamento"},
    "batidas":{"id","funcionario_id","data_referencia","ativo"},
    "ocorrencias_ponto":{"id","funcionario_id","data_referencia"},
    "avisos_previos":{"id","funcionario_id","data_inicio","data_fim","data_fim_projetado","ativo","status"},
}
TARGET = {
    "company":{"id","name"},"account":{"username","administrator"},
    "employee":{"id","company_id","identifier","name","admitted","dismissed"},
    "holiday":{"id","company_id","day","name","actor"},"org_holiday":{"id","company_id","day","active"},
    "absence":{"id","employee_id","start","end","kind","reason","actor"},
    "schedule_notice":{"employee_id","start","end"},"daily_allowance":{"id","employee_id","day","void_at"},
    "timebank_entry":{"id","company_id","employee_id","day"},
    "timebank_compensation":{"id","company_id","employee_id","day"},
    "closing":{"id","employee_id","month","sha256"},"device":{"id","company_id"},
    "mark":{"device_id","nsr","worker","local_day"},"manual_punch":{"id","employee_id","local_day"},
    "configuration_audit":{"id","actor","action","entity","details"},
}


class VacationMap(Input):
    source_vacation_id: ID
    source_employee_id: ID
    target_employee_id: ID


class Manifest(Input):
    version: Annotated[int,Field(strict=True,ge=1,le=1)]
    source_company_id: ID
    target_company_id: ID
    actor: Annotated[str,StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,64}$")]
    start: date
    end: date
    scope: Literal["reconcile","simple_only"]
    holiday_ids: Annotated[list[ID],Field(max_length=250)] = Field(default_factory=list)
    vacations: Annotated[list[VacationMap],Field(max_length=250)] = Field(default_factory=list)

    @field_validator("start","end",mode="before")
    @classmethod
    def calendar_date(cls,value):
        return _iso(value)

    @model_validator(mode="after")
    def ranges(self):
        # Last fully elapsed civil day in every supported offset; never treat current/future leave as history.
        today=datetime.now(timezone(timedelta(hours=-12))).date()
        if not 1<=len(self.holiday_ids)+len(self.vacations)<=250 or not 0<=(self.end-self.start).days<366 or self.end>=today:
            raise ValueError("Limite histórico do manifesto")
        if len(set(self.holiday_ids))!=len(self.holiday_ids) or len({r.source_vacation_id for r in self.vacations})!=len(self.vacations):
            raise ValueError("Identificadores duplicados")
        pairs={(r.source_employee_id,r.target_employee_id) for r in self.vacations}
        if len(pairs)!=len({p[0] for p in pairs}) or len(pairs)!=len({p[1] for p in pairs}):
            raise ValueError("Mapeamento de colaboradores não é um para um")
        return self


@dataclass
class Record:
    kind: str
    sid: int
    start: date | None = None
    end: date | None = None
    name: str | None = None
    person: VacationMap | None = None
    source_person: sqlite3.Row | None = None
    blocked: set[str] = field(default_factory=set)


def _load(path):
    with path.open("rb") as f:
        raw=f.read(MAX_MAP+1)
    if len(raw)>MAX_MAP:
        raise MigrationError("Mapa acima de 128 KiB")
    try:
        m=Manifest.model_validate(json.loads(raw,object_pairs_hook=_pairs))
    except (ValueError,TypeError,UnicodeError,RecursionError):
        raise MigrationError("Mapa de calendário inválido: confira IDs, ator, datas ISO passadas e o escopo v1") from None
    m.holiday_ids.sort();m.vacations.sort(key=lambda x:x.source_vacation_id)
    return m


def _read(db,sql,args=()):
    rows=db.execute(sql,args).fetchmany(MAX_ROWS+1)
    if len(rows)>MAX_ROWS:
        raise MigrationError("Recorte ultrapassa 50.000 registros")
    return rows


def _one(db,sql,args):
    rows=db.execute(sql,args).fetchmany(2)
    return rows[0] if len(rows)==1 else None


def _nonblank(value):
    return value is not None and (not isinstance(value,str) or value.strip()!="")

def _offset(day,n):
    return date.fromordinal(max(date.min.toordinal(),min(date.max.toordinal(),day.toordinal()+n)))


def _source_collision(db,m,rec):
    a,b=_offset(rec.start,-1).isoformat(),_offset(rec.end,1).isoformat()
    employee=rec.person.source_employee_id if rec.person else None
    qargs=(m.source_company_id,employee,employee)
    # Company and department scopes can overlap in the legacy calculator. Department and
    # operational holidays cannot be proven disjoint without historic assignments.
    if db.execute("""SELECT 1 FROM feriados h WHERE h.ativo=1 AND h.id<>? AND h.data BETWEEN ? AND ?
        AND (h.contexto_tipo<>'empresa' OR h.empresa_id=? OR h.empresa_id IS NULL OR EXISTS(
              SELECT 1 FROM feriados_empresas x WHERE x.feriado_id=h.id AND x.empresa_id=?)) LIMIT 1""",
        (rec.sid if rec.kind=="holiday" else 0,a,b,m.source_company_id,m.source_company_id)).fetchone():
        rec.blocked.add("feriado_sobreposto_ou_contexto_legado")
    probes={
        "ferias_legadas_sobrepostas":("""ferias_colaboradores x JOIN funcionarios f ON f.id=x.funcionario_id""",
          "x.id<>? AND x.ativo=1 AND x.status<>'cancelado' AND x.data_inicial<=? AND x.data_final>=?",
          (rec.sid if rec.kind=="vacation" else 0,b,a)),
        "ocorrencia_legada_sobreposta":("""ocorrencias_ponto x JOIN funcionarios f ON f.id=x.funcionario_id""",
          "x.data_referencia BETWEEN ? AND ?",(a,b)),
        "aviso_legado_sobreposto":("""avisos_previos x JOIN funcionarios f ON f.id=x.funcionario_id""",
          "x.ativo=1 AND x.status<>'cancelado' AND x.data_inicio<=? AND MAX(x.data_fim,COALESCE(x.data_fim_projetado,x.data_fim))>=?",(b,a)),
        "marcacao_legada_sobreposta":("""batidas x JOIN funcionarios f ON f.id=x.funcionario_id""",
          "COALESCE(x.ativo,1)=1 AND x.data_referencia BETWEEN ? AND ?",(a,b)),
    }
    for code,(tables,predicate,args) in probes.items():  # fixed clauses, no input interpolation
        if db.execute(f"SELECT 1 FROM {tables} WHERE f.empresa_id=? AND (? IS NULL OR f.id=?) AND {predicate} LIMIT 1", qargs+args).fetchone():
            rec.blocked.add(code)


def _source(path,m):
    stamp,content=_source_stamp(path)
    people_sql="SELECT nome,data_admissao,data_demissao FROM funcionarios WHERE id=? AND empresa_id=?"
    with closing(_connect(path,"mode=ro&immutable=1")) as db:
        _schema(db,SOURCE,"da origem")
        if not _one(db,"SELECT id FROM empresas WHERE id=?",(m.source_company_id,)):
            raise MigrationError("Empresa legada não encontrada")
        prepared=[]
        for sid in m.holiday_ids:
            r=Record("holiday",sid)
            h=_one(db,"""SELECT data,descricao,contexto_tipo,empresa_id,departamento_id,
                regra_jornada,regra_compensacao,observacoes,ativo FROM feriados WHERE id=?""",(sid,))
            if not h:
                r.blocked.add("feriado_ausente_ou_ambiguo")
            else:
                rel=_read(db,"SELECT empresa_id FROM feriados_empresas WHERE feriado_id=? ORDER BY empresa_id",(sid,))
                rels=[x[0] for x in rel]
                dept=db.execute("SELECT 1 FROM feriados_departamentos WHERE feriado_id=? LIMIT 1",(sid,)).fetchone()
                if h["contexto_tipo"]!="empresa" or h["empresa_id"]!=m.source_company_id or rels not in ([],[m.source_company_id]) or dept or h["departamento_id"] is not None:
                    r.blocked.add("contexto_feriado_nao_equivalente")
                if h["ativo"]!=1 or type(h["ativo"]) is not int:
                    r.blocked.add("feriado_inativo_ou_ambiguo")
                if any(_nonblank(h[f]) for f in ("regra_jornada","regra_compensacao","observacoes")):
                    r.blocked.add("politica_ou_observacao_sem_equivalencia")
                try:
                    if not isinstance(h["descricao"],str) or not h["descricao"].isprintable():
                        raise ValueError
                    valid=Holiday(day=_iso(h["data"]),name=h["descricao"])
                    r.start=r.end=valid.day;r.name=valid.name
                except ValueError:
                    r.blocked.add("data_ou_descricao_invalida")
            prepared.append(r)
        for person in m.vacations:
            r=Record("vacation",person.source_vacation_id,person=person)
            f=_one(db,people_sql,(person.source_employee_id,m.source_company_id))
            h=_one(db,"""SELECT data_inicial,data_final,ativo,status,cancelado_em,cancelado_por,motivo_cancelamento
                FROM ferias_colaboradores WHERE id=? AND funcionario_id=?""",
                   (r.sid,person.source_employee_id)) if f else None
            if not f or not h:
                r.blocked.add("ferias_fora_do_vinculo_ou_ausentes")
            else:
                r.source_person=f
                if (type(h["ativo"]) is not int or h["ativo"]!=1 or h["status"]!="concluido"
                    or any(_nonblank(h[k]) for k in ("cancelado_em","cancelado_por","motivo_cancelamento"))):
                    r.blocked.add("ferias_nao_concluidas_ou_ambiguas")
                try:
                    r.start=_iso(h["data_inicial"]);r.end=_iso(h["data_final"])
                    if not _iso(f["data_admissao"])<=r.start<=r.end or (f["data_demissao"] is not None and r.end>=_iso(f["data_demissao"])):
                        raise ValueError
                except ValueError:
                    r.blocked.add("datas_ou_vigencia_inseguras")
            prepared.append(r)
        for r in prepared:
            if r.start and r.end and not m.start<=r.start<=r.end<=m.end:
                r.blocked.add("fora_do_recorte_integral")
            if not r.blocked:
                _source_collision(db,m,r)
    if _source_stamp(path)!=(stamp,content):
        raise MigrationError("A cópia do backup mudou durante a leitura")
    return stamp,content,prepared


def _norm(value):
    return unicodedata.normalize("NFC",value.strip())


def _matches_employee(old,cur,r):
    try:
        old_end=_iso(old["data_demissao"]) if old["data_demissao"] is not None else None
        end=_iso(cur["dismissed"]) if cur["dismissed"] is not None else None
        return (_norm(old["nome"])==_norm(cur["name"]) and _iso(old["data_admissao"])==_iso(cur["admitted"])
                and (old_end is None)==(end is None)
                and (end is None or (r.end<=end and old_end-end in (timedelta(0),timedelta(1)))))
    except (ValueError,TypeError,AttributeError):
        return False


def _audit_details(content,m,r):
    return json.dumps({"origin_sha256":content,"source_company_id":m.source_company_id,
        "source_id":r.sid,"target_company_id":m.target_company_id,
        "target_employee_id":r.person.target_employee_id if r.person else None},
        sort_keys=True,separators=(",",":"))


def _prior(db,m,r,existing,content):
    if len(existing)!=1:
        return False
    row=existing[0]
    if r.kind=="holiday":
        exact=row["day"]==r.start.isoformat() and row["name"]==r.name
    else:
        exact=(row["start"],row["end"],row["kind"],row["reason"])==(r.start.isoformat(),r.end.isoformat(),"vacation",_reason(r))
    return exact and row["actor"]==m.actor and bool(db.execute("""SELECT 1 FROM configuration_audit
        WHERE action=? AND entity=? AND actor=? AND details=? LIMIT 1""",
        (ACT+r.kind,str(row["id"]),m.actor,_audit_details(content,m,r))).fetchone())


def _reason(r):
    return f"Transferência histórica offline de férias concluídas #{r.sid}."


def _destination(db,m,r,content):
    if r.blocked:
        return [],False
    cid=m.target_company_id; eid=r.person.target_employee_id if r.person else None
    company_scope=(cid,eid,eid)
    margin=(_offset(r.start,-1).isoformat(),_offset(r.end,1).isoformat())
    extended=(_offset(r.start,-6).isoformat(),_offset(r.end,6).isoformat())
    state={}
    if r.person:
        employee=_one(db,"SELECT id,identifier,name,admitted,dismissed FROM employee WHERE id=? AND company_id=?",(eid,cid))
        if not employee or not _matches_employee(r.source_person,employee,r):
            r.blocked.add("destino_vinculo_ou_vigencia_divergente")
            return [],False
        state["employee"]=dict(employee)
    def collect(tag,sql,args):
        rows=_read(db,sql,args)
        state[tag]=[list(x) for x in rows]
        return rows
    existing_h=collect("feriado_destino_sobreposto","SELECT id,day,name,actor FROM holiday WHERE company_id=? AND day BETWEEN ? AND ? ORDER BY id",(cid,*margin))
    existing_a=collect("ausencia_destino_sobreposta","""SELECT a.id,a.start,a.end,a.kind,a.reason,a.actor
        FROM absence a JOIN employee e ON e.id=a.employee_id WHERE e.company_id=? AND (? IS NULL OR e.id=?)
        AND a.start<=? AND a.end>=? ORDER BY a.id""",(*company_scope,margin[1],margin[0]))
    prior=_prior(db,m,r,existing_h if r.kind=="holiday" else existing_a,content)
    if existing_h and not (prior and r.kind=="holiday"):
        r.blocked.add("feriado_destino_sobreposto")
    if existing_a and not (prior and r.kind=="vacation"):
        r.blocked.add("ausencia_destino_sobreposta")
    queries={
        "feriado_contextual_destino_sobreposto":("""SELECT id,day,active FROM org_holiday
            WHERE (company_id=? OR company_id IS NULL) AND day BETWEEN ? AND ? ORDER BY id""",(cid,*margin)),
        "aviso_destino_sobreposto":("""SELECT n.employee_id,n.start,n.end FROM schedule_notice n
            JOIN employee e ON e.id=n.employee_id WHERE e.company_id=? AND (? IS NULL OR e.id=?)
            AND n.start<=? AND n.end>=? ORDER BY n.employee_id""",(*company_scope,margin[1],margin[0])),
        "abono_destino_sobreposto":("""SELECT d.id,d.day FROM daily_allowance d JOIN employee e ON e.id=d.employee_id
            WHERE e.company_id=? AND (? IS NULL OR e.id=?) AND d.day BETWEEN ? AND ? ORDER BY d.id""",(*company_scope,*margin)),
        "competencia_fechada_ou_adjacente":("""SELECT c.id,c.month,c.sha256 FROM closing c JOIN employee e ON e.id=c.employee_id
            WHERE e.company_id=? AND (? IS NULL OR e.id=?) AND c.month BETWEEN ? AND ? ORDER BY c.id""",(*company_scope,extended[0][:7],extended[1][:7])),
        "marcacao_afd_destino_sobreposta":("""SELECT m.device_id,m.nsr,m.local_day FROM mark m JOIN device d ON d.id=m.device_id
            WHERE d.company_id=? AND (? IS NULL OR EXISTS (SELECT 1 FROM employee e
             WHERE e.id=? AND e.company_id=d.company_id AND e.identifier=m.worker))
             AND m.local_day BETWEEN ? AND ? ORDER BY m.device_id,m.nsr""",(*company_scope,*margin)),
        "marcacao_manual_destino_sobreposta":("""SELECT p.id,p.local_day FROM manual_punch p JOIN employee e ON e.id=p.employee_id
            WHERE e.company_id=? AND (? IS NULL OR e.id=?) AND p.local_day BETWEEN ? AND ? ORDER BY p.id""",(*company_scope,*margin)),
    }
    for table in ("timebank_entry","timebank_compensation"):
        queries["consolidacao_"+table]=(
            f"SELECT id,day FROM {table} WHERE company_id=? AND (? IS NULL OR employee_id=?) AND day BETWEEN ? AND ? ORDER BY id",
            (*company_scope,*extended))
    for tag,(sql,args) in queries.items():
        if collect(tag,sql,args):
            r.blocked.add(tag)
    # Preserve closed/adjacent derived state. Even a repeat then reports the overlap rather than changing anything.
    return state,prior


def run(backup:Path,destination:Path,mapping:Path,expected:str|None=None):
    if expected is not None and not RECEIPT.fullmatch(expected):
        raise MigrationError("Recibo de prévia inválido")
    backup,destination,mapping=(p.resolve(strict=True) for p in (backup,destination,mapping))
    identities=[_file_id(p)[:2] for p in (backup,destination,mapping)]
    if len(set(identities))!=3:
        raise MigrationError("Backup, mapa e destino devem ser arquivos distintos")
    m=_load(mapping)
    if expected is not None and m.scope!="simple_only":
        raise MigrationError("Este manifesto é somente para conferência; gravação bloqueada")
    stamp,content,records=_source(backup,m)
    with closing(_connect(destination,"mode="+("ro" if expected is None else "rw"))) as db:
        with db:
            db.execute("BEGIN" if expected is None else "BEGIN IMMEDIATE")
            _schema(db,TARGET,"do destino")
            company=_one(db,"SELECT id,name FROM company WHERE id=?",(m.target_company_id,))
            actor=_one(db,"SELECT username,administrator FROM account WHERE username=?",(m.actor,))
            if not company or not actor or actor["administrator"]!=1:
                raise MigrationError("Informe empresa existente e ator administrador no destino")
            state=[]; results=[]; pending=[]; summary=Counter(); examined=0
            for r in records:
                values,prior=_destination(db,m,r,content)
                examined+=sum(len(v) for v in values.values()) if values else 0
                if examined>MAX_ROWS:
                    raise MigrationError("Somatório de linhas de destino ultrapassa o limite do recorte")
                state.append([values,prior])
                status="blocked" if r.blocked else "unchanged" if prior else "ready"
                summary[status]+=1
                if status=="ready":
                    pending.append(r)
                results.append({"kind":r.kind,"source_id":r.sid,"status":status,"reasons":sorted(r.blocked)})
            plan=_digest(["calendar-v1",content,m.model_dump(mode="json"),dict(company),str(destination),identities[1]])
            current=_digest([state,results]);receipt=plan+":"+current
            result={"mode":"preview" if expected is None else "apply","scope":m.scope,"source_company_id":m.source_company_id,
                    "target_company_id":m.target_company_id,"summary":dict(summary),"rows":results,"inserted":0,"receipt":receipt}
            if expected is not None:
                p,s=expected.split(":")
                if p!=plan or (s!=current and pending):
                    raise MigrationError("Prévia vencida; gere novo recibo")
                if summary["blocked"]:
                    raise MigrationError("Há conflito ou semântica não homologada; lote inteiro não aplicado")
                for r in pending:
                    if r.kind=="holiday":
                        eid=db.execute("INSERT INTO holiday(company_id,day,name,actor) VALUES (?,?,?,?)",
                            (m.target_company_id,r.start.isoformat(),r.name,m.actor)).lastrowid
                    else:
                        eid=db.execute("""INSERT INTO absence(employee_id,start,end,kind,reason,actor)
                            VALUES (?,?,?,'vacation',?,?)""",
                            (r.person.target_employee_id,r.start.isoformat(),r.end.isoformat(),_reason(r),m.actor)).lastrowid
                    db.execute("INSERT INTO configuration_audit(actor,action,entity,details) VALUES (?,?,?,?)",
                        (m.actor,ACT+r.kind,str(eid),_audit_details(content,m,r)))
                    result["inserted"]+=1
            _require_offline(backup)
            if _file_id(backup)!=stamp or _file_id(destination)[:2]!=identities[1]:
                raise MigrationError("A origem ou o destino mudou durante a operação; lote interrompido")
        return result


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    subs=cli.add_subparsers(dest="command",required=True)
    for command in ("preview","apply"):
        p=subs.add_parser(command)
        p.add_argument("--backup",type=Path,required=True)
        p.add_argument("--destination",type=Path,required=True)
        p.add_argument("--map",type=Path,required=True,dest="mapping")
        if command=="apply":
            p.add_argument("--receipt",required=True)
    a=cli.parse_args()
    try:
        print(json.dumps(run(a.backup,a.destination,a.mapping,getattr(a,"receipt",None)),ensure_ascii=False,indent=2))
    except MigrationError as exc:
        cli.exit(2,f"Calendário interrompido: {exc}\n")
    except (OSError,sqlite3.Error,ValueError,RecursionError):
        cli.exit(2,"Calendário interrompido: erro no arquivo ou SQLite; nenhum lote incompleto foi aplicado.\n")


if __name__=="__main__":
    main()
