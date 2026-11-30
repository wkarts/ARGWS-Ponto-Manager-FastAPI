"""Offline transfer from a portable, finalized SQLite snapshot into an empty PostgreSQL schema."""
import argparse
from collections import defaultdict
from contextlib import closing
from hashlib import file_digest
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

import psycopg
from psycopg import sql

from .config import Config
from .postgres import PostgresTarget, connect, initialize

_METADATA = {"ponto_schema_migration"}
_ORDER_COLUMNS = {"connector_command", "connector_push_delivery", "rep_bridge_command"}
_BRIDGE_TABLES = frozenset({
    "company_bridge_identity", "company_bridge_receiver", "connector_device_identity",
    "company_bridge_delivery",
})


def _file_hash(path):
    with path.open("rb") as reader:
        return file_digest(reader, "sha256").hexdigest()


def _snapshot_tables(source):
    if source.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite de origem não passou na verificação de estrutura.")
    if source.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("SQLite de origem contém referências inconsistentes.")
    return {name for (name,) in source.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )}


def _destination_layout(connection):
    columns = defaultdict(dict)
    for table, column, identity, nullable in connection.execute("""
        SELECT table_name,column_name,is_identity,is_nullable
        FROM information_schema.columns WHERE table_schema=current_schema()
        ORDER BY ordinal_position
    """):
        if table not in _METADATA:
            columns[table][column] = (identity == "YES", nullable == "YES")
    dependencies = defaultdict(set)
    for table, parent in connection.execute("""
        SELECT child.relname,parent.relname FROM pg_constraint
        JOIN pg_class child ON child.oid=pg_constraint.conrelid
        JOIN pg_class parent ON parent.oid=pg_constraint.confrelid
        WHERE contype='f' AND connamespace=current_schema()::regnamespace
    """):
        if table != parent:
            dependencies[table].add(parent)
    return columns, dependencies


def _copy(source, connection, columns, dependencies, source_tables):
    if not {"company", "account", "employee", "mark"}.issubset(source_tables):
        raise ValueError("Origem não é um banco SQLite compatível do Ponto Manager Web.")
    present_bridge = source_tables & _BRIDGE_TABLES
    if present_bridge and present_bridge != _BRIDGE_TABLES:
        raise ValueError("Snapshot contém um esquema parcial da Bridge; atualize uma cópia da origem.")
    unknown = source_tables - columns.keys()
    if unknown:
        raise ValueError("Tabelas não mapeadas: " + ", ".join(sorted(unknown)))
    known = set()
    counts = {}
    while source_tables - known:
        ready = sorted(t for t in source_tables - known if not (dependencies[t] & source_tables) - known)
        if not ready:
            raise RuntimeError("Não foi possível ordenar as dependências da importação.")
        for name in ready:
            # Names in the approved destination catalog are always quoted in both SQL dialects.
            quoted = '"' + name.replace('"', '""') + '"'
            legacy_cols = [row[1] for row in source.execute(f"PRAGMA table_info({quoted})")]
            extra = set(legacy_cols) - columns[name].keys()
            if extra:
                raise ValueError("Colunas não mapeadas em " + name + ": " + ", ".join(sorted(extra)))
            if name in _ORDER_COLUMNS:
                legacy_cols.append("rowid")
            collist = ", ".join('"' + c.replace('"', '""') + '"' for c in legacy_cols)
            # ASC maintains source insertion order, including self-referential reversals.
            cursor = source.execute(f"SELECT {collist} FROM {quoted} ORDER BY rowid")
            command = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(name), sql.SQL(", ").join(map(sql.Identifier, legacy_cols)),
                sql.SQL(", ").join(sql.Placeholder() for _ in legacy_cols),
            )
            total = 0
            with connection.cursor() as dest:
                while batch := cursor.fetchmany(500):
                    dest.executemany(command, batch)
                    total += len(batch)
            count = connection.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(name))).fetchone()[0]
            if count != total:
                raise RuntimeError("Contagem divergente na transferência de " + name)
            counts[name] = total
        known.update(ready)
    return counts


def _reset_identities(connection, columns, source):
    sqlite_sequences = dict(source.execute("SELECT name,seq FROM sqlite_sequence")) if source.execute(
        "SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'"
    ).fetchone() else {}
    for table, colmap in columns.items():
        for column, (identity, _) in colmap.items():
            if not identity:
                continue
            sequence = sqlite_sequences.get(table, 0) if column == "id" else 0
            max_id = connection.execute(sql.SQL("SELECT max({}) FROM {}").format(
                sql.Identifier(column), sql.Identifier(table)
            )).fetchone()[0]
            next_id = max(0, max_id or 0, sequence) + 1
            connection.execute(sql.SQL("ALTER TABLE {} ALTER COLUMN {} RESTART WITH {}").format(
                sql.Identifier(table), sql.Identifier(column), sql.Literal(next_id)
            ))


def import_sqlite(path, expected_sha256, target):
    """Never opens original for writing; transactions abort as a unit on unexpected data."""
    if not isinstance(target, PostgresTarget):
        raise ValueError("Defina o DSN do PostgreSQL; SQLite não é um destino de migração.")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("Informe um SHA-256 em minúsculas de 64 caracteres.")
    path = path.resolve(strict=True)
    check_sidecars = lambda: any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))
    if not path.is_file() or check_sidecars():
        raise ValueError("Use um snapshot SQLite standalone, sem WAL/SHM/journal.")
    with tempfile.TemporaryDirectory(prefix="ponto-pg-import-") as temporary:
        snapshot = Path(temporary) / "snapshot"
        shutil.copyfile(path, snapshot)
        if check_sidecars() or _file_hash(snapshot) != expected_sha256:
            raise ValueError("Hash divergente ou origem em alteração. Gere outro snapshot.")
        with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro&immutable=1", uri=True)) as source:
            source.execute("PRAGMA trusted_schema=OFF")
            source.execute("PRAGMA query_only=ON")
            source_tables = _snapshot_tables(source)
            initialize(target)
            with connect(target) as db:
                conn = db.connection
                db.execute("BEGIN IMMEDIATE")
                columns, dependencies = _destination_layout(conn)
                conn.execute(sql.SQL("LOCK TABLE {} IN EXCLUSIVE MODE").format(sql.SQL(", ").join(
                    map(sql.Identifier, sorted(columns))
                )))
                for table in sorted(columns):
                    if conn.execute(sql.SQL("SELECT 1 FROM {} LIMIT 1").format(sql.Identifier(table))).fetchone():
                        raise ValueError("Destino deve ser um esquema PostgreSQL novo, sem dados.")
                conn.execute("SET LOCAL ponto.legacy_import = 'yes'")
                counts = _copy(source, conn, columns, dependencies, source_tables)
                if conn.execute("""SELECT 1 FROM company c WHERE NOT EXISTS (
                    SELECT 1 FROM establishment e WHERE e.company_id=c.id AND e.is_headquarters=1
                ) LIMIT 1""").fetchone():
                    raise ValueError("Origem não possui as matrizes exigidas; atualize uma cópia antes de importar.")
                if conn.execute("""SELECT 1 FROM connector_push_delivery d WHERE NOT EXISTS (
                    SELECT 1 FROM connector_command_delivery_ordinal o
                    WHERE o.establishment_id=d.establishment_id AND o.delivery_id=d.delivery_id
                ) LIMIT 1""").fetchone():
                    raise ValueError("Origem não possui ordenação das entregas PMC.")
                _reset_identities(conn, columns, source)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="command", required=True)
    sub = command.add_parser("import-sqlite")
    sub.add_argument("source", type=Path)
    sub.add_argument("--expect-sha256", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps({"rows": import_sqlite(args.source, args.expect_sha256, Config.from_env().database)},
                         ensure_ascii=False, sort_keys=True))
    except (OSError, ValueError, RuntimeError, sqlite3.Error, psycopg.Error) as exc:
        # Do not print DB errors (they can include DSNs, IDs or personal information).
        message = str(exc) if type(exc) in (ValueError, RuntimeError) else "Falha ao ler snapshot ou validar dados no PostgreSQL."
        parser.exit(1, message + "\n")


if __name__ == "__main__":
    main()
