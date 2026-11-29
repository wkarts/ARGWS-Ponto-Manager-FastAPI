import hashlib
import sqlite3
import pytest
from app.migration_inspect import inspect_backup


def test_offline_inventory_is_data_minimized_and_keeps_the_copy(tmp_path):
    path=tmp_path/"sintético #1.sqlite"
    db=sqlite3.connect(path)
    for t in ("empresas","funcionarios","batidas"):db.execute(f"CREATE TABLE {t}(conteudo TEXT)")
    db.execute("INSERT INTO funcionarios VALUES ('NAO_INCLUIR_NO_RELATORIO')")
    db.execute("CREATE VIEW integration_configs AS SELECT conteudo FROM funcionarios")
    db.commit();db.close()
    before=hashlib.sha256(path.read_bytes()).digest()
    obj=inspect_backup(path)
    assert obj["domains"]["people"]["funcionarios"]=={"status":"present","rows":1}
    assert obj["domains"]["operations"]["integration_configs"]=={"status":"ignored_non_table"}
    assert obj["domains"]["devices"]["equipamentos"]=={"status":"absent"}
    assert "NAO_INCLUIR" not in str(obj)
    assert hashlib.sha256(path.read_bytes()).digest()==before and list(tmp_path.iterdir())==[path]
    (tmp_path/(path.name+"-wal")).write_bytes(b"synthetic")
    with pytest.raises(ValueError,match="WAL"):inspect_backup(path)

def test_reject_unrelated_or_not_sqlite(tmp_path):
    path=tmp_path/"outra.sqlite";path.write_bytes(b"not a database")
    with pytest.raises(ValueError,match="Cabeçalho"):inspect_backup(path)
    path.unlink();db=sqlite3.connect(path);db.execute("CREATE TABLE outra(valor)");db.close()
    with pytest.raises(ValueError,match="não reconhecida"):inspect_backup(path)
