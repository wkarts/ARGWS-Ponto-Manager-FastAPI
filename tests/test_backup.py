from hashlib import sha256
from pathlib import Path
import stat

import pytest

from app.backup import create, verify
from app.db import connect,initialize


def test_snapshot_of_running_wal_can_initialize_separate_installation(tmp_path):
    live=tmp_path/"db.sqlite"
    dst=tmp_path/"snapshot.sqlite"
    initialize(live)
    with connect(live) as w:
        w.execute("INSERT INTO company(name) VALUES ('Sintética')")
        w.commit()
        assert Path(str(live)+"-wal").exists()
        metadata=create(live,dst)
        w.execute("INSERT INTO company(name) VALUES ('Depois do backup')")
    assert metadata==verify(dst,metadata["sha256"])
    assert stat.S_IMODE(dst.stat().st_mode)==0o600
    assert not Path(str(dst)+"-wal").exists()
    with connect(dst) as restored:
        assert [r[0] for r in restored.execute("SELECT name FROM company")]==["Sintética"]
    assert len(list(tmp_path.glob(".ponto-snapshot-*")))==0
    original_hash=sha256(dst.read_bytes()).hexdigest()
    with pytest.raises(ValueError,match="já existe"):
        create(live,dst)
    with pytest.raises(ValueError,match="SHA"):
        verify(dst,"0"*64)
    assert sha256(dst.read_bytes()).hexdigest()==original_hash


def test_refuse_non_app_input_and_destination_alias(tmp_path):
    live=tmp_path/"database.sqlite"
    initialize(live)
    link=tmp_path/"snapshot.sqlite"
    link.symlink_to(tmp_path/"inexistente")
    with pytest.raises(ValueError,match="já existe"):
        create(live,link)
    assert link.is_symlink()
    other=tmp_path/"not-manager.db"
    with connect(other) as db:
        db.execute("CREATE TABLE dummy(id)")
    with pytest.raises(ValueError,match="não é uma base"):
        create(other,tmp_path/"final.sqlite")
    assert not (tmp_path/"final.sqlite").exists()
