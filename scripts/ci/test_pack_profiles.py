import importlib.util
import re
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("pack_profiles", ROOT / "scripts/pack/profiles.py")
assert spec and spec.loader
profiles = importlib.util.module_from_spec(spec)
spec.loader.exec_module(profiles)


@pytest.mark.parametrize(
    "profile,port,suffix", [("homologacao", 48150, "homolog"), ("producao", 48151, "prod")]
)
def test_profiles_have_distinct_parameters_and_never_pull_offline(tmp_path, profile, port, suffix):
    tag = "ponto-manager-local:pr-1-" + "a" * 40
    digest = "1" * 64
    repo = "ghcr.io/wkarts/argws-ponto-manager-fastapi"
    profiles.generate(tmp_path, profile, tag, digest, repo)

    env = (tmp_path / ".env.example").read_text()
    assert f"COMPOSE_PROJECT_NAME=ponto-web-{suffix}" in env
    assert f"PONTO_WEB_PORT={port}" in env
    assert f"PONTO_WEB_DATA_DIR=./data-{suffix}" in env and f"PONTO_WEB_SECRETS_DIR=./secrets-{suffix}" in env
    assert f"PONTO_WEB_IMAGE_SHA256={digest}" in env
    assert re.search(r"^PONTO_WEB_BOOTSTRAP_TOKEN=$", env, re.M)
    assert re.search(r"^PONTO_OBJECT_IMAGE=$", env, re.M)

    source = profiles.profile_source(profile)
    source_compose = (source / "compose.yaml").read_text()
    alias = "develop" if profile == "homologacao" else "latest"
    assert f':{alias}}}"' in source_compose and "pull_policy: always" in source_compose
    assert f"PONTO_WEB_IMAGE={repo}:{alias}" in (source / ".env.example").read_text()
    assert "ORIGEM-DO-PERFIL.md" in {item.name for item in tmp_path.iterdir()}

    offline = (tmp_path / "compose.offline.yaml").read_text()
    online = (tmp_path / f"compose.{profile}.yaml").read_text()
    assert f'image: "{tag}"' in offline and "pull_policy: never" in offline
    assert "ghcr.io" not in offline and "build:" not in offline
    assert "PONTO_WEB_IMAGE_SHA256:" in online and repo in online
    assert f":-{port}" in online and f"/data-{suffix}" in online
    assert "release" in (tmp_path / "PERFIL.md").read_text()


def test_workflow_uploads_two_profiles_and_includes_env_examples():
    workflow = (ROOT / ".github/workflows/validate.yml").read_text()
    for profile in ("homologacao", "producao"):
        assert f"/ponto-offline/{profile}/" in workflow
    assert "ponto-fastapi-homologacao-pr-" in workflow
    assert "ponto-fastapi-producao-ensaio-pr-" in workflow
    assert workflow.count("include-hidden-files: true") == 2
