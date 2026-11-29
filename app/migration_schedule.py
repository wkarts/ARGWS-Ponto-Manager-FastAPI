"""Copy one demonstrated desktop weekly assignment to a future month in an offline Web copy."""
import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Annotated, Literal
import unicodedata

from pydantic import Field, StringConstraints, field_validator

from .migration_people import (ID, MAX_MAP, RECEIPT, MigrationError, _connect, _digest, _file_id, _iso,
                               _pairs, _require_offline, _schema, _source_stamp)
from .scheduling import AdvancedSchedule
from .timecard import Input, WORKER, minute


ACTION = "migration.schedule.future_weekly"
FLAGS = ("permite_folga_movel","permite_meia_folga","folgas_mensais","suporta_diarista_generico",
         "limite_dias_diarista","semana_alternada_folga")
FIELDS = ("descricao","tipo_jornada","perfil_flexivel","ativo","tolerancia_entrada_minutos",
          "tolerancia_saida_minutos","tolerancia_intervalo_minutos","exige_marcacao_intervalo",
          "modo_tratamento_afd","dia_folga_base","dia_folga_mensal_base","periodo_meia_folga",*FLAGS)
DAY_COLUMNS = ("dia_semana","entrada_1","saida_1","entrada_2","saida_2","carga_prevista_minutos","intervalo_minutos","folga")
SOURCE = {
    "empresas":{"id"},
    "funcionarios":{"id","empresa_id","nome","ativo","data_admissao","data_demissao","jornada_id"},
    "jornadas_trabalho":{"id","empresa_id",*FIELDS},
    "jornada_dias":{"jornada_id",*DAY_COLUMNS},
}
TARGET = {
    "company":{"id","name"},"account":{"username","administrator"},
    "employee":{"id","company_id","identifier","name","admitted","dismissed"},
    "fixed_schedule":{"id","employee_id","effective","name","days","tolerance_in","tolerance_out","actor"},
    "schedule_extension":{"schedule_id","mode","parameters"},
    "configuration_audit":{"actor","action","entity","details"},
    "closing":{"employee_id","month"},
    "schedule_notice":{"employee_id"},
    "absence":{"employee_id","end"},
    "daily_allowance":{"employee_id","day"},
    "timebank_entry":{"employee_id","day"},
    "timebank_compensation":{"employee_id","day"},
    "device":{"id","company_id"},
    "mark":{"device_id","worker","local_day"},
    "manual_punch":{"employee_id","local_day"},
}


class Manifest(Input):
    version: Annotated[int,Field(strict=True,ge=1,le=1)]
    source_company_id: ID
    source_employee_id: ID
    source_schedule_id: ID
    target_company_id: ID
    target_employee_id: ID
    target_afd_identifier: WORKER
    effective: date
    actor: Annotated[str,StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,64}$")]
    confirm_snapshot_not_history: Literal[True]

    @field_validator("effective",mode="before")
    @classmethod
    def iso(cls,value):
        return _iso(value)


def _today():
    # The future competence must not have started even in UTC+14.
    return datetime.now(timezone(timedelta(hours=14))).date()


def _load(path):
    with path.open("rb") as file:
        raw=file.read(MAX_MAP+1)
    if len(raw)>MAX_MAP:
        raise MigrationError("Mapa acima de 128 KiB")
    try:
        value=json.loads(raw,object_pairs_hook=_pairs)
        if value.get("confirm_snapshot_not_history") is not True:
            raise ValueError
        m=Manifest.model_validate(value)
    except (ValueError,TypeError,AttributeError,UnicodeError,RecursionError):
        raise MigrationError("Mapa inválido: indique IDs, data ISO, ator e confirme que a configuração não é histórica") from None
    if m.effective.day!=1 or m.effective<=_today():
        raise MigrationError("A vigência deve começar no primeiro dia de uma competência futura")
    return m


def _one(db,sql,args):
    rows=db.execute(sql,args).fetchmany(2)
    return rows[0] if len(rows)==1 else None


def _name(value):
    if not isinstance(value,str) or not value.isprintable() or not value.strip():
        raise ValueError
    return unicodedata.normalize("NFC",value.strip())


def _day(row):
    wk,first,last,second,end,load,interval,off=tuple(row)
    times=[first,last,second,end]
    times=[s if s is not None else "" for s in times]
    if (type(wk) is not int or not 1<=wk<=7 or type(off) is not int or off not in (0,1)
            or any(type(n) is not int or not 0<=n<=1440 for n in (load,interval))
            or any(not isinstance(s,str) or (s and not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]",s)) for s in times)):
        raise MigrationError("Dia legado contém valor não reconhecido")
    if off:
        if any(times) or load or interval:
            raise MigrationError("Folga legada contradiz horários ou carga registrados")
        return wk,None
    if not (times[0] and times[1]) or bool(times[2])!=bool(times[3]):
        raise MigrationError("A grade não contém pares completos")
    times=[s for s in times if s]
    if times!=sorted(set(times)):
        raise MigrationError("A grade tem pares invertidos, sobrepostos ou virada de dia")
    derived_interval=minute(times[2])-minute(times[1]) if len(times)==4 else 0
    if interval not in (0,derived_interval):
        raise MigrationError("Intervalo informado diverge da grade semanal")
    return wk,{"weekday":wk,"times":times,**({"nominal_minutes":load} if load else {})}


def _source(path,m):
    stamp,content=_source_stamp(path)
    with closing(_connect(path,"mode=ro&immutable=1")) as db:
        _schema(db,SOURCE,"da origem")
        if not _one(db,"SELECT id FROM empresas WHERE id=?",(m.source_company_id,)):
            raise MigrationError("Empresa de origem ausente ou ambígua")
        emp=_one(db,"""SELECT empresa_id,nome,ativo,data_admissao,data_demissao,jornada_id FROM funcionarios WHERE id=?""",
                 (m.source_employee_id,))
        if (not emp or emp["empresa_id"]!=m.source_company_id or type(emp["ativo"]) is not int
                or emp["ativo"]!=1 or emp["data_demissao"] is not None
                or type(emp["jornada_id"]) is not int or emp["jornada_id"]!=m.source_schedule_id):
            raise MigrationError("Vínculo ativo não aponta inequivocamente para a jornada selecionada")
        data=_one(db,f"SELECT empresa_id,{','.join(FIELDS)} FROM jornadas_trabalho WHERE id=?",(m.source_schedule_id,))
        if not data or data["empresa_id"]!=m.source_company_id:
            raise MigrationError("Jornada ausente, ambígua ou sem vínculo explícito com a empresa de origem")
        if (data["tipo_jornada"]!="fixa" or data["ativo"]!=1 or type(data["ativo"]) is not int
                or any(type(data[key]) is not int or data[key]!=0 for key in FLAGS)
                or any(data[key] not in (None,"") for key in
                       ("perfil_flexivel","periodo_meia_folga","dia_folga_base","dia_folga_mensal_base"))
                or data["modo_tratamento_afd"]!="auto"
                or type(data["exige_marcacao_intervalo"]) is not int or data["exige_marcacao_intervalo"]!=1
                or type(data["tolerancia_intervalo_minutos"]) is not int or data["tolerancia_intervalo_minutos"]!=5):
            raise MigrationError("Jornada com regime, tratamento ou parâmetros móveis não equivalentes")
        raw=db.execute(f"SELECT {','.join(DAY_COLUMNS)} FROM jornada_dias WHERE jornada_id=? ORDER BY dia_semana",
                       (m.source_schedule_id,)).fetchmany(8)
        if not 1<=len(raw)<=7:
            raise MigrationError("Quantidade de dias da grade semanal inválida")
        converted=[_day(row) for row in raw]
        if len({wk for wk,_ in converted})!=len(converted):
            raise MigrationError("A grade contém dias duplicados")
        try:
            nom=_name(emp["nome"])
            admission=_iso(emp["data_admissao"])
            if admission>m.effective:
                raise ValueError
            if any(type(data[k]) is not int for k in ("tolerancia_entrada_minutos","tolerancia_saida_minutos")):
                raise ValueError
            schedule=AdvancedSchedule(mode="weekly",name=_name(data["descricao"]),effective=m.effective,
                tolerance_in=data["tolerancia_entrada_minutos"],tolerance_out=data["tolerancia_saida_minutos"],
                days=[day for _,day in converted if day])
        except (ValueError,TypeError):
            raise MigrationError("Horário, identidade do vínculo ou tolerâncias fora da regra suportada") from None
    if _source_stamp(path)!=(stamp,content):
        raise MigrationError("A cópia da origem mudou durante a leitura")
    return stamp,content,(nom,admission.isoformat()),schedule


def _target(db,m,identity):
    _schema(db,TARGET,"do destino")
    c=_one(db,"SELECT id,name FROM company WHERE id=?",(m.target_company_id,))
    actor=_one(db,"SELECT username,administrator FROM account WHERE username=?",(m.actor,))
    if not c or not actor or actor["administrator"]!=1:
        raise MigrationError("O destino exige empresa existente e ator administrador explícito")
    emp=_one(db,"""SELECT id,name,identifier,admitted,dismissed FROM employee WHERE
         id=? AND company_id=? AND identifier=?""",(m.target_employee_id,m.target_company_id,m.target_afd_identifier))
    try:
        if not emp or (_name(emp["name"]),_iso(emp["admitted"]).isoformat())!=identity or emp["dismissed"] is not None:
            raise ValueError
    except (ValueError,TypeError):
        raise MigrationError("Colaborador de destino tem identidade ou admissão divergente") from None
    day=m.effective.isoformat()
    eid=m.target_employee_id
    checks=[
        ("agenda existente", "SELECT 1 FROM fixed_schedule WHERE employee_id=?", (eid,)),
        ("fechamento na competência ou posterior","SELECT 1 FROM closing WHERE employee_id=? AND month>=?",(eid,day[:7])),
        ("aviso cadastrado", "SELECT 1 FROM schedule_notice WHERE employee_id=?", (eid,)),
        ("ocorrência futura", "SELECT 1 FROM absence WHERE employee_id=? AND end>=?", (eid,day)),
        ("abono futuro", "SELECT 1 FROM daily_allowance WHERE employee_id=? AND day>=?", (eid,day)),
        ("saldo futuro", "SELECT 1 FROM timebank_entry WHERE employee_id=? AND day>=?", (eid,day)),
        ("compensação futura", "SELECT 1 FROM timebank_compensation WHERE employee_id=? AND day>=?", (eid,day)),
        ("marcação manual futura", "SELECT 1 FROM manual_punch WHERE employee_id=? AND local_day>=?", (eid,day)),
        ("marcação AFD futura", """SELECT 1 FROM device d JOIN mark p ON p.device_id=d.id
          WHERE d.company_id=? AND p.worker=? AND p.local_day>=?""", (m.target_company_id,emp["identifier"],day)),
    ]
    for reason,sql,args in checks:
        if db.execute(sql+" LIMIT 1",args).fetchone():
            raise MigrationError(f"Aplicação bloqueada: {reason} no destino. Nenhuma agenda será substituída")
    return dict(c),dict(emp)


def run(backup:Path,destination:Path,mapping:Path,expected:str|None=None):
    if expected is not None and not RECEIPT.fullmatch(expected):
        raise MigrationError("Recibo de prévia inválido")
    backup,destination,mapping=(p.resolve(strict=True) for p in (backup,destination,mapping))
    ids=[_file_id(p)[:2] for p in (backup,destination,mapping)]
    if len(set(ids))!=3:
        raise MigrationError("Origem, mapa e destino devem ser arquivos distintos")
    _require_offline(destination)
    m=_load(mapping)
    stamp,content,identity,plan=_source(backup,m)
    with closing(_connect(destination,"mode=ro" if expected is None else "mode=rw")) as db:
        with db:
            db.execute("BEGIN" if expected is None else "BEGIN IMMEDIATE")
            state=_target(db,m,identity)
            schedule=plan.model_dump(mode="json",include={"name","effective","days","mode","tolerance_in","tolerance_out"},exclude_none=True)
            input_hash=_digest(["schedule-future-v1",content,m.model_dump(mode="json"),str(destination),ids[1]])
            receipt=input_hash+":"+_digest([state,schedule])
            inserted=None
            if expected is not None:
                if receipt!=expected:
                    raise MigrationError("Prévia vencida; confira o destino e gere outro recibo")
                inserted=db.execute("""INSERT INTO fixed_schedule(employee_id,effective,name,days,tolerance_in,tolerance_out,actor)
                    VALUES (?,?,?,?,?,?,?)""",(m.target_employee_id,schedule["effective"],schedule["name"],
                        json.dumps(schedule["days"],ensure_ascii=False),plan.tolerance_in,plan.tolerance_out,m.actor)).lastrowid
                db.execute("INSERT INTO schedule_extension(schedule_id,mode,parameters) VALUES (?,'weekly','{}')",(inserted,))
                audit={"origin_sha256":content,"source_company_id":m.source_company_id,"source_employee_id":m.source_employee_id,
                       "source_schedule_id":m.source_schedule_id,"target_company_id":m.target_company_id,
                       "target_employee_id":m.target_employee_id,"effective":schedule["effective"],"receipt":receipt}
                db.execute("INSERT INTO configuration_audit(actor,action,entity,details) VALUES (?,?,?,?)",
                           (m.actor,ACTION,str(inserted),json.dumps(audit,sort_keys=True,separators=(",",":"))))
            _require_offline(backup)
            if _file_id(backup)!=stamp or _file_id(destination)[:2]!=ids[1] or m.effective<=_today():
                raise MigrationError("Arquivos ou limite da competência mudaram durante a operação")
    return {"mode":"preview" if expected is None else "apply","historical":False,"target_employee_id":m.target_employee_id,
            "source_schedule_id":m.source_schedule_id,"schedule":schedule,"receipt":receipt,"inserted_schedule_id":inserted}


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
        cli.exit(2,f"Cópia da jornada interrompida: {exc}\n")
    except (OSError,sqlite3.Error,ValueError,RecursionError):
        cli.exit(2,"Cópia da jornada interrompida: arquivo ou SQLite inválido; nenhuma alteração incompleta foi aplicada.\n")


if __name__=="__main__":
    main()
