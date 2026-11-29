"""Exercita gate e publicação com simuladores locais; sem autenticação/rede."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
SHA = "c" * 40
IMAGE = "docker://ghcr.io/wkarts/argws-ponto-manager-fastapi-homolog"
REPO = "wkarts/ARGWS-Ponto-Manager-FastAPI"
MOCK = '''#!/usr/bin/env python3
import hashlib,json,os,pathlib,sys
f=pathlib.Path(os.environ["STATE"])
s=json.loads(f.read_text())
a=sys.argv[1:]
repo=os.environ["GITHUB_REPOSITORY"]
sha=os.environ["GITHUB_SHA"]
if sys.argv[0].endswith("/gh"):
    assert a[0]=="api" and not any(x in a for x in ("POST","PATCH","DELETE","-X"))
    u=a[1]
    if "/collaborators/" in u: print(json.dumps({"permission":s["permission"]}))
    elif "/git/ref/heads/" in u: print(s["ref_sha"])
    elif u.endswith("/pulls/1"): print(json.dumps(s["pr"]))
    else: raise AssertionError(a)
elif a[0]=="login": sys.stdin.read()
elif a[:2]==["inspect","--config"]:
    print(json.dumps({"architecture":"amd64","os":"linux","config":{"Labels":{"org.opencontainers.image.revision":sha,
        "org.opencontainers.image.version":"pr-1-"+sha,"org.opencontainers.image.source":"https://github.com/"+repo}}}))
elif a[:2]==["inspect","--raw"]:
    k=a[2]
    if k.startswith("oci-archive:"): print(s["raw"],end="")
    elif "@sha256:" in k:
        blob=s["remote"][k.split("@")[0]+":pr-1-sha-"+sha]
        assert k.split("@sha256:")[1]==hashlib.sha256(blob.encode()).hexdigest(); print(blob,end="")
    elif k in s["remote"]: print(s["remote"][k],end="")
    else: print(s.get("error","manifest unknown"),file=sys.stderr); sys.exit(1)
elif a[:2]==["copy","--preserve-digests"]:
    assert a[2].startswith("oci-archive:") and a[3]=="docker://ghcr.io/wkarts/argws-ponto-manager-fastapi-homolog:pr-1-sha-"+sha
    assert a[3] not in s["remote"]
    s["remote"][a[3]]=s["raw"]; f.write_text(json.dumps(s))
else: raise AssertionError(a)
'''
pytestmark = pytest.mark.skipif(os.name=="nt" or not shutil.which("bash") or not shutil.which("jq"),reason="Bash + jq")


@pytest.fixture
def job(tmp_path):
    for name in ("gh", "skopeo"):
        p = tmp_path/name; p.write_text(MOCK); p.chmod(0o700)
    event = tmp_path/"event"; event.write_text(json.dumps({"after":SHA,"deleted":False,"forced":False}))
    state = {"permission":"admin","ref_sha":SHA,"raw":"manifesto original","remote":{},"pr":{
        "number":1,"state":"open","merged":False,"head":{"sha":SHA,"ref":"feat/ponto-web-fastapi","repo":{"full_name":REPO}},
        "base":{"ref":"develop","repo":{"full_name":REPO}}}}
    (tmp_path/"image.tar").write_bytes(b"archive fixture")
    (tmp_path/"SHA256SUMS").write_text(hashlib.sha256(b"archive fixture").hexdigest()+"  image.tar\n")
    env = {**os.environ,"PATH":str(tmp_path)+":"+os.environ["PATH"],"GITHUB_SHA":SHA,"GITHUB_REF_PROTECTED":"true",
        "GITHUB_REF":"refs/heads/homologacao/fastapi-pr-1","GITHUB_ACTOR":"fixture","GITHUB_TRIGGERING_ACTOR":"fixture",
        "GITHUB_STEP_SUMMARY":str(tmp_path/"summary"),"EXPECTED_SHA":SHA,"GITHUB_EVENT_NAME":"push","GITHUB_EVENT_PATH":str(event),
        "GH_TOKEN":"unit-test","GITHUB_REPOSITORY":REPO,"STATE":str(tmp_path/"state")}

    def run(script, success, **extra):
        Path(env["STATE"]).write_text(json.dumps(state))
        r = subprocess.run(["bash",f"scripts/ci/candidate-{script}.sh",str(tmp_path)],cwd=ROOT,env={**env,**extra},capture_output=True)
        assert (r.returncode==0)==success, r.stderr.decode()
        state.update(json.loads(Path(env["STATE"]).read_text()))

    return run, state, tmp_path


@pytest.mark.parametrize("extra", [
    {"EXPECTED_SHA":"x"*40},{"GITHUB_REF":"refs/heads/main"},{"GITHUB_REF_PROTECTED":"false"},
    {"GITHUB_EVENT_NAME":"pull_request"},{"GITHUB_EVENT_NAME":"pull_request_target"},{"GITHUB_ACTOR":"dependabot[bot]"},
    {"GITHUB_REPOSITORY":"thirdparty/clone"},
])
def test_candidate_event_guard(job, extra):
    run,state,_=job
    run("publish",False,**extra)
    assert not state["remote"]


@pytest.mark.parametrize("case", ["advanced","deleted","force","permission","fork","base","closed","superseded"])
def test_candidate_provenance(job,case):
    run,s,p=job
    if case in ("deleted","force"): (p/"event").write_text(json.dumps({"after":SHA,"deleted":case=="deleted","forced":case=="force"}))
    elif case=="advanced": s["pr"]["head"]["sha"]="b"*40
    elif case=="permission": s["permission"]="write"
    elif case=="fork": s["pr"]["head"]["repo"]["full_name"]="someone/fork"
    elif case=="base": s["pr"]["base"]["ref"]="main"
    elif case=="closed": s["pr"]["state"]="closed"
    else: s["ref_sha"]="d"*40
    run("publish",False)
    assert not s["remote"]


def test_candidate_same_bytes_only(job):
    run,s,p=job
    run("publish",True)
    digest=hashlib.sha256(s["raw"].encode()).hexdigest()
    assert s["remote"]=={IMAGE+":pr-1-sha-"+SHA:s["raw"]}
    assert IMAGE.removeprefix("docker://")+"@sha256:"+digest in (p/"summary").read_text()
    run("publish",True,GITHUB_EVENT_NAME="workflow_dispatch")
    original=s["remote"].copy()
    s["raw"]="drift"
    run("publish",False)
    assert s["remote"]==original


def test_registry_denied_never_treated_as_missing(job):
    run,s,_=job
    s["error"]="unauthorized: denied"
    run("publish",False)
    assert not s["remote"]
