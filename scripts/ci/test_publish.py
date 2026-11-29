"""Executa o publicador real contra um registry/API simulados, sem rede nem credenciais."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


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
        url = next(s for s in args if s.startswith("repos/"))
        if "/git/ref/heads/" in url:
            print(state.get("head", sha))
        elif "matching-refs" in url:
            print(json.dumps(state.get("tags", [])))
        elif url.endswith("/git/refs"):
            state["tags"] = [{"ref": "refs/tags/" + tag, "object":{"type":"commit","sha":sha}}]
            save()
        elif "/releases/tags/" in url:
            if "release" not in state: not_found("HTTP 404")
            print(json.dumps(state["release"]))
        else: raise AssertionError(args)
    elif args[:2] == ["release", "create"]:
        assert "release" not in state
        state["release"] = {"tag_name":tag, "draft":False, "prerelease":"--prerelease" in args,
                            "body":pathlib.Path(args[args.index("--notes-file")+1]).read_text()}
        save()
    else: raise AssertionError(args)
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
    state.write_text(json.dumps({"input": "validated manifest"}))
    for command in ("gh", "skopeo"):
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

    def run(expect=True):
        r = subprocess.run(["bash", Path(__file__).with_name("publish.sh"), handoff], env=env, capture_output=True)
        assert (r.returncode == 0) == expect, r.stderr.decode()

    remote = "docker://ghcr.io/fixture/test:"
    run()
    previous = json.loads(state.read_text())
    assert previous[remote + alias] == previous[remote + version] == "validated manifest"
    assert previous["release"]["prerelease"] == (alias == "develop")
    assert remote + ("latest" if alias == "develop" else "develop") not in previous
    # Completar nova tentativa só com o digest confirmado no recibo anterior.
    previous["input"] = "rebuild with drift"
    state.write_text(json.dumps(previous))
    run()
    assert json.loads(state.read_text())[remote + alias] == "validated manifest"
    # Sem recibo, uma versão de bytes diferentes deve falhar sem sobrescrever.
    del previous["release"]
    state.write_text(json.dumps(previous))
    run(False)
    assert json.loads(state.read_text()) == previous
    previous["head"] = "a" * 40
    state.write_text(json.dumps(previous))
    run(False)
    assert json.loads(state.read_text()) == previous
