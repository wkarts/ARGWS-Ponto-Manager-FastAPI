import importlib.util
from hashlib import sha256
from pathlib import Path
import zipfile

import pytest


ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "pack" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


assets = load("release_assets")
profiles = load("profiles")


@pytest.mark.parametrize("branch,profile,version", [
    ("develop", "homologacao", "0.1.0-dev.2.gaaaaaaaaaaaa"),
    ("main", "producao", "0.1.0"),
])
def test_channel_inventory_and_hashes(tmp_path, branch, profile, version):
    pack = tmp_path / "pack"
    pack.mkdir()
    digest = "d" * 64
    commit = "a" * 40
    repo = "ghcr.io/wkarts/argws-ponto-manager-fastapi"
    profiles.generate((ROOT / "compose.image.yaml").read_text(), pack, profile,
                      "ponto-manager-local:v" + version, digest, repo, release=True)
    (pack / "ponto-linux-amd64.docker.tar.gz").write_bytes(b"fixture-docker")
    (pack / "compose.objects.yaml").write_text("services: {}")
    manifest_digest = "sha256:" + digest
    image_id = "sha256:" + "1" * 64

    first, retry = tmp_path / "first", tmp_path / "retry"
    for target in (first, retry):
        assets.package(pack, target, branch, version, commit, manifest_digest, image_id)
    expected = assets.verify(first, branch, version, commit, manifest_digest, image_id)
    assert expected == assets.verify(retry, branch, version, commit, manifest_digest, image_id)
    pkg = first / assets.names(branch, version)[0]
    assert expected[pkg.name] == "sha256:" + sha256(pkg.read_bytes()).hexdigest()
    with zipfile.ZipFile(pkg) as zipf:
        members = set(zipf.namelist())
        assert {".env.example", "compose.offline.yaml", f"compose.{profile}.yaml", "compose.objects.yaml"} <= members
        assert len([x for x in members if x.endswith(".docker.tar.gz")]) == 1
        assert b"PONTO_WEB_BOOTSTRAP_TOKEN=\n" in zipf.read(".env.example")
        assert b"pull_policy: never" in zipf.read("compose.offline.yaml")
    with pytest.raises(ValueError):
        assets.verify(first, branch, version, commit, "sha256:" + "2" * 64, image_id)
    pkg.write_bytes(pkg.read_bytes() + b"divergencia")
    with pytest.raises(ValueError):
        assets.verify(first, branch, version, commit, manifest_digest, image_id)
