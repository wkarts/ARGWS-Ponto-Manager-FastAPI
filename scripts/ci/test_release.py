from release import plan
import pytest

SHA = "a" * 40


def test_first_release_next_patch_future_floor():
    assert plan("0.1.0", "main", SHA, 2, [], []) == "0.1.0"
    assert plan("0.1.0", "main", SHA, 3, ["v0.1.0"], []) == "0.1.1"
    assert plan("0.2.0", "main", SHA, 4, ["v0.1.1"], []) == "0.2.0"


def test_rerunning_same_commit_keeps_tag_and_pre_identity():
    assert plan("0.1.0", "main", SHA, 10, ["v0.1.0", "v0.1.1"], ["v0.1.1"]) == "0.1.1"
    assert plan("0.1.0", "develop", SHA, 7, ["v0.1.0", "v0.1.1-dev.6.g0123456789ab"], []) == "0.1.1-dev.7.gaaaaaaaaaaaa"


@pytest.mark.parametrize("branch", ["feature/test", "main-copy", "refs/tags/v0.1.0"])
def test_unknown_channels_cannot_plan(branch):
    with pytest.raises(ValueError):
        plan("0.1.0", branch, SHA, 1, [], [])


def test_malformed_floor_or_existing_collision_fails_closed():
    with pytest.raises(ValueError):
        plan("0.1", "main", SHA, 1, [], [])
    with pytest.raises(ValueError):
        plan("0.1.0", "main", SHA, 1, ["v1.0.9"], ["v1.0.9"])


@pytest.mark.parametrize("branch,merge_sha,kind,same_repo,present,expect", [
    ("develop", SHA, "User", True, True, True),
    ("feature", SHA, "User", True, True, False),
    ("develop", "b" * 40, "User", True, True, False),
    ("develop", SHA, "Bot", True, True, False),
    ("develop", SHA, "User", False, True, False),
    ("develop", SHA, "User", True, False, False),
])
def test_stable_gate_offline(tmp_path, branch, merge_sha, kind, same_repo, present, expect):
    import json
    import os
    import shutil
    import subprocess
    from pathlib import Path

    if not shutil.which("bash") or not shutil.which("jq") or os.name == "nt":
        pytest.skip("Requires Linux CI tools: bash+jq")
    repo = "fixture/Test"
    pr = {"number": 1, "merged": True, "merged_at": "2026-01-01T00:00:00Z","merge_commit_sha": merge_sha,
          "base": {"ref": "main"}, "head": {"ref": branch, "repo": {"full_name": repo if same_repo else "other/Test"}},
          "merged_by": {"type": kind, "login": "maintainer"}}
    fakegh = tmp_path / "gh"
    fakegh.write_text('#!/bin/bash\ncase "${*: -1}" in */pulls/1) printf "%s" "$TEST_PR";; */pulls) printf "%s" "$TEST_PRS";; *) exit 2;; esac\n')
    fakegh.chmod(0o755)
    cmd = subprocess.run(["bash", Path(__file__).with_name("stable-gate.sh")], capture_output=True,
                         env={**os.environ, "PATH": f"{tmp_path}:" + os.environ["PATH"], "GITHUB_REPOSITORY": repo,
                              "GITHUB_SHA": SHA, "TEST_PRS": json.dumps([pr] if present else []), "TEST_PR": json.dumps(pr),
                              "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")})
    assert (cmd.returncode == 0) == expect, cmd.stderr
    if expect:
        assert "#1 por @maintainer" in (tmp_path / "summary").read_text()
