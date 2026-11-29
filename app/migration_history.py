"""Offline reconciliation of legacy punches; opt-in transfer of proven manual rows only."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from typing import Annotated, Literal
import unicodedata
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from pydantic import Field, StringConstraints

from . import manual
from .migration_people import (ID, MAX_MAP, RECEIPT, MigrationError, _connect, _digest,
                               _file_id, _iso, _pairs, _require_offline, _schema, _source_stamp)
from .timecard import Input, MONTH, month_range

ACTOR = "migracao-historico-offline"
MAX_ROWS = 100_000
SOURCE = {
    "empresas": {"id"}, "funcionarios": {"id", "empresa_id", "nome", "data_admissao", "data_demissao"},
    "batidas": {"id","funcionario_id","equipamento_id","afd_importacao_id","afd_layout_portaria",
                "justificativa_id","manual_ajuste","validado","data_referencia","hora","nsr","origem",
                "ativo","status","duplicada_de_id","inativada_em","inativada_motivo","reativada_em"},
    "batidas_ignoradas_afd": {"batida_id_origem","funcionario_id","data_referencia"},
    "afd_importacoes": {"id","empresa_id","conteudo_bruto"},
    "afd_marcacoes": {"id","importacao_id","nsr","funcionario_id","data_hora_marcacao","status"},
}
TARGET = {
    "company":{"id","name"},"employee":{"id","company_id","identifier","name","admitted","dismissed"},
    "closing":{"id","employee_id","month","sha256"},"device":{"id","company_id","timezone"},
    "mark":{"device_id","nsr","worker","local_day","occurred_at"},
    "review":{"id","device_id","nsr","decision"},
    "punch_batch":{"id","employee_id","month","request_key","actor","digest"},
    "manual_punch":{"id","employee_id","batch_id","position","local_day","time","timezone","occurred_at","reason"},
    "manual_void":{"manual_id"},
}


class PersonMap(Input):
    source_employee_id: ID
    target_employee_id: ID
    timezone: Annotated[str,StringConstraints(min_length=1,max_length=80)]


class Manifest(Input):
    version: Annotated[int,Field(strict=True,ge=1,le=1)]
    source_company_id: ID
    target_company_id: ID
    month: MONTH
    scope: Literal["reconcile","manual_only"]
    rows: Annotated[list[PersonMap],Field(min_length=1,max_length=250)]


def _load(path):
    with path.open("rb") as f:
        raw=f.read(MAX_MAP+1)
    if len(raw)>MAX_MAP:
        raise MigrationError("Mapa acima de 128 KiB")
    try:
        m=Manifest.model_validate(json.loads(raw,object_pairs_hook=_pairs))
        for r in m.rows:
            ZoneInfo(r.timezone)
    except (ValueError,UnicodeError,RecursionError,ZoneInfoNotFoundError):
        raise MigrationError("Mapa v1 inválido ou fuso IANA não reconhecido") from None
    for k in ("source_employee_id","target_employee_id"):
        if len({getattr(r,k) for r in m.rows})!=len(m.rows):
            raise MigrationError("Mapeamento de colaboradores não é um para um")
    m.rows.sort(key=lambda row:row.source_employee_id)
    return m


def _bounded(cursor):
    rows=cursor.fetchmany(MAX_ROWS+1)
    if len(rows)>MAX_ROWS:
        raise MigrationError("Recorte ultrapassa 100.000 registros; nenhuma migração foi tentada")
    return rows


def _one(db,sql,args,label):
    rows=db.execute(sql,args).fetchmany(2)
    if len(rows)!=1:
        raise MigrationError(label)
    return rows[0]


def _minute(value):
    if isinstance(value,str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9](?::00)?",value):
        return value[:5]
    raise ValueError


def _nonblank(value):
    return value is not None and (not isinstance(value,str) or value.strip()!="")


def _legacy_candidates(db,m,employees):
    marks=_bounded(db.execute("""SELECT b.id,b.funcionario_id,b.data_referencia,b.hora,b.origem,b.nsr,b.ativo,b.validado,
        b.status,b.manual_ajuste,b.equipamento_id,b.afd_importacao_id,b.afd_layout_portaria,b.justificativa_id,
        b.duplicada_de_id,b.inativada_em,b.inativada_motivo,b.reativada_em FROM batidas b
        JOIN funcionarios f ON f.id=b.funcionario_id WHERE f.empresa_id=? AND substr(b.data_referencia,1,7)=?
        ORDER BY b.id""",(m.source_company_id,m.month)))
    ignored=_bounded(db.execute("""SELECT b.batida_id_origem,b.funcionario_id,b.data_referencia
        FROM batidas_ignoradas_afd b JOIN funcionarios f ON f.id=b.funcionario_id
        WHERE f.empresa_id=? AND substr(b.data_referencia,1,7)=?""",(m.source_company_id,m.month)))
    afd=_bounded(db.execute("""SELECT a.importacao_id,a.nsr,a.status,a.funcionario_id,a.data_hora_marcacao,
        f.empresa_id,i.conteudo_bruto IS NOT NULL AS text_present FROM afd_marcacoes a
        JOIN afd_importacoes i ON i.id=a.importacao_id LEFT JOIN funcionarios f ON f.id=a.funcionario_id
        WHERE i.empresa_id=? AND substr(a.data_hora_marcacao,1,7)=?""",(m.source_company_id,m.month)))
    # Even if an import has contradictory company metadata, do not insert a pure-manual duplicate
    # for an explicitly mapped person; that evidence stays excluded from archive inventories.
    linked_afd=_bounded(db.execute("""SELECT a.funcionario_id,a.data_hora_marcacao FROM afd_marcacoes a
        JOIN funcionarios f ON f.id=a.funcionario_id WHERE f.empresa_id=? AND substr(a.data_hora_marcacao,1,7)=?""",
        (m.source_company_id,m.month)))
    dates_with_adjustments={(r["funcionario_id"],r["data_referencia"]) for r in ignored}
    ignored_ids={r["batida_id_origem"] for r in ignored if r["batida_id_origem"] is not None}
    duplicates=Counter((r["funcionario_id"],r["data_referencia"],r["hora"][:5])
                      for r in marks if isinstance(r["hora"],str))
    known_afd={(r["funcionario_id"],r["data_hora_marcacao"][:10],r["data_hora_marcacao"][11:16])
               for r in linked_afd if isinstance(r["data_hora_marcacao"],str)}
    selected={r.source_employee_id:r for r in m.rows}
    counts=Counter()
    afd_counts=Counter()
    out=defaultdict(list)
    read_only_afd=defaultdict(set)
    for r in afd:
        code=r["status"]
        if r["empresa_id"] is None:
            afd_counts["sem_colaborador_resolvido"]+=1
        elif r["empresa_id"]!=m.source_company_id:
            afd_counts["vinculo_outra_empresa"]+=1
        if code not in ("importada","duplicada","muito_proxima","ignorada_ajuste","sem_funcionario"):
            code="outro_estado"
        afd_counts["estado_"+code]+=1
        if _nonblank(r["nsr"]):
            afd_counts["linhas_com_nsr_nao_transferidas"]+=1
        if r["empresa_id"]==m.source_company_id and r["funcionario_id"] in selected:
            stamp=r["data_hora_marcacao"]
            try:
                if not isinstance(stamp,str) or stamp[10:11]!="T":
                    raise ValueError
                day=_iso(stamp[:10])
                hm=_minute(stamp[11:16])
            except ValueError:
                afd_counts["instante_normalizado_invalido"]+=1
            else:
                read_only_afd[r["funcionario_id"]].add((day.isoformat(),hm))
    for r in marks:
        eid=r["funcionario_id"]
        if _nonblank(r["nsr"]):
            counts["linhas_com_nsr_nao_transferidas"]+=1
        if eid not in selected:
            counts["nao_mapeada"]+=1
            continue
        if _nonblank(r["nsr"]) or any(r[k] is not None for k in ("equipamento_id","afd_importacao_id","afd_layout_portaria")):
            counts["nsr_ou_origem_equipamento"]+=1
            continue
        if r["origem"]!="manual":
            counts["origem_nao_manual_pura"]+=1
            continue
        if (any(type(r[k]) is not int or r[k]!=1 for k in ("ativo","validado")) or r["status"]!="ativa"
                or any(r[k] is not None for k in ("duplicada_de_id","inativada_em","inativada_motivo","reativada_em"))):
            counts["inativa_ou_estado_inseguro"]+=1
            continue
        if (type(r["manual_ajuste"]) is not int or r["manual_ajuste"]!=0 or r["justificativa_id"] is not None
                or (eid,r["data_referencia"]) in dates_with_adjustments or r["id"] in ignored_ids):
            counts["tratamento_ou_supressao"]+=1
            continue
        try:
            if type(r["id"]) is not int or r["id"]<1:
                raise ValueError
            day=_iso(r["data_referencia"]); hm=_minute(r["hora"])
            admitted=_iso(employees[eid]["data_admissao"])
            last=employees[eid]["data_demissao"]
            if day<admitted or (last is not None and day>=_iso(last)):
                raise ValueError
            step=manual.Add(action="add",day=day,time=hm,timezone=selected[eid].timezone,
                reason=f"Importação histórica offline: batida manual #{r['id']} da empresa legada #{m.source_company_id}.")
            manual.instant(step)
        except (ValueError,HTTPException,OverflowError):
            counts["data_hora_fuso_ou_vigencia_ambigua"]+=1
            continue
        if duplicates[(eid,day.isoformat(),hm)]!=1 or (eid,day.isoformat(),hm) in known_afd:
            counts["coincidencia_no_legado_rever"]+=1
            continue
        out[eid].append(step)
        counts["manuais_candidatas"]+=1
    return (dict(counts),{"linhas_no_mes":len(afd),"importacoes_com_linhas":len({r["importacao_id"] for r in afd}),
             "importacoes_com_texto_nas_linhas":len({r["importacao_id"] for r in afd if r["text_present"]}),
             "nenhuma_convertida_em_afd":True,**afd_counts},
            len(ignored),out,read_only_afd)


def _source(path,m):
    initial,content=_source_stamp(path)
    with closing(_connect(path,"mode=ro&immutable=1")) as db:
        _schema(db,SOURCE,"da origem")
        _one(db,"SELECT id FROM empresas WHERE id=?",(m.source_company_id,),"Empresa legada não encontrada")
        employees={x.source_employee_id:_one(db,"""SELECT nome,data_admissao,data_demissao FROM funcionarios
            WHERE empresa_id=? AND id=?""",(m.source_company_id,x.source_employee_id),
            "Colaborador legado fora da empresa informada, ausente ou ambíguo") for x in m.rows}
        for e in employees.values():
            try:
                start=_iso(e["data_admissao"])
                if e["data_demissao"] is not None and _iso(e["data_demissao"])<start:
                    raise ValueError
                if not isinstance(e["nome"],str) or not e["nome"].strip() or not e["nome"].isprintable():
                    raise ValueError
            except ValueError:
                raise MigrationError("Nome ou vigência do vínculo legado não permite vincular o histórico") from None
        inventory=_legacy_candidates(db,m,employees)
    if _source_stamp(path)!=(initial,content):
        raise MigrationError("A cópia do backup mudou durante a leitura")
    return initial,content,employees,inventory


def _name(value):
    return unicodedata.normalize("NFC",value.strip())


def _dest_employee(db,cid,row,old):
    current=_one(db,"SELECT * FROM employee WHERE company_id=? AND id=?",(cid,row.target_employee_id),
                 "Colaborador de destino fora da empresa, ausente ou ambíguo")
    try:
        source_end=_iso(old["data_demissao"]) if old["data_demissao"] is not None else None
        dest_end=_iso(current["dismissed"]) if current["dismissed"] is not None else None
        if (_name(old["nome"])!=_name(current["name"]) or _iso(old["data_admissao"])!=_iso(current["admitted"])
                or (source_end is None)!=(dest_end is None)
                or (source_end and source_end-dest_end not in (timedelta(0),timedelta(1)))):
            raise ValueError
    except (ValueError,TypeError,AttributeError):
        raise MigrationError(f"Revise identidade e vigência do cadastro destino #{row.target_employee_id}") from None
    return current


def _batches(content,m,row,values):
    for first in range(0,len(values),100):
        # The key makes the exact snapshot replayable, never mixes people or installations.
        key="historico_"+_digest([content,m.source_company_id,m.target_company_id,m.month,row.model_dump(),first])
        yield manual.Batch(month=m.month,request_key=key,changes=values[first:first+100])


def _batch_identity(batch):
    return sha256(json.dumps(batch.model_dump(mode="json",exclude={"request_key"}),
                             sort_keys=True,separators=(",",":")).encode()).hexdigest()


def _state(db,cid,emp,month,batches,normalized):
    start,end=month_range(month)
    lo,hi=start.isoformat(),end.isoformat()
    prior=date.fromordinal(max(date.min.toordinal(),start.toordinal()-6)).isoformat()[:7]
    later=date.fromordinal(min(date.max.toordinal(),end.toordinal()+6)).isoformat()[:7]
    marks=_bounded(db.execute("""SELECT m.device_id,m.nsr,m.occurred_at,m.local_day,d.timezone,
       (SELECT r.decision FROM review r WHERE r.device_id=m.device_id AND r.nsr=m.nsr ORDER BY r.id DESC LIMIT 1)
       FROM mark m JOIN device d ON d.id=m.device_id WHERE d.company_id=? AND m.worker=?
       AND m.local_day BETWEEN ? AND ? ORDER BY m.local_day,m.device_id,m.nsr""",(cid,emp["identifier"],lo,hi)))
    treatments=_bounded(db.execute("""SELECT p.id,p.batch_id,p.position,p.local_day,p.time,p.timezone,p.occurred_at,p.reason,
       v.manual_id AS voided FROM manual_punch p LEFT JOIN manual_void v ON v.manual_id=p.id
       WHERE p.employee_id=? AND p.local_day BETWEEN ? AND ? ORDER BY p.id""",(emp["id"],lo,hi)))
    mw=defaultdict(list)
    for row in treatments:
        mw[row["batch_id"]].append(row)
    closings={r["month"]:list(r) for r in db.execute("""SELECT month,id,sha256 FROM closing
        WHERE employee_id=? AND month IN (?,?,?) ORDER BY month""",(emp["id"],prior,month,later))}
    def closed_neighbor(day):
        # The web card may inspect days outside the month for the boundary week.
        # Err on the side of preserving closed snapshots, even for a fixed schedule.
        return ((prior in closings and prior!=month and (day-start).days<6)
            or (later in closings and later!=month and (end-day).days<6))
    try:
        afd_by_minute={(r["local_day"],manual.local_hm(r)) for r in marks}
    except (ZoneInfoNotFoundError,ValueError,OverflowError):
        raise MigrationError("Destino tem marca AFD com instante ou fuso inválido; revise antes de conciliar") from None
    manual_by_minute={(r["local_day"],r["time"]) for r in treatments}
    known={}
    candidate_counts=Counter()
    for batch in batches:
        prior_batch=db.execute("""SELECT id,actor,digest,month FROM punch_batch WHERE employee_id=? AND request_key=?""",
                         (emp["id"],batch.request_key)).fetchone()
        known[batch.request_key]=False
        if prior_batch:
            records=mw[prior_batch["id"]]
            if (prior_batch["actor"]==ACTOR and prior_batch["digest"]==_batch_identity(batch) and prior_batch["month"]==month
                    and sorted((r["position"],r["local_day"],r["time"],r["timezone"],r["occurred_at"],r["reason"],r["voided"]) for r in records)
                    ==[(i,x.day.isoformat(),x.time,x.timezone,manual.instant(x),x.reason,None) for i,x in enumerate(batch.changes,1)]):
                known[batch.request_key]=True
                for x in batch.changes:
                    tag="importacao_previa_com_sobreposicao_afd" if (x.day.isoformat(),x.time) in afd_by_minute else "ja_conciliadas"
                    candidate_counts[tag]+=1
            else:
                candidate_counts["importacao_previa_divergente"]+=len(batch.changes)
            continue
        for x in batch.changes:
            target=(x.day.isoformat(),x.time)
            if target in afd_by_minute:
                candidate_counts["conflito_afd_no_mesmo_minuto"]+=1
            elif target in manual_by_minute:
                candidate_counts["conflito_manual_no_mesmo_minuto"]+=1
            elif month in closings:
                candidate_counts["competencia_fechada"]+=1
            elif closed_neighbor(x.day):
                candidate_counts["semana_limite_com_competencia_vizinha_fechada"]+=1
            else:
                candidate_counts["prontas"]+=1
    state=[dict(emp),closings,[list(x) for x in marks],[list(x) for x in treatments],known]
    read_only_counts={
        "minutos_distintos_normalizados":len(normalized),
        "coincidem_com_afd_destino_por_minuto":len(normalized & afd_by_minute),
        "sem_afd_destino_no_mesmo_minuto":len(normalized - afd_by_minute),
    }
    return state,known,candidate_counts,read_only_counts


def run(backup:Path,destination:Path,mapping:Path,expected:str|None=None):
    if expected is not None and not RECEIPT.fullmatch(expected):
        raise MigrationError("Recibo de prévia inválido")
    backup,destination,mapping=(p.resolve(strict=True) for p in (backup,destination,mapping))
    ids=[_file_id(p)[:2] for p in (backup,destination,mapping)]
    if len(set(ids))!=3:
        raise MigrationError("Backup, mapa e destino devem ser arquivos distintos")
    m=_load(mapping)
    if expected is not None and m.scope!="manual_only":
        raise MigrationError("Este manifesto é somente para conciliação; nenhuma gravação permitida")
    stamp,content,employees,(source,afd,ignored,rows,read_only_afd)=_source(backup,m)
    with closing(_connect(destination,"mode="+("ro" if expected is None else "rw"))) as db:
        with db:
            db.execute("BEGIN" if expected is None else "BEGIN IMMEDIATE")
            _schema(db,TARGET,"do destino")
            company=_one(db,"SELECT id,name FROM company WHERE id=?",(m.target_company_id,),
                         "Cadastre e confira a empresa de destino primeiro")
            states=[]; people=[]; pending=[]; totals=Counter(); normalized_totals=Counter(); target_rows=0
            for r in m.rows:
                eid=r.source_employee_id
                emp=_dest_employee(db,m.target_company_id,r,employees[eid])
                batches=list(_batches(content,m,r,rows[eid]))
                state,known,counts,normalized=_state(db,m.target_company_id,emp,m.month,batches,read_only_afd[eid])
                target_rows+=len(state[2])+len(state[3])
                if target_rows>MAX_ROWS:
                    raise MigrationError("Recorte do destino ultrapassa 100.000 registros; lote não aplicado")
                states.append(state); totals.update(counts); normalized_totals.update(normalized)
                people.append({"source_employee_id":eid,"target_employee_id":emp["id"],"reconciliation":dict(counts),"normalized_afd_read_only":normalized})
                pending.extend((emp,b) for b in batches if not known[b.request_key])
            blocked=sum(n for k,n in totals.items() if k not in ("prontas","ja_conciliadas"))
            plan=_digest(["historico-v1",content,m.model_dump(),dict(company),str(destination),ids[1]])
            state=_digest(states)
            result={"mode":"preview" if expected is None else "apply","scope":m.scope,"month":m.month,
                    "source_company_id":m.source_company_id,"target_company_id":m.target_company_id,
                    "legacy_punches":source,"legacy_afd":afd,"legacy_suppression_rows":ignored,
                    "target_reconciliation":dict(totals),"normalized_afd_read_only":dict(normalized_totals),"blocked":blocked,"inserted":0,"rows":people,
                    "receipt":plan+":"+state}
            if expected is not None:
                p,s=expected.split(":")
                if p!=plan or (s!=state and pending):
                    raise MigrationError("Prévia vencida; confira os arquivos e gere novo recibo")
                if blocked:
                    raise MigrationError("Há divergências ou fechamento no destino; lote inteiro não aplicado")
                for emp,batch in pending:
                    try:
                        applied=manual.apply(db,m.target_company_id,emp,batch,ACTOR)
                    except HTTPException as exc:
                        raise MigrationError("Tratamento recusado pelo destino; lote inteiro não aplicado") from exc
                    result["inserted"]+=applied["count"]
            _require_offline(backup)
            if _file_id(backup)!=stamp or _file_id(destination)[:2]!=ids[1]:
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
    except MigrationError as e:
        cli.exit(2,f"Histórico interrompido: {e}\n")
    except (OSError,sqlite3.Error,ValueError,RecursionError):
        cli.exit(2,"Histórico interrompido: erro no arquivo ou SQLite; nenhum lote incompleto foi aplicado.\n")


if __name__=="__main__":
    main()
