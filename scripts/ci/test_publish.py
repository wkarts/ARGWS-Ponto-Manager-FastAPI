"""Executa o publicador real contra um registry/API simulados, sem rede nem credenciais."""
import hashlib
import json
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess

import pytest

spec = importlib.util.spec_from_file_location(
    "release_assets", Path(__file__).parents[1] / "pack/release_assets.py"
)
assert spec and spec.loader
packaging = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packaging)


MOCK = '''#!/usr/bin/env python3
import json, os, pathlib, sys
p = pathlib.Path(os.environ["STUB_STATE"])
state = json.loads(p.read_text())
sha = os.environ["GITHUB_SHA"]
v = os.environ["BUILD_VERSION"]
tag = "v" + v
args = sys.argv[1:]
def save():
    p.write_text(json.dumps(state))
def not_found(message):
    print(message, file=sys.stderr)
    sys.exit(1)
if pathlib.Path(sys.argv[0]).name == "gh":
    if args[0] == "api":
        url = next(s for s in args if s.startswith(("repos/", "https://uploads.github.com/repos/")))
        post = "--method" in args and args[args.index("--method")+1] == "POST"
        patch = "--method" in args and args[args.index("--method")+1] == "PATCH"
        if "/git/ref/heads/" in url:
            print(state.get("head", sha))
        elif "matching-refs" in url:
            print(json.dumps(state.get("tags", [])))
        elif url.endswith("/git/refs"):
            state["tags"] = [{"ref": "refs/tags/" + tag, "object":{"type":"commit","sha":sha}}]
            save()
        elif url.endswith("/releases") and post:
            assert "release" not in state
            assert "tag_name=" + tag in args and "target_commitish=" + sha in args and "draft=true" in args
            notes = next(a[6:] for a in args if a.startswith("body=@"))
            state["release"] = {"id":42, "tag_name":tag, "draft":True, "prerelease":"prerelease=true" in args,
                                "body":pathlib.Path(notes).read_text()}
            save()
            print(json.dumps(state["release"]))
        elif url.endswith("/releases"):
            print(json.dumps([state["release"]] if "release" in state else []))
        elif url.endswith("/releases/42/assets"):
            print(json.dumps(state.get("assets", [])))
        elif url.endswith("/releases/42") and patch:
            assert "draft=false" in args and len(state.get("assets", [])) == 3
            assert ("make_latest=false" if state["release"]["prerelease"] else "make_latest=true") in args
            state["release"]["draft"] = False
            save()
            print(json.dumps(state["release"]))
        elif url.endswith("/releases/42"):
            print(json.dumps(state["release"]))
        else: raise AssertionError(args)
    else: raise AssertionError(args)
elif pathlib.Path(sys.argv[0]).name == "curl":
    import hashlib
    assert "Authorization: Bearer fixture" in sys.stdin.read()
    assert "--fail-with-body" in args and "--location" not in args
    asset = pathlib.Path(args[args.index("--data-binary")+1][1:])
    assert args[-1].endswith("/releases/42/assets?name="+asset.name)
    assert state["release"]["draft"] is True
    assert not any(a["name"] == asset.name for a in state.get("assets", []))
    state.setdefault("assets", []).append({
        "name":asset.name, "state":"uploaded",
        "digest":"sha256:"+hashlib.sha256(asset.read_bytes()).hexdigest(),
    })
    save()
else:
    if args[0] == "login":
        sys.stdin.read()
    elif args[:2] == ["inspect","--config"]:
        print(json.dumps({"config":{"Labels":{"org.opencontainers.image.version":v,"org.opencontainers.image.revision":sha}}}))
    elif args[:2] == ["inspect","--raw"]:
        ref=args[2]
        if ref.startswith("oci-archive:"): sys.stdout.write(state["input"])
        elif ref in state: sys.stdout.write(state[ref])
        else: not_found("manifest unknown")
    elif args[:2] == ["copy","--preserve-digests"]:
        src, dst = args[2:]
        if src.startswith("oci-archive:"):
            assert dst not in state, "must never replace an existing version tag"
            state[dst] = state["input"]
        elif "@sha256:" in src:
            import hashlib
            image, digest = src.split("@sha256:")
            raw = state[image + ":" + v]
            assert hashlib.sha256(raw.encode()).hexdigest() == digest
            state[dst] = raw
        else: raise AssertionError(args)
        save()
    else: raise AssertionError(args)
'''


@pytest.mark.parametrize("branch,version,alias", [("develop","0.1.0-dev.2.gcccccccccccc","develop"),("main","0.1.0","latest")])
def test_publish_and_recover_without_overwriting(tmp_path, branch, version, alias):
    if not shutil.which("bash") or not shutil.which("jq") or os.name == "nt":
        pytest.skip("Requires Linux CI tools: bash+jq")
    state = tmp_path / "state.json"
    image_id = "sha256:" + "d" * 64
    raw = json.dumps({"config": {"digest": image_id}, "layers": []})
    state.write_text(json.dumps({"input": raw}))
    for command in ("gh", "skopeo", "curl"):
        exe = tmp_path / command
        exe.write_text(MOCK)
        exe.chmod(0o755)
    sha = "c" * 40
    env = {**os.environ, "PATH": f"{tmp_path}:" + os.environ["PATH"], "GITHUB_REPOSITORY": "fixture/Test",
           "GITHUB_SHA": sha, "GITHUB_REF_NAME": branch, "BUILD_VERSION": version, "GH_TOKEN": "fixture",
           "GITHUB_ACTOR": "fixture", "RUNNER_TEMP": str(tmp_path), "GITHUB_STEP_SUMMARY": str(tmp_path/"summary"),
           "STUB_STATE": str(state)}
    handoff = tmp_path / "handoff"
    handoff.mkdir()
    (handoff / "image.tar").write_bytes(b"archived image stub")
    h = hashlib.sha256((handoff / "image.tar").read_bytes()).hexdigest()
    (handoff / "SHA256SUMS").write_text(f"{h}  image.tar\n")

    packed_source = tmp_path / "packed"
    packed_source.mkdir()
    (packed_source / ".env.example").write_text("PONTO_WEB_BOOTSTRAP_TOKEN=\n")
    packaging.package(packed_source, handoff / "release-assets", branch, version, sha,
                      "sha256:" + hashlib.sha256(raw.encode()).hexdigest(), image_id)

    def run(expect=True):
        r = subprocess.run(["bash", Path(__file__).with_name("publish.sh"), handoff], env=env, capture_output=True)
        assert (r.returncode == 0) == expect, r.stderr.decode()

    remote = "docker://ghcr.io/fixture/test:"
    run()
    previous = json.loads(state.read_text())
    assert previous[remote + alias] == previous[remote + version] == raw
    assert previous["release"]["prerelease"] == (alias == "develop")
    assert remote + ("latest" if alias == "develop" else "develop") not in previous
    assert previous["release"]["draft"] is False
    profile = "homologacao" if alias == "develop" else "producao"
    assert {asset["name"] for asset in previous["assets"]} == set(packaging.names(branch, version))
    assert all(f"-{profile}-" in asset["name"] for asset in previous["assets"])
    run()
    assert json.loads(state.read_text()) == previous
    # Retomar um draft incompleto reutiliza anexos existentes sem regravá-los.
    partial = json.loads(json.dumps(previous))
    partial["assets"].pop()
    partial["release"]["draft"] = True
    state.write_text(json.dumps(partial))
    run()
    assert json.loads(state.read_text()) == previous
    # Artefato removido após a publicação exige decisão humana; nunca auto-repara.
    missing = json.loads(json.dumps(previous))
    missing["assets"].pop()
    state.write_text(json.dumps(missing))
    run(False)
    assert json.loads(state.read_text()) == missing
    state.write_text(json.dumps(previous))
    wrong_asset = previous["assets"][0]
    original_digest = wrong_asset["digest"]
    wrong_asset["digest"] = "sha256:" + "0" * 64
    state.write_text(json.dumps(previous))
    run(False)
    assert json.loads(state.read_text()) == previous
    wrong_asset["digest"] = original_digest
    # A reconstrução divergente nunca recebe os mesmos nomes de release.
    previous["input"] = json.dumps({"config": {"digest": image_id}, "drift": True})
    state.write_text(json.dumps(previous))
    run(False)
    assert json.loads(state.read_text()) == previous
    previous["head"] = "a" * 40
    state.write_text(json.dumps(previous))
    run(False)
    assert json.loads(state.read_text()) == previous
