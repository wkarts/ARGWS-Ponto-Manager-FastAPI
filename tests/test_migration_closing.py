from contextlib import closing
from hashlib import sha256
import json
import sqlite3
import subprocess
import sys

import pytest

from app.auth import hash_password
from app.db import connect
from app.migration_closing import MigrationError, has_archive, run
from test_web import PASS, request, setup


MONTH="2025-11"
ROUTE="/companies/1/reports/legacy-closings"
TOTALS=dict(total_esperado_minutos=480,total_trabalhado_minutos=470,total_saldo_minutos=-10,
            total_atraso_minutos=0,total_extra_minutos=0)
DAY=dict(funcionario_id=11,funcionario_nome="Nome com acento Á",data="2025-11-10",
         jornada_nome="Comercial",tipo_jornada="fixa",horario_esperado_minutos=480,trabalhado_minutos=470,
         saldo_minutos=-10,atraso_minutos=0,extra_minutos=0,saida_antecipada_minutos=10,
         mensagens=[],batidas=["08:00","17:00"],ocorrencias=[],minutos_abonados=0,abonado=False,inconsistente=False)
RAW=(json.dumps(dict(total_funcionarios=1,total_dias=1,rows=[DAY],**TOTALS),ensure_ascii=False,indent=2)+"\n").encode()
AUDIT=(json.dumps(dict(id=89,funcionario_id=11,empresa_id=5,ano=2025,mes=11,relatorio_path="C:/isolado/file.html"),
                  ensure_ascii=False,indent=1)+"\n").encode()


def source(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
        CREATE TABLE empresas(id INTEGER PRIMARY KEY);
        INSERT INTO empresas VALUES(5),(6);
        CREATE TABLE funcionarios(id INTEGER PRIMARY KEY,empresa_id INTEGER,nome TEXT,data_admissao TEXT,data_demissao TEXT);
        INSERT INTO funcionarios VALUES(11,5,'Pessoa sintética','2025-01-01',NULL);
        CREATE TABLE fechamentos_mensais(id INTEGER PRIMARY KEY,funcionario_id INTEGER,empresa_id INTEGER,ano INTEGER,
            mes INTEGER,data_inicial TEXT,data_final TEXT,status TEXT,created_at TEXT,updated_at TEXT,
            total_esperado_minutos INTEGER,total_trabalhado_minutos INTEGER,total_saldo_minutos INTEGER,
            total_atraso_minutos INTEGER,total_extra_minutos INTEGER,total_banco_horas_minutos INTEGER,
            resumo_json TEXT,relatorio_path TEXT);
        CREATE TABLE audit_logs(id INTEGER PRIMARY KEY,entity_name TEXT,record_id INTEGER,
            action_name TEXT,created_at TEXT,payload_json TEXT);
        """)
        db.execute("""INSERT INTO fechamentos_mensais VALUES(89,11,5,2025,11,'2025-11-01','2025-11-30','fechado',
            '2025-12-02T00:10:00+00:00','2025-12-03T02:12:00+00:00',480,470,-10,0,0,99,?,'/inexistente/sintetico.html')""",
            (RAW.decode(),))
        db.execute("INSERT INTO audit_logs VALUES(90,'fechamentos_mensais',89,'generate','2025-12-03 02:12:00',?)",(AUDIT.decode(),))


def mapping(path,**changed):
    obj=dict(version=1,source_company_id=5,target_company_id=1,actor="admin",scope="archive",
             rows=[dict(source_closing_id=89,source_employee_id=11,target_employee_id=50,month=MONTH)])
    obj.update(changed)
    path.write_text(json.dumps(obj))


def target(path,native=False):
    with connect(path) as db:
        db.execute("INSERT INTO account(username,password_hash,administrator) VALUES('admin',?,1)",(hash_password(PASS),))
        db.execute("""INSERT INTO employee(id,company_id,identifier,name,admitted) VALUES
                   (50,1,'012345678901','Pessoa sintética','2025-01-01'),
                   (60,2,'012345678901','Pessoa sintética','2025-01-01')""")
        if native:
            raw=json.dumps(dict(month=MONTH,totals=dict(expected=480,worked=470,balance=-10,late=0,extra=0)))
            db.execute("INSERT INTO closing(employee_id,month,snapshot,sha256,actor) VALUES(50,?,?,?,'admin')",
                       (MONTH,raw,sha256(raw.encode()).hexdigest()))


@pytest.fixture
def paths(setup,tmp_path):
    cfg,client=setup; src=tmp_path/"desktop.sqlite"; mp=tmp_path/"manifest.json"
    source(src);mapping(mp);target(cfg.database,native=True)
    return (src,cfg.database,mp),client


def test_preview_archive_exact_bytes_replay_and_native_untouched(paths):
    args,c=paths;src,dst,_=args
    first=request(c,"GET",ROUTE+"?month="+MONTH,role="view")
    assert first.json()["rows"]==[]
    with connect(dst) as db:
        assert not has_archive(db)
        initial=dict(db.execute("SELECT * FROM closing").fetchone())
    orig=sha256(src.read_bytes()).hexdigest()
    pre=run(*args);assert pre==run(*args)
    assert pre["rows"][0]["native_comparison"]["status"]=="totais_comuns_coincidem"
    assert pre["rows"][0]["audit_entries"]==1 and pre["rows"][0]["external_report_referenced"]
    assert all(v not in json.dumps(pre) for v in ("Nome com acento","Feriado sintético","C:/isolado","08:00","Pessoa sintética"))
    with connect(dst) as db:
        assert not has_archive(db)
    assert run(*args,pre["receipt"])["inserted"]==1
    assert run(*args,pre["receipt"])["inserted"]==0
    with connect(dst) as db:
        assert initial==dict(db.execute("SELECT * FROM closing").fetchone())
        row=db.execute("SELECT * FROM legacy_closing_archive").fetchone()
        assert row["snapshot"]==RAW and row["snapshot_sha"]==sha256(RAW).hexdigest()
        assert db.execute("SELECT payload FROM legacy_closing_audit").fetchone()[0]==AUDIT
        assert db.execute("SELECT action FROM configuration_audit").fetchone()[0]=="migration.closing.archive"
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE legacy_closing_archive SET month='2025-12'")
    assert orig==sha256(src.read_bytes()).hexdigest()
    assert len(list(src.parent.glob("desktop.sqlite*")))==1


def test_acl_attachments_and_scope(paths):
    args,c=paths
    assert run(*args,run(*args)["receipt"])["inserted"]==1
    q="?month="+MONTH
    summary=request(c,"GET",ROUTE+q,"view").json()
    assert not summary["can_download"] and summary["rows"][0]["totals"]["time_bank"]==99
    assert "snapshot" not in summary["rows"][0] and "audit" not in summary["rows"][0]
    item=ROUTE+"/1"
    assert request(c,"GET",item+"/snapshot"+q,"view").status_code==404
    assert request(c,"GET",item+q,"view").status_code==404
    assert request(c,"GET",item+"/snapshot?month=2025-12").status_code==404
    assert request(c,"GET",item.replace("companies/1","companies/2")+"/snapshot"+q,"admin").status_code==404
    details=request(c,"GET",item+q).json()
    assert details["audit"][0]["source_id"]==90 and "payload" not in details["audit"][0]
    for tail,expected in (("/snapshot",RAW),("/audit/90",AUDIT)):
        r=request(c,"GET",item+tail+q)
        assert r.status_code==200 and r.content==expected
        assert r.headers["content-disposition"].startswith("attachment;")
        assert r.headers["content-type"]=="application/octet-stream"
        assert r.headers["cache-control"]=="no-store"
        assert r.headers["x-content-sha256"]==sha256(expected).hexdigest()


def test_declines_corrupt_or_cross_scope_and_competence(paths):
    args,c=paths;src,dst,mp=args
    mapping(mp,scope="reconcile")
    pre=run(*args)
    with pytest.raises(MigrationError,match="somente para conferência"):
        run(*args,pre["receipt"])
    with sqlite3.connect(src) as srcdb:
        obj=json.loads(AUDIT);obj["empresa_id"]=6
        srcdb.execute("UPDATE audit_logs SET payload_json=?",(json.dumps(obj),))
    mapping(mp)
    bad=run(*args)
    assert bad["rows"][0]["reason"]=="trilha_legada_inconsistente_ou_fora_do_escopo"
    with pytest.raises(MigrationError,match="lote inteiro"):
        run(*args,bad["receipt"])
    mapping(mp,rows=[dict(source_closing_id=89,source_employee_id=11,target_employee_id=50,month="2025-12")])
    assert run(*args)["rows"][0]["reason"]=="competencia_ou_resumo_inconsistente"
    mapping(mp,target_company_id=2,rows=[dict(source_closing_id=89,source_employee_id=11,target_employee_id=50,month=MONTH)])
    with sqlite3.connect(src) as srcdb:
        srcdb.execute("UPDATE audit_logs SET payload_json=?",(AUDIT.decode(),))
    assert run(*args)["rows"][0]["reason"]=="vinculo_destino_incompativel"
    with connect(dst) as db:
        assert not has_archive(db)


def test_preview_receipt_stale_then_audit_append_fails_download(paths):
    args,c=paths;src,dst,mp=args
    old=run(*args)
    with sqlite3.connect(src) as db:
        db.execute("UPDATE fechamentos_mensais SET resumo_json=?",(RAW.decode().rstrip(),))
    with pytest.raises(MigrationError,match="vencida"):
        run(*args,old["receipt"])
    assert run(*args,run(*args)["receipt"])["inserted"]==1
    with connect(dst) as db:
        db.execute("INSERT INTO legacy_closing_audit VALUES(1,91,'generate','2025-12-03 02:12:20',?,?)",
                   (AUDIT,sha256(AUDIT).hexdigest()))
    assert request(c,"GET",ROUTE+"/1/snapshot?month="+MONTH).status_code==409
    assert request(c,"GET",ROUTE+"/1/audit/90?month="+MONTH).status_code==409


def test_atomic_schema_rollback_and_wal_guard(paths):
    args,_=paths;src,dst,mp=args
    report=run(*args)
    with connect(dst) as db:
        db.executescript("CREATE TRIGGER simulation before INSERT on configuration_audit BEGIN SELECT RAISE(ABORT,'simulação'); END;")
    with pytest.raises(sqlite3.IntegrityError,match="simulação"):
        run(*args,report["receipt"])
    with connect(dst) as db:
        assert not has_archive(db)
    wal=src.with_name(src.name+"-wal");wal.write_bytes(b"bancada")
    with pytest.raises(MigrationError,match="WAL/journal"):
        run(*args)


def test_cli_parses_exact_schema_and_damaged_daily_totals(paths):
    args,_=paths;src,dst,mp=args
    cmd=[sys.executable,"-m","app.migration_closing","preview","--backup",str(src),"--destination",str(dst),"--map",str(mp)]
    out=json.loads(subprocess.run(cmd,capture_output=True,text=True,check=True).stdout)
    assert out["would_insert"]==1
    with sqlite3.connect(src) as db:
        obj=json.loads(RAW);obj["rows"][0]["trabalhado_minutos"]=0
        db.execute("UPDATE fechamentos_mensais SET resumo_json=?",(json.dumps(obj),))
    assert run(*args)["rows"][0]["reason"]=="competencia_ou_resumo_inconsistente"


def test_immutable_conflict_no_audit_is_not_fabricated_and_branch_grant_does_not_read(paths):
    args,c=paths;src,dst,_=args
    with sqlite3.connect(src) as db:
        db.execute("DELETE FROM audit_logs")
    report=run(*args)
    assert report["rows"][0]["audit_entries"]==0
    assert run(*args,report["receipt"])["inserted"]==1
    with connect(dst) as db:
        db.execute("DELETE FROM membership WHERE username='view'")  # Existing establishment grant stays.
    assert request(c,"GET",ROUTE+"?month="+MONTH,"view").status_code==404
    assert request(c,"GET",ROUTE+"/1?month="+MONTH).json()["audit"]==[]
    with sqlite3.connect(src) as db:
        db.execute("UPDATE fechamentos_mensais SET total_banco_horas_minutos=200")
    r=run(*args)
    assert r["blocked"]==1 and r["would_insert"]==0
    with pytest.raises(MigrationError,match="lote inteiro"):
        run(*args,r["receipt"])
    with connect(dst) as db:
        assert json.loads(db.execute("SELECT metadata FROM legacy_closing_archive").fetchone()[0])["totals"]["time_bank"]==99
