"""Exercise digest rollout with a private loopback registry and real Compose."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from time import sleep
from urllib.request import Request, urlopen

from rollout import DB, Host, atomic_json


def main(snapshot, source_image):
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    suffix = f"{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    repo = "ghcr.io/wkarts/argws-ponto-manager-fastapi-homolog@sha256:"
    a, b, broken = [repo + x * 64 for x in ("a", "b", "c")]
    tags = {pin: f"ponto-rollout-ci:{suffix}-{index}" for index, pin in enumerate((a, b, broken))}
    pinned = {}
    reverse = {}
    registry_name = "ponto-rollout-registry-" + suffix

    def docker(*args):
        return subprocess.check_output(["docker", *args], text=True, timeout=180).strip()

    def local_run(args, *, env, **params):
        args = [pinned.get(value, value) for value in args]
        if env and "PONTO_WEB_IMAGE_SHA256" in env:
            synthetic = env["PONTO_WEB_IMAGE_REPO"] + "@sha256:" + env["PONTO_WEB_IMAGE_SHA256"]
            local_env = dict(env, FIXTURE_IMAGE=pinned[synthetic], PONTO_WEB_PORT="0")
        else:
            local_env = env
        result = subprocess.run(args, env=local_env, **params)
        if args[1] == "inspect" and result.stdout:
            record, = json.loads(result.stdout)
            record["Config"]["Image"] = reverse[record["Config"]["Image"]]
            result.stdout = json.dumps([record])
        return result

    created = docker("create", source_image)
    try:
        for index, pin in enumerate((a, b, broken)):
            flags = ["--change", "LABEL org.opencontainers.image.source=https://github.com/wkarts/argws-ponto-manager-fastapi",
                     "--change", "LABEL org.opencontainers.image.version=pr-1-" + str(index + 1) * 40]
            if pin == broken:
                flags += ["--change", 'ENTRYPOINT ["python","-c","raise SystemExit(1)"]']
            docker("commit", *flags, created, tags[pin])
    finally:
        docker("rm", created)

    docker("run", "-d", "--rm", "--name", registry_name, "-p", "127.0.0.1::5000", "registry:2")
    try:
        endpoint = docker("port", registry_name, "5000/tcp")
        assert endpoint.startswith("127.0.0.1:")
        for _ in range(25):
            try:
                with urlopen("http://" + endpoint + "/v2/", timeout=2):
                    break
            except OSError:
                sleep(.4)
        else:
            raise RuntimeError("Registry local não ficou pronto.")
        for index, (pin, tag) in enumerate(tags.items()):
            path = f"fixture-{index}"
            ref = endpoint + "/" + path + ":qa"
            docker("tag", tag, ref)
            docker("push", ref)
            with urlopen(Request(f"http://{endpoint}/v2/{path}/manifests/qa", method="HEAD",
                headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json"}), timeout=5) as response:
                digest = response.headers["Docker-Content-Digest"]
            if not digest or not digest.startswith("sha256:") or len(digest) != 71:
                raise RuntimeError("Registry não confirmou um digest de manifesto.")
            resolved = endpoint + "/" + path + "@" + digest
            docker("image", "rm", ref)
            docker("pull", resolved)
            images = json.loads(docker("image", "inspect", resolved))
            assert resolved in images[0]["RepoDigests"]
            pinned[pin] = resolved
            reverse[resolved] = pin
            print("Registry privado de CI confirmou push/pull:", resolved)
        exercise(snapshot, local_run, docker, suffix, a, b, broken)
    finally:
        subprocess.run(["docker", "rm", "-f", registry_name], check=False)
        for tag in [*pinned.values(), *tags.values()]:
            subprocess.run(["docker", "image", "rm", tag], check=False)


def exercise(snapshot, local_run, docker, suffix, a, b, broken):
    with tempfile.TemporaryDirectory(prefix="ponto-rollout-") as directory:
        root = Path(directory)
        volume = root / "volumes" / "baseline"
        volume.mkdir(parents=True)
        (root / "secrets").mkdir()
        shutil.copyfile(snapshot, volume / DB)
        for path in (volume, volume / DB, root / "secrets"):
            os.chown(path, 10001, 10001)
        project = "ponto-homolog-ci-" + suffix
        template = Path("compose.image.yaml").read_text()
        (root / "compose.image.yaml").write_text(
            "\n".join('  image: "${FIXTURE_IMAGE:?local qa image}"' if ln.startswith("  image: ") else ln
                      for ln in template.splitlines()) + "\n"
        )
        old = {"pin": a, "volume": "baseline"}
        atomic_json(root / "active.json", {"active": old})
        host = Host(root, {"project": project, "port": 48159, "proxy_peer": "127.0.0.1",
                           "maintenance_url": "https://isolated.fixture/"},
                    run=local_run, probe=lambda _url: None)
        try:
            host.boot(old)
            host.execute("deploy", a, b)
            after = json.loads(host.active.read_text())["active"]
            assert after["pin"] == b and after["volume"] != "baseline"
            # Stop web only for the fixture's direct SQLite mutation, never on a live stack.
            host.compose_call(after, "stop", "web")
            db_path = host.data(after) / DB
            with closing(sqlite3.connect(db_path)) as db:
                db.execute("pragma user_version=91")
            os.chown(db_path, 10001, 10001)
            host.boot(after)
            host.execute("rollback", b, a)
            rolled = json.loads(host.active.read_text())["active"]
            assert rolled["pin"] == a and rolled["volume"] != "baseline"
            with closing(sqlite3.connect(host.data(rolled) / DB)) as db:
                assert db.execute("pragma user_version").fetchone() == (91,)
            try:
                host.execute("deploy", a, broken)
            except subprocess.CalledProcessError:
                host.verify_active(rolled)
            else:
                raise AssertionError("Imagem quebrada não pode ser promovida.")
            assert not host.pending.exists()
            print("Ensaio Compose: promoveu B, reverteu a A preservando DB e recuperou A após erro de boot.")
        finally:
            host.compose_call(old, "down", "--timeout", "10")


if __name__ == "__main__":
    main(*sys.argv[1:])
