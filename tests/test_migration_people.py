from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from app.db import connect, initialize
from app.migration_people import MigrationError, run

A="00000000001"
B="000000000002"


@pytest.fixture
def files(tmp_path):
    backup=tmp_path/"origem # offline.sqlite"
    with sqlite3.connect(backup) as db:
        db.executescript("""CREATE TABLE empresas(id INTEGER PRIMARY KEY,nome TEXT);
        INSERT INTO empresas VALUES(41,'Legado sintético'),(82,'Outro');
        CREATE TABLE funcionarios(id INTEGER PRIMARY KEY,empresa_id INTEGER,nome TEXT,ativo INTEGER,
                                  data_admissao TEXT,data_demissao TEXT,documento TEXT,matricula TEXT);
        INSERT INTO funcionarios VALUES(400,41,'Pessoa Sintética A',1,'2020-01-15',NULL,'segredo A','código A'),
             (500,41,'Pessoa Sintética B',0,'2021-02-02','2023-04-06','segredo B','código B'),
             (600,82,'FORA DO ESCOPO',1,'2022-01-01',NULL,'segredo C','código C');""")
    dest=tmp_path/"instalacao.sqlite"
    initialize(dest)
    with connect(dest) as db:
        db.executemany("INSERT INTO company(id,name) VALUES(?,?)",[(2,"Web sintético"),(3,"Web isolado")])
        db.execute("INSERT INTO employee(company_id,name,identifier,admitted) VALUES(3,'Não transportar',?,'2021-02-01')",(A,))
    map_file=tmp_path/"mapa.json"
    manifest={"version":1,"source_company_id":41,"target_company_id":2,
              "rows":[{"source_employee_id":400,"target_afd_identifier":A},
                      {"source_employee_id":500,"target_afd_identifier":B,"dismissed_inclusive":"2023-04-05"}]}
    map_file.write_text(json.dumps(manifest))
    return backup,dest,map_file


def read_company(dest,company=2):
    with connect(dest) as db:
        return [tuple(r) for r in db.execute("SELECT id,identifier,name,admitted,dismissed FROM employee WHERE company_id=? ORDER BY id",(company,))]


def edit_map(map_file, edit):
    data=json.loads(map_file.read_text()); edit(data); map_file.write_text(json.dumps(data))


def test_two_phase_and_exact_replay_no_source_mutation(files):
    backup,dest,_=files
    source_hash=sha256(backup.read_bytes()).hexdigest()
    before=backup.stat()
    isolated=read_company(dest,3)
    preview=run(*files)
    assert preview["mode"]=="preflight" and preview["selected"]==preview["total_source_company"]==2
    assert preview["would_insert"]==2 and preview["rows"][0]["target_employee_id"] is None
    assert read_company(dest)==[]
    applied=run(*files,preview["receipt"])
    got=read_company(dest)
    assert applied["inserted"]==2 and [r[1:] for r in got]==[
        (A,"Pessoa Sintética A","2020-01-15",None),(B,"Pessoa Sintética B","2021-02-02","2023-04-05")]
    assert got[0][0]!=400
    assert read_company(dest,3)==isolated
    replay=run(*files,preview["receipt"])
    assert replay["inserted"]==0 and replay["unchanged"]==2 and got==read_company(dest)
    assert replay["rows"]==applied["rows"]
    assert all(phrase not in str(replay) for phrase in ("Pessoa Sintética",A,B,"segredo","FORA DO ESCOPO"))
    assert sha256(backup.read_bytes()).hexdigest()==source_hash and backup.stat().st_mtime_ns==before.st_mtime_ns
    assert not list(backup.parent.glob(backup.name+"-*"))


@pytest.mark.parametrize("change",["other-source-data","company","partial-target","mapping"])
def test_approval_is_scoped_to_the_selected_company_backup_and_state(files,change):
    backup,dest,map_file=files
    preview=run(*files)
    if change=="other-source-data":
        with sqlite3.connect(backup) as db:db.execute("UPDATE funcionarios SET nome='changed' WHERE id=600")
    elif change=="company": edit_map(map_file,lambda d:d.update(target_company_id=3))
    elif change=="partial-target":
        with connect(dest) as db:
            db.execute("INSERT INTO employee(company_id,identifier,name,admitted) VALUES(2,?,'Pessoa Sintética A','2020-01-15')",(A,))
    else: edit_map(map_file,lambda d:d["rows"][0].update(target_afd_identifier="00000000003"))
    before=read_company(dest)
    with pytest.raises(MigrationError,match="Prévia vencida|Conflito no destino"):
        run(*files,preview["receipt"])
    assert read_company(dest)==before
    if change=="partial-target":
        new=run(*files)
        assert new["would_insert"]==new["unchanged"]==1
        assert run(*files,new["receipt"])["inserted"]==1


@pytest.mark.parametrize("case",["missing-date","inactive-without-end","unconfirmed-end","impossible-date","other-company","duplicate-afd","hidden-column","wal"])
def test_reject_ambiguous_source_and_map_before_writes(files,case):
    backup,dest,map_file=files
    if case in ("unconfirmed-end","impossible-date","other-company","duplicate-afd"):
        if case=="unconfirmed-end": edit_map(map_file,lambda d:d["rows"][1].pop("dismissed_inclusive"))
        elif case=="impossible-date": edit_map(map_file,lambda d:d["rows"][1].update(dismissed_inclusive="2023-02-29"))
        elif case=="other-company": edit_map(map_file,lambda d:d["rows"][1].update(source_employee_id=600))
        else: edit_map(map_file,lambda d:d["rows"][1].update(target_afd_identifier=A))
    elif case=="wal":
        backup.with_name(backup.name+"-wal").write_bytes(b"fixture")
    else:
        with sqlite3.connect(backup) as db:
            if case=="missing-date": db.execute("UPDATE funcionarios SET data_admissao=NULL WHERE id=400")
            elif case=="inactive-without-end":db.execute("UPDATE funcionarios SET ativo=0 WHERE id=400")
            else:
                db.executescript("""ALTER TABLE funcionarios RENAME COLUMN data_admissao TO admission;
                           ALTER TABLE funcionarios ADD COLUMN data_admissao TEXT GENERATED ALWAYS AS (admission) VIRTUAL;""")
    with pytest.raises(MigrationError):
        run(*files)
    assert read_company(dest)==[]


def test_any_write_failure_rolls_back_entire_batch(files):
    _,dest,_=files
    preview=run(*files)
    with connect(dest) as db:
        db.executescript("""CREATE TRIGGER refuse_fixture BEFORE INSERT ON employee WHEN NEW.name='Pessoa Sintética B'
          BEGIN SELECT RAISE(ABORT,'simulated failure'); END;""")
    with pytest.raises(sqlite3.IntegrityError):
        run(*files,preview["receipt"])
    assert read_company(dest)==[]


def test_cli_never_uses_implicit_live_db_or_prints_record_data(files,tmp_path):
    backup,dest,map_file=files
    repo=Path(__file__).resolve().parents[1]
    cmd=[sys.executable,"-m","app.migration_people"]
    args=["--backup",str(backup),"--destination",str(dest),"--map",str(map_file)]
    e={**os.environ,"PONTO_WEB_DATABASE":str(tmp_path/"must-not-be-created.sqlite")}
    preview=subprocess.run([*cmd,"preview",*args],cwd=repo,env=e,capture_output=True,text=True,check=True)
    assert "segredo" not in preview.stdout and A not in preview.stdout
    for extras in ([],["--receipt","unapproved"]):
        r=subprocess.run([*cmd,"apply",*args,*extras],cwd=repo,env=e,capture_output=True,text=True)
        assert r.returncode==2 and r.stdout=="" and read_company(dest)==[]
    assert not Path(e["PONTO_WEB_DATABASE"]).exists()
    z=subprocess.run([*cmd,"apply",*args,"--receipt",json.loads(preview.stdout)["receipt"]],cwd=repo,env=e,
                     capture_output=True,text=True,check=True)
    assert json.loads(z.stdout)["inserted"]==2
