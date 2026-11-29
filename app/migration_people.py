"""Cadastro de colaboradores por cópia SQLite offline; execução local supervisionada."""
import argparse
from contextlib import closing
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import stat
import time
from typing import Annotated
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .timecard import Employee, WORKER

MAX_BACKUP = 512 * 1024 * 1024
MAX_MAP = 128 * 1024
MAX_ROWS = 250
ID = Annotated[int, Field(strict=True, ge=1, le=9223372036854775807)]
ISO = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
RECEIPT = re.compile(r"^[a-f0-9]{64}:[a-f0-9]{64}$")
SOURCE = {"empresas":{"id","nome"},
          "funcionarios":{"id","empresa_id","nome","ativo","data_admissao","data_demissao"}}
TARGET = {"company":{"id","name"},"employee":{"id","company_id","identifier","name","admitted","dismissed"}}


class MigrationError(ValueError):
    pass


class MappingRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_employee_id: ID
    target_afd_identifier: WORKER
    dismissed_inclusive: ISO | None = None


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Annotated[int, Field(strict=True, ge=1, le=1)]
    source_company_id: ID
    target_company_id: ID
    rows: Annotated[tuple[MappingRow, ...], Field(min_length=1, max_length=MAX_ROWS)]


def _pairs(entries):
    data = {}
    for k, v in entries:
        if k in data:
            raise MigrationError("Chave JSON repetida no mapa")
        data[k] = v
    return data


def _manifest(path):
    with path.open("rb") as f:
        raw = f.read(MAX_MAP + 1)
    if len(raw) > MAX_MAP:
        raise MigrationError("Mapa acima de 128 KiB")
    try:
        m = Manifest.model_validate(json.loads(raw, object_pairs_hook=_pairs))
    except (ValueError, RecursionError, UnicodeError) as exc:
        if isinstance(exc, MigrationError):
            raise
        raise MigrationError("Mapa JSON inválido; confira os campos do manifesto v1") from None
    if len({r.source_employee_id for r in m.rows}) != len(m.rows) or len({r.target_afd_identifier for r in m.rows}) != len(m.rows):
        raise MigrationError("IDs de origem ou identificadores AFD duplicados no mapa")
    return m


def _digest(obj):
    return sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()


def _file_id(path):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise MigrationError("Selecione arquivos regulares existentes")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _require_offline(path):
    for suffix in ("-wal", "-journal"):
        side = path.with_name(path.name + suffix)
        if side.exists() and side.stat().st_size:
            raise MigrationError("WAL/journal presente na origem; use backup consistente e offline")


def _source_stamp(path):
    before = _file_id(path)
    if before[2] > MAX_BACKUP:
        raise MigrationError("Backup acima de 512 MiB; use cópia de laboratório compatível")
    _require_offline(path)
    digest = sha256()
    with path.open("rb") as f:
        if f.read(16) != b"SQLite format 3\0":
            raise MigrationError("Cabeçalho SQLite não reconhecido")
        f.seek(0)
        total = 0
        for piece in iter(lambda: f.read(1024*1024), b""):
            total += len(piece)
            if total > MAX_BACKUP:
                raise MigrationError("Backup acima de 512 MiB")
            digest.update(piece)
    if _file_id(path) != before:
        raise MigrationError("A cópia do backup mudou durante a leitura")
    return before, digest.hexdigest()


def _schema(db, expected, side):
    tables = {name:kind for schema,name,kind,*_ in db.execute("PRAGMA table_list") if schema=="main"}
    for table, required in expected.items():
        if tables.get(table)!="table":
            raise MigrationError(f"Esquema {side} não reconhecido: {table} não é tabela comum")
        columns = {row[1] for row in db.execute(f'PRAGMA table_xinfo("{table}")') if row[6] == 0}
        if not required <= columns:
            raise MigrationError(f"Esquema {side} não reconhecido: colunas obrigatórias ausentes em {table}")


def _connect(path, mode, budget=15):
    db = sqlite3.connect(path.as_uri()+"?"+mode,uri=True,timeout=2)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA foreign_keys=ON")
    if mode.startswith("mode=ro"):
        db.execute("PRAGMA query_only=ON")
    deadline = time.monotonic()+budget
    db.set_progress_handler(lambda:int(time.monotonic()>deadline),5000)
    return db


def _iso(value):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value):
        raise ValueError
    return date.fromisoformat(value)


def _record(row, selection):
    try:
        admitted = _iso(row["data_admissao"])
        legacy_end = _iso(row["data_demissao"]) if row["data_demissao"] is not None else None
        if type(row["ativo"]) is not int or row["ativo"] not in (0,1) or (row["ativo"]==0 and legacy_end is None):
            raise ValueError
        chosen = _iso(selection.dismissed_inclusive) if selection.dismissed_inclusive is not None else None
        if legacy_end:
            # No desktop o corte pode ser no dia registrado, com exceção de aviso.
            # Web usa último dia inclusivo. Nunca decidir isso automaticamente.
            if chosen is None or (legacy_end-chosen) not in (timedelta(0),timedelta(1)):
                raise ValueError
        elif chosen is not None:
            raise ValueError
        name = row["nome"]
        if not isinstance(name,str) or not name.isprintable() or any(unicodedata.category(c)=="Cf" for c in name):
            raise ValueError
        valid = Employee(name=name,identifier=selection.target_afd_identifier,admitted=admitted,dismissed=chosen)
    except ValueError:
        raise MigrationError(f"Cadastro legado #{selection.source_employee_id} requer revisão de nome, vigência ou situação") from None
    return (valid.identifier,valid.name,valid.admitted.isoformat(),valid.dismissed.isoformat() if valid.dismissed else None)


def _source(path,m):
    initial, content = _source_stamp(path)
    with closing(_connect(path,"mode=ro&immutable=1")) as source:
        _schema(source,SOURCE,"da origem")
        companies = source.execute("SELECT id,nome FROM empresas WHERE id=? LIMIT 2",(m.source_company_id,)).fetchall()
        if len(companies)!=1 or not isinstance(companies[0]["nome"],str) or not companies[0]["nome"].strip():
            raise MigrationError("Empresa de origem inexistente, ambígua ou inválida")
        n = source.execute("SELECT COUNT(*) FROM funcionarios WHERE empresa_id=?",(m.source_company_id,)).fetchone()[0]
        selected = sorted(m.rows,key=lambda e:e.source_employee_id)
        values = []
        for entry in selected:
            rows = source.execute("""SELECT id,nome,ativo,data_admissao,data_demissao FROM funcionarios
                WHERE empresa_id=? AND id=? LIMIT 2""",(m.source_company_id,entry.source_employee_id)).fetchall()
            if len(rows)!=1:
                raise MigrationError(f"Cadastro legado #{entry.source_employee_id} ausente ou ambíguo na empresa de origem")
            values.append((entry.source_employee_id,*_record(rows[0],entry)))
    if _source_stamp(path) != (initial,content):
        raise MigrationError("A cópia do backup mudou durante a leitura")
    return initial,content,n,values


def run(backup:Path, destination:Path, mapping:Path, expected:str|None=None):
    """Prévia por padrão; apply só com checksum de prévia, local e transacional."""
    if expected is not None and not RECEIPT.fullmatch(expected):
        raise MigrationError("Recibo de prévia inválido")
    backup, destination, mapping = (p.resolve(strict=True) for p in (backup,destination,mapping))
    ids = [_file_id(p)[:2] for p in (backup,destination,mapping)]
    if len(set(ids))!=3:
        raise MigrationError("Backup, mapa e destino devem ser arquivos distintos")
    m = _manifest(mapping)
    source_stamp, content, available, records = _source(backup,m)
    with closing(_connect(destination,"mode=ro" if expected is None else "mode=rw")) as db:
        with db:
            db.execute("BEGIN" if expected is None else "BEGIN IMMEDIATE")
            _schema(db,TARGET,"do destino")
            company = db.execute("SELECT id,name FROM company WHERE id=?",(m.target_company_id,)).fetchone()
            if company is None:
                raise MigrationError("Cadastre e confira a empresa de destino primeiro")
            if _file_id(destination)[:2] != ids[1]:
                raise MigrationError("Arquivo de destino substituído durante a leitura")
            plan = _digest(["cadastro-local-v1",content,m.source_company_id,m.target_company_id,dict(company),
                            str(destination),list(ids[1]),records])
            seen = []
            result = {"mode":"preflight" if expected is None else "apply","source_company_id":m.source_company_id,
                      "target_company_id":m.target_company_id,"total_source_company":available,
                      "selected":len(records),"inserted":0,"unchanged":0,"rows":[]}
            for source_id,identifier,name,admitted,dismissed in records:
                matches = db.execute("""SELECT id,name,admitted,dismissed FROM employee
                    WHERE company_id=? AND identifier=? LIMIT 2""",(m.target_company_id,identifier)).fetchall()
                existing = matches[0] if len(matches)==1 else None
                if len(matches)>1 or (existing and (existing["name"],existing["admitted"],existing["dismissed"])!=(name,admitted,dismissed)):
                    raise MigrationError(f"Conflito no destino para cadastro legado #{source_id}; nada foi aplicado")
                seen.append(existing["id"] if existing else None)
            state = _digest(seen)
            result["receipt"] = plan+":"+state
            result["would_insert"] = sum(i is None for i in seen)
            if expected is not None:
                plan_before,state_before=expected.split(":")
                # Divergência do estado só permite retorno idempotente se absolutamente
                # todos os itens já forem idênticos. Nunca escreve com recibo vencido.
                if plan_before!=plan or (state_before!=state and any(i is None for i in seen)):
                    raise MigrationError("Prévia vencida; confira a empresa, a cópia e o destino e gere outra")
            for (row_source_id,*record),existing_id in zip(records,seen):
                target_id = existing_id
                if target_id is not None:
                    result["unchanged"] += 1
                elif expected is not None:
                    target_id=db.execute("INSERT INTO employee(company_id,identifier,name,admitted,dismissed) VALUES (?,?,?,?,?)",
                                         (m.target_company_id,*record)).lastrowid
                    result["inserted"] += 1
                result["rows"].append({"source_employee_id":row_source_id,"target_employee_id":target_id})
            _require_offline(backup)
            if _file_id(backup)!=source_stamp or _file_id(destination)[:2]!=ids[1]:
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
    except MigrationError as error:
        cli.exit(2, f"Importação interrompida: {error}\n")
    except (OSError,sqlite3.Error,ValueError):
        cli.exit(2, "Importação interrompida: erro de arquivo ou SQLite; nenhum lote incompleto foi aplicado.\n")


if __name__=="__main__":
    main()
