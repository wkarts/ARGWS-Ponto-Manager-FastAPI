from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from app.afd import persist
from app.db import connect, initialize
from app.migration_history import ACTOR, MigrationError, run
from app.timecard import card


def source(path):
    with sqlite3.connect(path) as db:
        db.executescript("""
        CREATE TABLE empresas(id INTEGER PRIMARY KEY);
        INSERT INTO empresas VALUES (1),(2);
        CREATE TABLE funcionarios(id INTEGER PRIMARY KEY,empresa_id INTEGER,nome TEXT,data_admissao TEXT,data_demissao TEXT);
        INSERT INTO funcionarios VALUES (11,1,'Pessoa sintética A','2026-01-01',NULL),
            (12,1,'Pessoa sintética B','2026-01-01','2026-11-25'),(21,2,'Outra empresa','2026-01-01',NULL);
        CREATE TABLE batidas(id INTEGER PRIMARY KEY,funcionario_id INTEGER,data_referencia TEXT,hora TEXT,
            origem TEXT DEFAULT 'manual',nsr TEXT,ativo INTEGER DEFAULT 1,validado INTEGER DEFAULT 1,status TEXT DEFAULT 'ativa',
            manual_ajuste INTEGER DEFAULT 0,equipamento_id INTEGER,afd_importacao_id INTEGER,afd_layout_portaria TEXT,
            justificativa_id INTEGER,duplicada_de_id INTEGER,inativada_em TEXT,inativada_motivo TEXT,reativada_em TEXT);
        CREATE TABLE batidas_ignoradas_afd(batida_id_origem INTEGER,funcionario_id INTEGER,data_referencia TEXT);
        CREATE TABLE afd_importacoes(id INTEGER PRIMARY KEY,empresa_id INTEGER,conteudo_bruto TEXT);
        CREATE TABLE afd_marcacoes(id INTEGER PRIMARY KEY,importacao_id INTEGER,nsr TEXT,funcionario_id INTEGER,data_hora_marcacao TEXT,status TEXT);
        INSERT INTO afd_importacoes VALUES (70,1,'ARQUIVO NORMALIZADO DE TESTE'),(90,2,'OUTRA EMPRESA');
        INSERT INTO afd_marcacoes VALUES(1,70,'000005001',11,'2026-11-23T17:00:00-03:00','importada'),
            (2,70,'000005002',NULL,'2026-11-23T17:30','sem_funcionario'),
            (3,70,'000005003',21,'2026-11-23T18:00','duplicada'),
            (4,90,'000005001',21,'2026-11-23T17:00','importada');
        INSERT INTO batidas(id,funcionario_id,data_referencia,hora) VALUES
            (101,11,'2026-11-23','08:00:00'),(102,11,'2026-11-23','17:00'),
            (104,12,'2026-11-23','14:00'),(105,11,'2026-11-26','08:00'),
            (106,11,'2026-11-25','08:00'),(107,11,'2026-11-27','08:00:35'),
            (109,21,'2026-11-23','13:00'),(110,11,'2026-10-29','11:00');
        INSERT INTO batidas(id,funcionario_id,data_referencia,hora,origem,nsr,afd_importacao_id) VALUES
            (103,11,'2026-11-23','17:00','afd_671','000005001',70);
        UPDATE batidas SET ativo=0,status='duplicidade',duplicada_de_id=101 WHERE id=105;
        INSERT INTO batidas_ignoradas_afd VALUES (106,11,'2026-11-25');
        """)


def target(path):
    initialize(path)
    with connect(path) as db:
        db.execute("INSERT INTO company(id,name) VALUES(5,'Destino sintético'), (6,'Outra empresa web')")
        db.execute("""INSERT INTO employee(id,company_id,name,identifier,admitted,dismissed) VALUES
            (51,5,'Pessoa sintética A','012345678901','2026-01-01',NULL),
            (52,5,'Pessoa sintética B','012345678902','2026-01-01','2026-11-24'),
            (61,6,'Outra empresa','012345678901','2026-01-01',NULL)""")
        db.execute("INSERT INTO device(id,company_id,name,timezone) VALUES(5,5,'REP de teste','America/Bahia')")
        db.execute("INSERT INTO device(id,company_id,name,timezone) VALUES(6,6,'Isolado','America/Bahia')")
        # Pre-existing real AFD (synthetic fixture), never produced by the migration.
        row=db.execute("SELECT * FROM device WHERE id=5").fetchone()
        persist(db,row,"afd-sintetico.txt",b"0000001113231120261700012345678901\r\n","seed")
        row=db.execute("SELECT * FROM device WHERE id=6").fetchone()
        persist(db,row,"afd-isolado.txt",b"0000001113231120260800012345678901\r\n","seed")


def manifest(path,scope="manual_only",rows=None):
    path.write_text(json.dumps(dict(version=1,scope=scope,month="2026-11",source_company_id=1,target_company_id=5,
        rows=rows if rows is not None else [dict(source_employee_id=11,target_employee_id=51,timezone="America/Bahia")])))
    return path


@pytest.fixture
def paths(tmp_path):
    src,dst,mp=(tmp_path/a for a in ("backup.sqlite","destination.sqlite","map.json"))
    source(src)
    target(dst)
    manifest(mp)
    return src,dst,mp


def snapshot(db):
    keys=("manual_punch","afd","mark","register_record","review","closing","job","device")
    return {k:[tuple(r) for r in db.execute("SELECT * FROM "+k+" ORDER BY 1")] for k in keys}


def test_preview_reconcile_and_apply_manual_only(paths):
    src,dst,mp=paths
    orig=sha256(src.read_bytes()).hexdigest()
    with connect(dst) as db:
        initial=snapshot(db)
    view=run(src,dst,mp); assert run(src,dst,mp)==view
    assert view["target_reconciliation"]=={"prontas":1}
    assert view["legacy_punches"]=={"manuais_candidatas":1,"coincidencia_no_legado_rever":1,
        "linhas_com_nsr_nao_transferidas":1,"nsr_ou_origem_equipamento":1,"nao_mapeada":1,
        "inativa_ou_estado_inseguro":1,"tratamento_ou_supressao":1,"data_hora_fuso_ou_vigencia_ambigua":1}
    assert view["legacy_afd"]["linhas_no_mes"]==3
    assert view["legacy_afd"]["importacoes_com_texto_nas_linhas"]==1
    assert view["legacy_afd"]["sem_colaborador_resolvido"]==1
    assert view["legacy_afd"]["vinculo_outra_empresa"]==1
    assert view["legacy_suppression_rows"]==1
    assert view["normalized_afd_read_only"]=={"minutos_distintos_normalizados":1,
        "coincidem_com_afd_destino_por_minuto":1,"sem_afd_destino_no_mesmo_minuto":0}
    assert all(s not in json.dumps(view) for s in ("Pessoa","0123456","0000050","ARQUIVO NORMALIZADO","17:00"))
    with connect(dst) as db:
        assert snapshot(db)==initial
    result=run(src,dst,mp,view["receipt"]); assert result["inserted"]==1
    repeated=run(src,dst,mp,view["receipt"])
    assert repeated["inserted"]==0 and repeated["target_reconciliation"]=={"ja_conciliadas":1}
    with connect(dst) as db:
        after=snapshot(db)
        assert initial==dict(after,manual_punch=[])
        assert len(after["manual_punch"])==1
        assert db.execute("SELECT actor FROM punch_batch").fetchone()[0]==ACTOR
        company=db.execute("SELECT * FROM company WHERE id=5").fetchone()
        employee=db.execute("SELECT * FROM employee WHERE id=51").fetchone()
        day=next(d for d in card(db,company,employee,"2026-11")[0]["days"] if d["day"]=="2026-11-23")
        assert day["punches"]==[{"time":"08:00","source":"manual","manual_id":1},{"time":"17:00","device":5,"nsr":111}]
    assert sha256(src.read_bytes()).hexdigest()==orig
    assert len(list(src.parent.glob("backup.sqlite*")))==1


def test_reconcile_mode_never_applies(paths):
    src,dst,mp=paths; manifest(mp,scope="reconcile")
    report=run(*paths)
    with pytest.raises(MigrationError,match="somente para conciliação"):
        run(*paths,report["receipt"])
    with connect(dst) as db:
        assert db.execute("SELECT COUNT(*) FROM punch_batch").fetchone()[0]==0


def test_stale_receipt_changed_target_and_collision_even_if_afd_ignored(paths):
    src,dst,mp=paths; original=run(*paths)
    with connect(dst) as db:
        dev=db.execute("SELECT * FROM device WHERE id=5").fetchone()
        persist(db,dev,"colisao-afd.txt",b"0000001123231120260800012345678901\r\n","seed")
        db.execute("INSERT INTO review(device_id,nsr,decision,reason,actor) VALUES(5,112,'ignore','Teste','teste')")
    with pytest.raises(MigrationError,match="vencida"):
        run(*paths,original["receipt"])
    new=run(*paths)
    assert new["target_reconciliation"]=={"conflito_afd_no_mesmo_minuto":1}
    with pytest.raises(MigrationError,match="lote inteiro"):
        run(*paths,new["receipt"])


def test_close_gate_is_atomic_across_collaborators(paths):
    src,dst,mp=paths
    manifest(mp,rows=[dict(source_employee_id=i,target_employee_id=j,timezone="America/Bahia") for i,j in ((11,51),(12,52))])
    with connect(dst) as db:
        db.execute("INSERT INTO closing(employee_id,month,snapshot,sha256,actor) VALUES(52,'2026-11','{}',?,'seed')",("a"*64,))
    report=run(*paths)
    assert report["target_reconciliation"]=={"prontas":1,"competencia_fechada":1}
    with pytest.raises(MigrationError,match="lote inteiro"):
        run(*paths,report["receipt"])
    with connect(dst) as db:
        assert not db.execute("SELECT 1 FROM manual_punch").fetchone()
        assert db.execute("SELECT sha256 FROM closing").fetchone()[0]=="a"*64


def test_scope_unsafe_source_and_identity_fail_closed(paths):
    src,dst,mp=paths
    manifest(mp,rows=[dict(source_employee_id=21,target_employee_id=51,timezone="America/Bahia")])
    with pytest.raises(MigrationError,match="Colaborador legado"):
        run(*paths)
    manifest(mp,rows=[dict(source_employee_id=11,target_employee_id=61,timezone="America/Bahia")])
    with pytest.raises(MigrationError,match="Colaborador de destino"):
        run(*paths)
    manifest(mp,rows=[dict(source_employee_id=11,target_employee_id=52,timezone="America/Bahia")])
    with pytest.raises(MigrationError,match="identidade e vigência"):
        run(*paths)
    manifest(mp)
    wal=src.with_name(src.name+"-wal");wal.write_bytes(b"simulado")
    with pytest.raises(MigrationError,match="WAL/journal"):
        run(*paths)
    wal.unlink()
    with sqlite3.connect(src) as db:
        db.executescript("ALTER TABLE afd_marcacoes RENAME TO replacement;CREATE VIEW afd_marcacoes AS SELECT * FROM replacement;")
    with pytest.raises(MigrationError,match="tabela comum"):
        run(*paths)


def test_source_changed_after_preview_and_unexpected_sqlite_failure_rolls_back(paths):
    src,dst,mp=paths
    manifest(mp,rows=[dict(source_employee_id=i,target_employee_id=j,timezone="America/Bahia") for i,j in ((11,51),(12,52))])
    old=run(*paths)
    with sqlite3.connect(src) as db:
        db.execute("UPDATE batidas SET hora='08:30' WHERE id=101")
    with pytest.raises(MigrationError,match="vencida"):
        run(*paths,old["receipt"])
    with connect(dst) as db:
        db.executescript("""CREATE TRIGGER simulation before INSERT ON manual_punch
            WHEN NEW.employee_id=52 BEGIN SELECT RAISE(ABORT,'bancada'); END""")
    with pytest.raises(sqlite3.IntegrityError,match="bancada"):
        run(*paths,run(*paths)["receipt"])
    with connect(dst) as db:
        assert not db.execute("SELECT 1 FROM manual_punch").fetchone()
        assert not db.execute("SELECT 1 FROM punch_batch").fetchone()


def test_cli_json_receipt_paths(paths):
    src,dst,mp=paths
    cli=[sys.executable,"-m","app.migration_history"]
    args=["--backup",str(src),"--destination",str(dst),"--map",str(mp)]
    base=Path(__file__).resolve().parents[1]
    res=subprocess.run([*cli,"preview",*args],cwd=base,capture_output=True,text=True,check=True)
    r=json.loads(res.stdout)
    result=subprocess.run([*cli,"apply",*args,"--receipt",r["receipt"]],cwd=base,capture_output=True,text=True,check=True)
    assert json.loads(result.stdout)["inserted"]==1

def test_adjacent_closed_month_blocks_boundary_and_gap_fold_never_applies(paths):
    src,dst,mp=paths
    with sqlite3.connect(src) as db:
        db.execute("INSERT INTO batidas(id,funcionario_id,data_referencia,hora) VALUES(111,11,'2026-11-30','08:00')")
    with connect(dst) as db:
        db.execute("INSERT INTO closing(employee_id,month,snapshot,sha256,actor) VALUES(51,'2026-12','{}',?,'seed')",("b"*64,))
    report=run(*paths)
    assert report["target_reconciliation"]=={"prontas":1,"semana_limite_com_competencia_vizinha_fechada":1}
    with pytest.raises(MigrationError,match="lote inteiro"):
        run(*paths,report["receipt"])
    manifest(mp,rows=[dict(source_employee_id=11,target_employee_id=51,timezone="America/New_York")])
    with sqlite3.connect(src) as db:
        db.execute("INSERT INTO batidas(id,funcionario_id,data_referencia,hora) VALUES(112,11,'2026-11-01','01:30')")
    assert run(*paths)["legacy_punches"]["data_hora_fuso_ou_vigencia_ambigua"]==2


def test_previous_closed_month_also_blocks_boundary(paths):
    src,dst,mp=paths
    with sqlite3.connect(src) as db:
        db.execute("INSERT INTO batidas(id,funcionario_id,data_referencia,hora) VALUES(111,11,'2026-11-01','07:00')")
    with connect(dst) as db:
        db.execute("INSERT INTO closing(employee_id,month,snapshot,sha256,actor) VALUES(51,'2026-10','{}',?,'seed')",("c"*64,))
    report=run(*paths)
    assert report["target_reconciliation"]=={"prontas":1,"semana_limite_com_competencia_vizinha_fechada":1}
    with pytest.raises(MigrationError,match="lote inteiro"):
        run(*paths,report["receipt"])
    with connect(dst) as db:
        assert not db.execute("SELECT 1 FROM manual_punch").fetchone()
