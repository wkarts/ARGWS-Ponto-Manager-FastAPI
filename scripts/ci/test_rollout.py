from pathlib import Path
from types import SimpleNamespace
import importlib.util
import json
import sqlite3
import subprocess

import pytest


spec = importlib.util.spec_from_file_location(
    "rollout", Path(__file__).parents[1] / "deploy/rollout.py"
)
assert spec and spec.loader
ops = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ops)

A = "ghcr.io/wkarts/argws-ponto-manager-fastapi@sha256:" + "a" * 64
B = "ghcr.io/wkarts/argws-ponto-manager-fastapi-homolog@sha256:" + "b" * 64


class DockerFixture:
    def __init__(self, initial):
        self.current, self.failed, self.running = initial, set(), True
        self.calls = []

    def __call__(self, args, *, env, **_):
        self.calls.append(args)
        out = ""
        if args[1] == "compose":
            pin = env["PONTO_WEB_IMAGE_REPO"] + "@sha256:" + env["PONTO_WEB_IMAGE_SHA256"]
            record = (pin, env["PONTO_WEB_DATA_DIR"])
            if "ps" in args:
                out = ("web" if "--services" in args else "id") if self.running else ""
            elif "stop" in args:
                self.running = False
            elif "up" in args:
                if pin in self.failed:
                    raise subprocess.CalledProcessError(1, args)
                self.current, self.running = record, True
            elif "exec" in args:
                assert self.running
            else:
                raise AssertionError(args)
        elif args[1:3] == ["image", "inspect"]:
            out = json.dumps([{"Config": {"Labels": {
                "org.opencontainers.image.source": "https://github.com/wkarts/argws-ponto-manager-fastapi",
                "org.opencontainers.image.version": "pr-1-" + "1" * 40,
            }}}])
        elif args[1] == "inspect":
            out = json.dumps([{"Config": {"Image": self.current[0]}, "Mounts": [
                {"Destination": "/data", "Source": self.current[1]}]}])
        elif args[1] == "run":
            assert not self.running
            old, new = [x.split("src=")[1].split(",")[0] for x in args if "type=bind" in x]
            with sqlite3.connect(Path(old) / ops.DB) as src, sqlite3.connect(Path(new) / ops.DB) as dest:
                src.backup(dest)
        elif args[1] != "pull":
            raise AssertionError(args)
        return SimpleNamespace(stdout=out)


@pytest.fixture
def fixture(tmp_path):
    old = tmp_path / "volumes" / "old"
    old.mkdir(parents=True)
    (tmp_path / "secrets").mkdir()
    with sqlite3.connect(old / ops.DB) as db:
        db.execute("create table marks (value integer)")
        db.execute("insert into marks values (7)")
    ops.atomic_json(tmp_path / "active.json", {"active": {"volume": "old", "pin": A}})
    docker = DockerFixture((A, str(old)))
    host = ops.Host(tmp_path, {"project": "ponto-homolog-test", "port": 48150,
                              "maintenance_url": "https://fixture.invalid/health", "proxy_peer": "127.0.0.1"},
                    run=docker, probe=lambda _: None)
    return host, docker, old


def test_rollout_and_rollback_keep_recent_data(fixture):
    host, docker, old = fixture
    host.execute("deploy", A, B)
    assert docker.current[0] == B
    assert Path(docker.current[1]) != old
    with sqlite3.connect(Path(docker.current[1]) / ops.DB) as db:
        db.execute("insert into marks values (9)")
    host.execute("rollback", B, A)
    assert docker.current[0] == A
    with sqlite3.connect(Path(docker.current[1]) / ops.DB) as db:
        assert db.execute("select value from marks order by value").fetchall() == [(7,), (9,)]
    with sqlite3.connect(old / ops.DB) as db:
        assert db.execute("select value from marks").fetchall() == [(7,)]


def test_failed_image_recovers_old_without_switching_state(fixture):
    host, docker, old = fixture
    docker.failed.add(B)
    with pytest.raises(subprocess.CalledProcessError):
        host.execute("deploy", A, B)
    assert docker.current == (A, str(old)) and docker.running
    assert json.loads(host.active.read_text())["active"]["pin"] == A
    assert not host.pending.exists()


def test_rollback_with_schema_drift_keeps_active_volume(fixture):
    host, docker, _ = fixture
    host.execute("deploy", A, B)
    with sqlite3.connect(Path(docker.current[1]) / ops.DB) as db:
        db.execute("create table incompatible(x)")
    with pytest.raises(RuntimeError, match="schema incompatível"):
        host.execute("rollback", B, A)
    assert docker.current[0] == B


def test_stale_tag_invalid_mount_and_no_maintenance_fail_closed(fixture):
    host, docker, _ = fixture
    with pytest.raises(ValueError):
        host.execute("deploy", A, "repo:latest")
    with pytest.raises(RuntimeError, match="mudou"):
        host.execute("deploy", B, A)
    host.probe = lambda _: (_ for _ in ()).throw(RuntimeError("no maintenance"))
    with pytest.raises(RuntimeError, match="no maintenance"):
        host.execute("deploy", A, B)
    assert not docker.calls
    host.probe = lambda _: None
    docker.current = (A, "/unexpected")
    with pytest.raises(RuntimeError, match="diverge"):
        host.execute("deploy", A, B)
    assert not any(c[1] == "pull" for c in docker.calls)


def test_interrupt_after_atomic_change_keeps_committed_image(fixture, monkeypatch):
    host, docker, old = fixture
    original = ops.atomic_json
    def interrupted(path, data):
        original(path, data)
        if path == host.active:
            raise InterruptedError("interrupção após a troca atômica")
    monkeypatch.setattr(ops, "atomic_json", interrupted)
    with pytest.raises(InterruptedError):
        host.execute("deploy", A, B)
    assert docker.current[0] == B and docker.running
    assert json.loads(host.active.read_text())["active"]["pin"] == B
    assert len([x for x in docker.calls if "up" in x]) == 1
    assert not host.pending.exists()


def test_pending_stays_when_recovering_old_container_fails(fixture):
    host, docker, _ = fixture
    docker.failed.update({A, B})
    with pytest.raises(subprocess.CalledProcessError):
        host.execute("deploy", A, B)
    assert host.pending.exists()
    with pytest.raises(RuntimeError, match="incompleta"):
        host.execute("deploy", A, B)


@pytest.mark.parametrize(("code","marker","allowed"),[
    (503,"homologacao",True),(503,None,False),(503,"outro",False),(500,"homologacao",False)])
def test_maintenance_requires_proxy_marker(monkeypatch,code,marker,allowed):
    from email.message import Message
    from io import BytesIO
    from urllib.error import HTTPError
    headers=Message()
    if marker:
        headers["X-Ponto-Rollout-Maintenance"]=marker
    def response(*args,**kwargs):
        raise HTTPError("https://fixture.invalid",code,"fixture",headers,BytesIO(b"fixture"))
    monkeypatch.setattr(ops,"build_opener",lambda *args: SimpleNamespace(open=response))
    if allowed:
        assert ops.gate("https://fixture.invalid") is None
    else:
        with pytest.raises(RuntimeError,match="janela de manutenção"):
            ops.gate("https://fixture.invalid")
