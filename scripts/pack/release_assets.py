"""Produce and inspect reproducible, channel-specific GitHub release attachments."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import zipfile

CHANNELS = {"develop": "homologacao", "main": "producao"}
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-.][0-9a-zA-Z.-]+)?\Z")
SHA = re.compile(r"[a-f0-9]{40}\Z")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}\Z")


def hash_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def names(branch, version):
    if not VERSION.fullmatch(version):
        raise ValueError("Versão de release inválida.")
    stem = f"ponto-fastapi-{CHANNELS[branch]}-{version}-linux-amd64"
    return stem + ".zip", stem + "-MANIFEST.json", stem + "-SHA256SUMS"


def package(source, target, branch, version, commit, digest, image_id):
    if not SHA.fullmatch(commit) or not DIGEST.fullmatch(digest) or not DIGEST.fullmatch(image_id):
        raise ValueError("Commit, manifesto OCI ou ID inválido.")
    zip_name, manifest_name, sum_name = names(branch, version)
    target.mkdir(exist_ok=False)
    with zipfile.ZipFile(target / zip_name, "x", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_symlink():
                raise ValueError("Links simbólicos não entram no pacote.")
            if not path.is_file():
                continue
            rel = path.relative_to(source).as_posix()
            info = zipfile.ZipInfo(rel)
            info.create_system = 3
            info.external_attr = (0o100755 if path.stat().st_mode & 0o111 else 0o100644) << 16
            with archive.open(info, "w", force_zip64=True) as to, path.open("rb") as frm:
                while chunk := frm.read(1024 * 1024):
                    to.write(chunk)

    report = {
        "schema": 1, "branch": branch, "profile": CHANNELS[branch],
        "version": version, "commit": commit, "oci_manifest": digest,
        "docker_image_id": image_id, "filename": zip_name,
        "package_sha256": hash_file(target / zip_name), "size_bytes": (target / zip_name).stat().st_size,
    }
    (target / manifest_name).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (target / sum_name).write_text(
        f"{report['package_sha256']}  {zip_name}\n{hash_file(target / manifest_name)}  {manifest_name}\n", encoding="utf-8"
    )


def verify(target, branch, version, commit, digest, image_id):
    zip_name, manifest_name, sum_name = names(branch, version)
    paths = [target / n for n in (zip_name, manifest_name, sum_name)]
    if any(not x.is_file() or x.is_symlink() for x in paths) or len(list(target.iterdir())) != 3:
        raise ValueError("Inventário de anexos divergente. Esperado ZIP, manifesto e SHA256SUMS.")
    h = hash_file(paths[0])
    payload = {
        "schema": 1, "branch": branch, "profile": CHANNELS[branch], "version": version,
        "commit": commit, "oci_manifest": digest, "docker_image_id": image_id, "filename": zip_name,
        "package_sha256": h, "size_bytes": paths[0].stat().st_size,
    }
    if json.loads(paths[1].read_text()) != payload:
        raise ValueError("Manifesto não corresponde ao canal, imagem e pacote verificados.")
    manifest_hash = hash_file(paths[1])
    if paths[2].read_text() != f"{h}  {zip_name}\n{manifest_hash}  {manifest_name}\n":
        raise ValueError("Checksums divergentes.")
    return {zip_name: "sha256:" + h, manifest_name: "sha256:" + manifest_hash, sum_name: "sha256:" + hash_file(paths[2])}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["package", "verify"])
    p.add_argument("target", type=Path)
    p.add_argument("branch", choices=CHANNELS)
    p.add_argument("version")
    p.add_argument("commit")
    p.add_argument("manifest")
    p.add_argument("image_id")
    p.add_argument("--source", type=Path)
    a = p.parse_args()
    if a.action == "package":
        if a.source is None:
            p.error("Forneça --source.")
        package(a.source, a.target, a.branch, a.version, a.commit, a.manifest, a.image_id)
    else:
        print(json.dumps(verify(a.target, a.branch, a.version, a.commit, a.manifest, a.image_id)))
