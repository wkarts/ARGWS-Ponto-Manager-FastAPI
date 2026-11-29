"""Consistent SQLite backup and portable validation; never overwrites a database."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
from time import monotonic


def regular(path):
    resolved=path.resolve(strict=True)
    if not stat.S_ISREG(resolved.stat().st_mode):
        raise ValueError("Use um arquivo regular.")
    return resolved


def digest(path):
    fingerprint=sha256()
    with path.open("rb") as file:
        for part in iter(lambda: file.read(1024*1024),b""):
            fingerprint.update(part)
    return fingerprint.hexdigest()


def _inspect(db):
    deadline=monotonic()+120
    db.set_progress_handler(lambda: int(monotonic()>deadline),5000)
    schema={table for _,table,kind,*_ in db.execute("PRAGMA table_list") if kind=="table"}
    if not {"account","company","afd","mark","employee","closing"} <= schema:
        raise ValueError("O arquivo não é uma base inicializada do Ponto Manager FastAPI.")
    if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
        raise ValueError("Verificação estrutural SQLite não passou.")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("A cópia contém relacionamentos inválidos.")


def _sqlite_read(path):
    db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=5)
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA query_only=ON")
    return db


def verify(path, expected=None):
    path=regular(path)
    for suffix in ("-wal","-journal","-shm"):
        if path.with_name(path.name+suffix).exists():
            raise ValueError("Verifique uma cópia portátil, não um banco ativo ou com arquivos laterais.")
    before=path.stat()
    with closing(_sqlite_read(path)) as db:
        _inspect(db)
    checksum=digest(path)
    after=path.stat()
    if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(
            after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
        raise ValueError("A cópia mudou durante a verificação.")
    if expected is not None and checksum!=expected:
        raise ValueError("SHA-256 diferente do previsto.")
    return dict(bytes=after.st_size,sha256=checksum)


def create(source, destination):
    src=regular(source)
    dst=destination.parent.resolve(strict=True)/destination.name
    if dst.exists() or dst.is_symlink():
        raise ValueError("O destino já existe; selecione outro nome em uma pasta privada.")
    with tempfile.TemporaryDirectory(dir=dst.parent,prefix=".ponto-snapshot-") as temp:
        portable=Path(temp)/"backup.sqlite"
        portable.touch(mode=0o600)
        with closing(_sqlite_read(src)) as original, closing(sqlite3.connect(portable,timeout=5)) as target:
            deadline=monotonic()+120
            def progress(*_):
                if monotonic()>deadline:
                    raise ValueError("A cópia demorou demais; tente em janela de menor carga.")
            original.backup(target,pages=256,progress=progress,sleep=.05)
            target.execute("PRAGMA journal_mode=DELETE")
            _inspect(target)
        result=verify(portable)
        with portable.open("rb") as file:
            os.fsync(file.fileno())
        # Atomic publication in the same private directory; fail if another backup won the name.
        os.link(portable,dst)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_subparsers(dest="mode",required=True)
    src=mode.add_parser("create")
    src.add_argument("database",type=Path)
    src.add_argument("new_backup",type=Path)
    inspect=mode.add_parser("verify")
    inspect.add_argument("backup",type=Path)
    inspect.add_argument("--expect-sha256")
    args=parser.parse_args()
    try:
        result=(create(args.database,args.new_backup) if args.mode=="create" else verify(args.backup,args.expect_sha256))
    except ValueError as e:
        parser.exit(2,f"Backup não comprovado: {e}\n")
    except (OSError,sqlite3.Error):
        parser.exit(2,"Operação recusada pelo SQLite ou sistema de arquivos; nenhum banco existente foi sobrescrito.\n")
    print(json.dumps(result))


if __name__=="__main__":
    main()
