"""Synthetic SQLite copies only. Source structure follows desktop SELECTs and writes."""
from datetime import date
from hashlib import sha256
import json
import sqlite3

import pytest

from app import migration_schedule as mig
from app.db import connect,initialize
from app.timecard import card
from app.migration_people import MigrationError


@pytest.fixture
def lab(tmp_path,monkeypatch):
    monkeypatch.setattr(mig,"_today",lambda:date(2026,11,30))
    source,destination,mapping=[tmp_path/p for p in ("sample-old.sqlite","sample-web.sqlite","map.json")]
    with sqlite3.connect(source) as db:
        db.executescript("""
          CREATE TABLE empresas(id INTEGER,nome TEXT);
          CREATE TABLE funcionarios(id INTEGER,empresa_id INTEGER,nome TEXT,ativo INTEGER,data_admissao TEXT,
            data_demissao TEXT,jornada_id INTEGER);
          CREATE TABLE jornadas_trabalho(id INTEGER,empresa_id INTEGER,descricao TEXT,tipo_jornada TEXT,perfil_flexivel TEXT,
            ativo INTEGER,tolerancia_entrada_minutos INTEGER,tolerancia_saida_minutos INTEGER,tolerancia_intervalo_minutos INTEGER,
            exige_marcacao_intervalo INTEGER,modo_tratamento_afd TEXT,dia_folga_base INTEGER,dia_folga_mensal_base INTEGER,
            periodo_meia_folga TEXT,permite_folga_movel INTEGER,permite_meia_folga INTEGER,folgas_mensais INTEGER,
            suporta_diarista_generico INTEGER,limite_dias_diarista INTEGER,semana_alternada_folga INTEGER);
          CREATE TABLE jornada_dias(jornada_id INTEGER,dia_semana INTEGER,entrada_1 TEXT,saida_1 TEXT,entrada_2 TEXT,
            saida_2 TEXT,carga_prevista_minutos INTEGER,intervalo_minutos INTEGER,folga INTEGER);
          INSERT INTO empresas VALUES(7,'Origem sintética'),(9,'Outra empresa sem acesso');
          INSERT INTO funcionarios VALUES(13,7,'Pessoa sintética',1,'2026-10-01',NULL,5);
          INSERT INTO jornadas_trabalho VALUES(5,7,'Grade confirmada','fixa',NULL,1,5,6,5,1,'auto',
             NULL,NULL,NULL,0,0,0,0,0,0);
          INSERT INTO jornada_dias VALUES(5,1,'08:00','12:00','13:00','17:00',420,60,0);
          INSERT INTO jornada_dias VALUES(5,2,'10:00','14:00','',NULL,0,0,0);
          INSERT INTO jornada_dias VALUES(5,3,'','',NULL,NULL,0,0,1);
        """)
    initialize(destination)
    with connect(destination) as db:
        db.execute("INSERT INTO company VALUES (2,'Destino Web sintético')")
        db.execute("INSERT INTO company VALUES (3,'Outro destino')")
        db.execute("INSERT INTO account VALUES ('auditor','unused-by-offline-test',1)")
        db.execute("INSERT INTO employee(id,company_id,name,identifier,admitted) VALUES (8,2,'Pessoa sintética','012345678901','2026-10-01')")
    payload={
        "version":1,"source_company_id":7,"source_employee_id":13,"source_schedule_id":5,
        "target_company_id":2,"target_employee_id":8,"target_afd_identifier":"012345678901","actor":"auditor",
        "effective":"2026-12-01","confirm_snapshot_not_history":True,
    }
    mapping.write_text(json.dumps(payload))
    return source,destination,mapping


def test_preview_apply_schedule_and_historical_hash_unchanged(lab):
    src,dest,mapping=lab
    source_hash=sha256(src.read_bytes()).digest()
    def result(month):
        with connect(dest) as db:
            return card(db,db.execute("SELECT * FROM company WHERE id=2").fetchone(),
                        db.execute("SELECT * FROM employee WHERE id=8").fetchone(),month)
    historic=result("2026-11")[2]
    preview=mig.run(*lab)
    assert preview["historical"] is False and preview["inserted_schedule_id"] is None
    assert preview["schedule"]["days"]==[
        {"weekday":1,"times":["08:00","12:00","13:00","17:00"],"nominal_minutes":420},
        {"weekday":2,"times":["10:00","14:00"]},
    ]
    with connect(dest) as db:
        assert not db.execute("SELECT 1 FROM fixed_schedule").fetchone()
        assert not db.execute("SELECT 1 FROM configuration_audit").fetchone()
    applied=mig.run(*lab,expected=preview["receipt"])
    assert applied["inserted_schedule_id"]==1
    rows=result("2026-12")[0]["days"]
    assert result("2026-11")[2]==historic
    assert rows[0]["expected"]==240 and rows[1]["expected"]==0 and rows[6]["expected"]==420
    with connect(dest) as db:
        trace=db.execute("SELECT * FROM configuration_audit").fetchone()
        assert trace["actor"]=="auditor" and trace["action"]==mig.ACTION
        assert json.loads(trace["details"])["source_schedule_id"]==5
    with pytest.raises(MigrationError,match="agenda existente"):
        mig.run(*lab,expected=preview["receipt"])
    assert sha256(src.read_bytes()).digest()==source_hash


@pytest.mark.parametrize("update,msg",[
    ("UPDATE funcionarios SET jornada_id=6","Vínculo ativo"),
    ("UPDATE funcionarios SET data_demissao='2026-11-25'","Vínculo ativo"),
    ("UPDATE jornadas_trabalho SET empresa_id=9","vínculo explícito"),
    ("INSERT INTO jornadas_trabalho SELECT id,9,descricao,tipo_jornada,perfil_flexivel,ativo,tolerancia_entrada_minutos,"
     "tolerancia_saida_minutos,tolerancia_intervalo_minutos,exige_marcacao_intervalo,modo_tratamento_afd,dia_folga_base,"
     "dia_folga_mensal_base,periodo_meia_folga,permite_folga_movel,permite_meia_folga,folgas_mensais,"
     "suporta_diarista_generico,limite_dias_diarista,semana_alternada_folga FROM jornadas_trabalho","ambígua"),
    ("UPDATE jornadas_trabalho SET permite_meia_folga=1","não equivalentes"),
    ("UPDATE jornadas_trabalho SET modo_tratamento_afd='manual'","não equivalentes"),
    ("UPDATE jornada_dias SET saida_2='06:00' WHERE dia_semana=1","virada de dia"),
    ("UPDATE jornada_dias SET intervalo_minutos=90 WHERE dia_semana=1","Intervalo informado"),
    ("INSERT INTO jornada_dias SELECT * FROM jornada_dias WHERE dia_semana=1","dias duplicados"),
])
def test_reject_unknown_or_cross_scope_source(lab,update,msg):
    with sqlite3.connect(lab[0]) as db:
        db.execute(update)
    with pytest.raises(MigrationError,match=msg):
        mig.run(*lab)


@pytest.mark.parametrize("fields,msg",[
    ({"effective":"2026-11-01"},"competência futura"),
    ({"effective":"2026-12-02"},"competência futura"),
    ({"confirm_snapshot_not_history":1},"confirme"),
    ({"target_company_id":3},"identidade"),
    ({"target_afd_identifier":"099988877000"},"identidade"),
])
def test_explicit_future_recorte_and_target_identity(lab,fields,msg):
    mapping=lab[2]
    data=json.loads(mapping.read_text())|fields
    mapping.write_text(json.dumps(data))
    with pytest.raises(MigrationError,match=msg):
        mig.run(*lab)


def test_destination_mutation_and_backup_receipt_checks(lab):
    preview=mig.run(*lab)
    with connect(lab[1]) as db:
        db.execute("UPDATE company SET name='Renomeada' WHERE id=2")
    with pytest.raises(MigrationError,match="Prévia vencida"):
        mig.run(*lab,expected=preview["receipt"])
    preview=mig.run(*lab)
    with sqlite3.connect(lab[0]) as db:
        db.execute("UPDATE jornada_dias SET carga_prevista_minutos=450 WHERE dia_semana=1")
    with pytest.raises(MigrationError,match="Prévia vencida"):
        mig.run(*lab,expected=preview["receipt"])
    with connect(lab[1]) as db:
        db.execute("INSERT INTO fixed_schedule(employee_id,effective,name,days,tolerance_in,tolerance_out,actor) "
                   "VALUES (8,'2026-10-01','Agenda existente','[]',5,5,'auditor')")
    with pytest.raises(MigrationError,match="agenda existente"):
        mig.run(*lab)
    with connect(lab[1]) as db:
        assert db.execute("SELECT name FROM fixed_schedule").fetchone()[0]=="Agenda existente"
        assert not db.execute("SELECT 1 FROM configuration_audit").fetchone()


def test_apply_rolls_back_if_audit_fails(lab):
    with connect(lab[1]) as db:
        db.execute("CREATE TRIGGER refuse_audit BEFORE INSERT ON configuration_audit "
                   "BEGIN SELECT RAISE(ABORT,'fixture'); END")
    preview=mig.run(*lab)
    with pytest.raises(sqlite3.IntegrityError):
        mig.run(*lab,expected=preview["receipt"])
    with connect(lab[1]) as db:
        for table in ("fixed_schedule","schedule_extension","configuration_audit"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()


def test_cli_with_disposable_files(lab):
    import subprocess
    import sys

    source,dest,mapping=lab
    selection=json.loads(mapping.read_text())|{"effective":"9998-12-01"}
    mapping.write_text(json.dumps(selection))
    cmd=[sys.executable,"-m","app.migration_schedule"]
    args=["--backup",str(source),"--destination",str(dest),"--map",str(mapping)]
    preview=subprocess.run(cmd+["preview",*args],capture_output=True,text=True,timeout=5,check=True)
    receipt=json.loads(preview.stdout)["receipt"]
    applied=subprocess.run(cmd+["apply",*args,"--receipt",receipt],capture_output=True,text=True,timeout=5,check=True)
    assert json.loads(applied.stdout)["inserted_schedule_id"]==1
