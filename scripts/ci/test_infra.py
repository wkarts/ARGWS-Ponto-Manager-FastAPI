from pathlib import Path
import os
import re
import subprocess

from app import backup


ROOT = Path(__file__).resolve().parents[2]


def test_objects_is_separate_and_closed():
    compose = (ROOT / "compose.objects.yaml").read_text()
    assert all(x not in compose for x in ("ports:", "network_mode:", "privileged:", "docker.sock"))
    assert "internal: true" in compose and 'MINIO_BROWSER: "off"' in compose
    assert len(re.findall(r"^    image:", compose, re.M)) == 2
    assert "/run/ponto-objects/password" in compose and "MINIO_ROOT_PASSWORD:" not in compose
    for name in ("compose.yaml", "compose.image.yaml"):
        assert "backup_private" not in (ROOT / name).read_text()


def test_restore_helper_preserves_existing_directory_and_requires_integrity(tmp_path):
    # Exercise the host shell with real backup verification. Docker invocation
    # is simulated here; the workflow separate smoke exercises actual Compose.
    import sqlite3
    from hashlib import sha256

    src = tmp_path / "input.sqlite3"
    with sqlite3.connect(src) as db:
        for table in ("account", "company", "afd", "mark", "employee", "closing"):
            db.execute(f"create table {table} (id integer)")
    checksum = backup.verify(src)["sha256"]

    bindir = tmp_path / "bin"
    bindir.mkdir()
    mock = bindir / "docker"
    mock.write_text(
        '''#!/usr/bin/env bash
set -eu
mount=
while [[ $# -gt 0 && "$1" != verify ]]; do
  if [[ "$1" == -v ]]; then shift; mount=${1%:/transfer:ro}; fi
  shift
done
[[ "$mount" && "$1" == verify ]]
shift
file=$mount/${1#/transfer/}
shift
exec "$PONTO_FIXTURE_PYTHON" -m app.backup verify "$file" "$@"
'''
    )
    mock.chmod(0o700)
    import sys
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "PONTO_FIXTURE_PYTHON": sys.executable}
    destination = tmp_path / "restore"
    args = ["bash", "scripts/deploy/db-admin.sh", "restaurar", str(src)]
    assert subprocess.run([*args, "0" * 64, str(destination)], cwd=ROOT, env=env).returncode != 0
    assert not destination.exists()
    subprocess.run([*args, checksum, str(destination)], cwd=ROOT, env=env, check=True)
    restored = destination / "ponto-web.sqlite3"
    assert sha256(restored.read_bytes()).hexdigest() == checksum
    assert subprocess.run([*args, checksum, str(destination)], cwd=ROOT, env=env).returncode != 0
    assert sha256(restored.read_bytes()).hexdigest() == checksum
