"""Identidade de release, independente do número/tentativa do workflow."""
import os
import re
import subprocess
from pathlib import Path


def core(s):
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", s):
        raise ValueError(f"SemVer inválida: {s}")
    return tuple(map(int, s.split(".")))


def plan(floor, branch, sha, height, previous_tags, current_tags):
    baseline = core(floor)
    if branch not in {"main", "develop"} or not re.fullmatch(r"[0-9a-f]{40}", sha) or height < 1:
        raise ValueError("Branch, SHA ou altura inválidos")

    # Desconsidera tags de outros produtos, prereleases e tags fora da ancestralidade.
    def stable(tags):
        result = set()
        for tag in tags:
            if tag.startswith("v"):
                try:
                    result.add(core(tag[1:]))
                except ValueError:
                    pass
        return result

    points = stable(current_tags)
    older = stable(previous_tags) - points
    latest = max(older, default=None)
    next_version = max(baseline, (*latest[:2], latest[2] + 1)) if latest else baseline
    if branch == "main" and points:
        if points != {next_version}:
            raise ValueError("Tag estável existente não corresponde ao plano deste commit")
    prefix = ".".join(map(str, next_version))
    return prefix if branch == "main" else f"{prefix}-dev.{height}.g{sha[:12]}"


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def main():
    sha = os.environ["GITHUB_SHA"]
    if git("rev-parse", "HEAD") != sha:
        raise SystemExit("checkout divergente do evento")
    branch = os.environ["GITHUB_REF_NAME"]
    version = plan(Path("VERSION").read_text().strip(), branch, sha,
                   int(git("rev-list", "--count", "--first-parent", sha)),
                   git("tag", "--merged", sha).splitlines(), git("tag", "--points-at", sha).splitlines())
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"version={version}", file=output)


if __name__ == "__main__":
    main()
