import hashlib
import json
import sqlite3
import subprocess
import sys

import pytest

from app.db import connect, initialize
from app.migration_calendar import ACT, MigrationError, run
from app.timecard import card


def _source(p):
    with sqlite3.connect(p) as db:
        db.executescript("""
        CREATE TABLE empresas(id INTEGER PRIMARY KEY);
        INSERT INTO empresas VALUES(1),(2);
        CREATE TABLE funcionarios(id INTEGER PRIMARY KEY,empresa_id INTEGER,nome TEXT,data_admissao TEXT,data_demissao TEXT);
        INSERT INTO funcionarios VALUES(11,1,'Pessoa de teste','2025-01-01',NULL),
            (21,2,'Pessoa de outra empresa','2025-01-01',NULL);
        CREATE TABLE feriados(id INTEGER PRIMARY KEY,data TEXT,descricao TEXT,contexto_tipo TEXT,empresa_id INTEGER,
            departamento_id INTEGER,regra_jornada TEXT,regra_compensacao TEXT,observacoes TEXT,ativo INTEGER);
        CREATE TABLE feriados_empresas(feriado_id INTEGER,empresa_id INTEGER);
        CREATE TABLE feriados_departamentos(feriado_id INTEGER, departamento_id INTEGER);
        CREATE TABLE ferias_colaboradores(id INTEGER PRIMARY KEY,funcionario_id INTEGER,data_inicial TEXT,data_final TEXT,
            ativo INTEGER,status TEXT,cancelado_em TEXT,cancelado_por INTEGER,motivo_cancelamento TEXT);
        CREATE TABLE batidas(id INTEGER PRIMARY KEY,funcionario_id INTEGER,data_referencia TEXT,ativo INTEGER);
        CREATE TABLE ocorrencias_ponto(id INTEGER PRIMARY KEY,funcionario_id INTEGER,data_referencia TEXT);
        CREATE TABLE avisos_previos(id INTEGER PRIMARY KEY,funcionario_id INTEGER,data_inicio TEXT,data_fim TEXT,
            data_fim_projetado TEXT,ativo INTEGER,status TEXT);
        INSERT INTO feriados VALUES(50,'2025-09-15','Feriado sintético','empresa',1,NULL,NULL,NULL,NULL,1),
            (51,'2025-09-03','Feriado global','global',NULL,NULL,NULL,NULL,NULL,1),
            (52,'2025-09-04','Feriado com outra regra','empresa',1,NULL,'especial',NULL,NULL,1),
            (53,'2025-09-05','Feriado de múltiplas empresas','empresa',1,NULL,NULL,NULL,NULL,1),
            (54,'2025-09-15','Feriado de outra empresa','empresa',2,NULL,NULL,NULL,NULL,1);
        INSERT INTO feriados_empresas VALUES(50,1),(53,1),(53,2),(54,2);
        INSERT INTO ferias_colaboradores VALUES(70,11,'2025-09-22','2025-09-24',1,'concluido',NULL,NULL,NULL),
            (71,11,'2025-09-26','2025-09-27',1,'programado',NULL,NULL,NULL),
            (72,21,'2025-09-22','2025-09-24',1,'concluido',NULL,NULL,NULL);
        """)


def _target(p):
    initialize(p)
    with connect(p) as db:
        db.executescript("""
        INSERT INTO company(id,name) VALUES(5,'Destino sintético'),(6,'Outra empresa web');
        INSERT INTO account(username,password_hash,administrator) VALUES('admin','unused in CLI fixture',1),('reader','unused',0);
        INSERT INTO employee(id,company_id,identifier,name,admitted) VALUES
            (51,5,'012345678901','Pessoa de teste','2025-01-01'),(61,6,'012345678901','Outro vínculo','2025-01-01');
        INSERT INTO holiday(company_id,day,name,actor) VALUES(6,'2025-09-15','Feriado de outra empresa','admin');
        """)


def _mapping(p,**overrides):
    vals=dict(version=1,actor="admin",start="2025-09-01",end="2025-09-30",scope="simple_only",
              source_company_id=1,target_company_id=5,holiday_ids=[50],
              vacations=[dict(source_vacation_id=70,source_employee_id=11,target_employee_id=51)])
    vals.update(overrides)
    p.write_text(json.dumps(vals))


@pytest.fixture
def paths(tmp_path):
    src,dest,mapping=(tmp_path/x for x in ("backup.sqlite","web.sqlite","plan.json"))
    _source(src);_target(dest);_mapping(mapping)
    return src,dest,mapping


def test_preview_transfer_replay_and_card(paths):
    src,dest,mp=paths
    original=hashlib.sha256(src.read_bytes()).hexdigest()
    first=run(*paths);assert first==run(*paths)
    assert first["summary"]=={"ready":2}
    assert all(v not in json.dumps(first) for v in ("Pessoa de teste","Feriado sintético","2025-09-22","012345678901"))
    with connect(dest) as db:
        assert not db.execute("SELECT 1 FROM holiday WHERE company_id=5").fetchone()
        assert not db.execute("SELECT 1 FROM absence").fetchone()
        assert not db.execute("SELECT 1 FROM configuration_audit").fetchone()
    assert run(*paths,first["receipt"])["inserted"]==2
    again=run(*paths,first["receipt"])
    assert again["inserted"]==0 and again["summary"]=={"unchanged":2}
    with connect(dest) as db:
        assert [r[0] for r in db.execute("SELECT action FROM configuration_audit ORDER BY id")]==[ACT+"holiday",ACT+"vacation"]
        assert db.execute("SELECT COUNT(*) FROM holiday WHERE company_id=6").fetchone()[0]==1
        company=db.execute("SELECT * FROM company WHERE id=5").fetchone()
        emp=db.execute("SELECT * FROM employee WHERE id=51").fetchone()
        result=card(db,company,emp,"2025-09")[0]
        labels={x["day"]:x["label"] for x in result["days"]}
        assert labels["2025-09-15"]=="Feriado sintético"
        assert [labels[f"2025-09-{d}"] for d in range(22,26)]==["Férias","Férias","Férias","Folga"]
    assert hashlib.sha256(src.read_bytes()).hexdigest()==original
    assert len(list(src.parent.glob("backup.sqlite*")))==1


def test_compare_only_and_unsupported_policies(paths):
    _,dest,mp=paths
    _mapping(mp,scope="reconcile",holiday_ids=[51,52,53],vacations=[
        dict(source_vacation_id=71,source_employee_id=11,target_employee_id=51)])
    out=run(*paths); assert out["summary"]=={"blocked":4}
    reasons={r["source_id"]:r["reasons"] for r in out["rows"]}
    assert reasons=={51:["contexto_feriado_nao_equivalente"],52:["politica_ou_observacao_sem_equivalencia"],
                     53:["contexto_feriado_nao_equivalente"],71:["ferias_nao_concluidas_ou_ambiguas"]}
    with pytest.raises(MigrationError,match="somente para conferência"):
        run(*paths,out["receipt"])
    _mapping(mp,actor="reader")
    with pytest.raises(MigrationError,match="ator administrador"):
        run(*paths)


def test_legacy_overlap_or_company_scope(paths):
    src,_,mp=paths
    with sqlite3.connect(src) as db:
        db.execute("INSERT INTO ocorrencias_ponto VALUES (1,11,'2025-09-25')")
    out=run(*paths)
    assert out["summary"]=={"ready":1,"blocked":1}
    assert out["rows"][1]["reasons"]==["ocorrencia_legada_sobreposta"]
    with pytest.raises(MigrationError,match="lote inteiro"):
        run(*paths,out["receipt"])
    _mapping(mp,holiday_ids=[54],vacations=[dict(source_vacation_id=72,source_employee_id=21,target_employee_id=61)])
    assert run(*paths)["summary"]=={"blocked":2}


def test_destination_scope_and_stale_closing_bank_overlap(paths):
    _,dest,mp=paths
    original=run(*paths)
    with connect(dest) as db:
        db.execute("INSERT INTO closing(employee_id,month,snapshot,sha256,actor) VALUES(51,'2025-09','{}','demo','admin')")
    now=run(*paths); assert now["summary"]=={"blocked":2}
    assert all("competencia_fechada_ou_adjacente" in r["reasons"] for r in now["rows"])
    with pytest.raises(MigrationError,match="lote inteiro"):
        run(*paths,now["receipt"])
    with connect(dest) as db:
        db.execute("DELETE FROM closing")
        db.execute("""INSERT INTO timebank_entry(company_id,employee_id,day,kind,minutes,source_hash,reason,actor)
                      VALUES(5,51,'2025-09-30','automatic',30,'fake','seed','admin')""")
    with pytest.raises(MigrationError,match="vencida"):
        run(*paths,original["receipt"])
    now=run(*paths)
    assert now["rows"][1]["reasons"]==["consolidacao_timebank_entry"]
    with pytest.raises(MigrationError,match="lote inteiro"):
        run(*paths,now["receipt"])
    _mapping(mp,vacations=[dict(source_vacation_id=70,source_employee_id=11,target_employee_id=61)])
    assert run(*paths)["rows"][1]["reasons"]==["destino_vinculo_ou_vigencia_divergente"]


def test_adjacent_month_closed_malformed_and_partial_period(paths):
    src,dest,mp=paths
    _mapping(mp,holiday_ids=[],end="2025-09-23")
    assert run(*paths)["rows"][0]["reasons"]==["fora_do_recorte_integral"]
    _mapping(mp,holiday_ids=[])
    with sqlite3.connect(src) as db:
        db.execute("UPDATE ferias_colaboradores SET data_inicial='2025-09-01',data_final='2025-09-03' WHERE id=70")
        db.execute("DELETE FROM feriados WHERE id IN (51,52)")
    with connect(dest) as db:
        db.execute("INSERT INTO closing(employee_id,month,snapshot,sha256,actor) VALUES(51,'2025-08','{}','demo','admin')")
    assert "competencia_fechada_ou_adjacente" in run(*paths)["rows"][0]["reasons"]
    _mapping(mp,start=1735689600)
    with pytest.raises(MigrationError,match="Mapa de calendário inválido"):
        run(*paths)


def test_atomic_rollback_wal_source_changed_and_cli(paths):
    src,dest,mp=paths;before=run(*paths)
    with sqlite3.connect(src) as db:
        db.execute("UPDATE feriados SET descricao='Editado depois da prévia' WHERE id=50")
    with pytest.raises(MigrationError,match="vencida"):
        run(*paths,before["receipt"])
    with connect(dest) as db:
        db.executescript("CREATE TRIGGER simulation BEFORE INSERT ON absence BEGIN SELECT RAISE(ABORT,'simulação'); END")
    with pytest.raises(sqlite3.IntegrityError):
        run(*paths,run(*paths)["receipt"])
    with connect(dest) as db:
        assert db.execute("SELECT COUNT(*) FROM configuration_audit").fetchone()[0]==0
        assert db.execute("SELECT COUNT(*) FROM holiday WHERE company_id=5").fetchone()[0]==0
        db.execute("DROP TRIGGER simulation")
    wal=src.with_name(src.name+"-wal");wal.write_bytes(b"simulado")
    with pytest.raises(MigrationError,match="WAL/journal"):
        run(*paths)
    wal.unlink()
    cli=[sys.executable,"-m","app.migration_calendar","preview","--backup",str(src),"--destination",str(dest),"--map",str(mp)]
    assert json.loads(subprocess.run(cli,capture_output=True,text=True,check=True).stdout)["summary"]=={"ready":2}


def test_overlapping_application_inputs_archive_unqualified_and_changed_identity(paths):
    src,dest,mp=paths
    with sqlite3.connect(src) as db:
        db.execute("INSERT INTO ferias_colaboradores VALUES(73,11,'2025-09-18','2025-09-22',1,'concluido',NULL,NULL,NULL)")
    result=run(*paths);assert result["rows"][1]["reasons"]==["ferias_legadas_sobrepostas"]
    with connect(dest) as db:
        db.execute("UPDATE employee SET name='Alterado' WHERE id=51")
    with sqlite3.connect(src) as db:
        db.execute("DELETE FROM ferias_colaboradores WHERE id=73")
        db.execute("UPDATE ferias_colaboradores SET status='ativo' WHERE id=70")
    assert run(*paths)["rows"][1]["reasons"]==["ferias_nao_concluidas_ou_ambiguas"]
    with sqlite3.connect(src) as db:
        db.execute("UPDATE ferias_colaboradores SET status='concluido' WHERE id=70")
    assert run(*paths)["rows"][1]["reasons"]==["destino_vinculo_ou_vigencia_divergente"]
