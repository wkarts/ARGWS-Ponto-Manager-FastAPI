"""Read-only inventory of an OFFLINE SQLite backup; no employee values are returned."""
import argparse
import json
import sqlite3
import time
from pathlib import Path

DOMAINS = {
    "companies": ("empresas",), "people": ("funcionarios","departamentos","funcoes","centro_custos"),
    "schedules": ("horarios","escalas","jornadas_trabalho","jornada_dias","jornada_contextos_regras"),
    "holidays": ("feriados","feriados_empresas","feriados_departamentos"),
    "absence": ("ferias_colaboradores","ocorrencias_ponto"),
    "punches": ("batidas","batidas_ignoradas_afd","afd_marcacoes","afd_importacoes"),
    "closing": ("banco_horas_lancamentos","fechamentos_mensais","relatorios_gerados"),
    "devices": ("equipamentos","conector_coletas_log"),
    "access": ("usuarios","perfis_acesso","usuarios_perfis","usuarios_empresas"),
    "operations": ("sync_queue","audit_logs","integration_configs"),
}


def inspect_backup(path: Path, budget=30):
    path=path.resolve(strict=True)
    if not path.is_file(): raise ValueError("Escolha uma cópia SQLite regular")
    if any(p.exists() and p.stat().st_size for p in (Path(str(path)+"-wal"),Path(str(path)+"-journal"))):
        raise ValueError("Há journal/WAL ativo. Gere uma cópia SQLite consistente antes da leitura.")
    with path.open("rb") as f:
        if f.read(16)!=b"SQLite format 3\0": raise ValueError("Cabeçalho SQLite não reconhecido")
    deadline=time.monotonic()+budget
    db=sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True,timeout=1)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.set_progress_handler(lambda:int(time.monotonic()>deadline),5000)
        # Do not execute views, virtual tables, triggers or user-defined expressions.
        catalog={name:kind for schema,name,kind,*_ in db.execute("PRAGMA table_list") if schema=="main"}
        if not {"empresas","funcionarios","batidas"} <= {name for name,kind in catalog.items() if kind=="table"}:
            raise ValueError("Estrutura principal de origem não reconhecida; nenhuma conversão foi tentada")
        areas={}
        for domain,names in DOMAINS.items():
            found={}
            for name in names:
                kind=catalog.get(name)
                if kind!="table":
                    found[name]={"status":"absent" if kind is None else "ignored_non_table"}
                else:
                    rows=db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                    found[name]={"status":"present","rows":rows}
            areas[domain]=found
        return {"mode":"offline_read_only","writes":0,"record_values_included":False,"domains":areas}
    finally:db.close()


def main():
    p=argparse.ArgumentParser(description="Inventaria contagens de um backup SQLite offline do Manager. Não migra dados.")
    p.add_argument("backup",type=Path)
    a=p.parse_args()
    try:print(json.dumps(inspect_backup(a.backup),ensure_ascii=False,indent=2))
    except (OSError,sqlite3.Error,ValueError) as exc:p.exit(2,"Inspeção interrompida: "+str(exc)+"\n")


if __name__=="__main__":main()
