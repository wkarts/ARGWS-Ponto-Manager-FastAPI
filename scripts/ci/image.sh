#!/usr/bin/env bash
set -euo pipefail
out=${1:?supply output directory}
mkdir -p "$out"
tag=ponto-web-ci:build
ready=ponto-web-ci:verified
docker buildx build --load --platform linux/amd64 --provenance=false \
  --build-arg "PONTO_NODE_BASE=${PONTO_NODE_BASE:-node:24-slim}" \
  --build-arg "PONTO_PYTHON_BASE=${PONTO_PYTHON_BASE:-python:3.12-slim}" \
  --label "org.opencontainers.image.revision=$GITHUB_SHA" \
  --label "org.opencontainers.image.version=$BUILD_VERSION" \
  --label "org.opencontainers.image.source=$GITHUB_SERVER_URL/$GITHUB_REPOSITORY" \
  -t "$tag" .
skopeo copy --format oci "docker-daemon:$tag" "oci-archive:$out/image.tar:ponto"
skopeo copy "oci-archive:$out/image.tar" "docker-daemon:$ready"
test "$(docker inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$ready")" = "$GITHUB_SHA"
cid=$(docker run -d --network none "$ready")
trap 'docker logs "$cid" >&2; docker rm -f "$cid" >/dev/null' EXIT
docker exec -i "$cid" python - <<'PY'
import json, re, time
from pathlib import Path
from urllib.request import urlopen
from urllib.error import URLError

base = "http://127.0.0.1:8000"
for attempt in range(30):
    try:
        with urlopen(base + "/health/live", timeout=2) as res:
            assert json.load(res)["status"] == "ok"
        break
    except URLError:
        if attempt == 29:
            raise
        time.sleep(1)
html = Path("app/static/index.html").read_text()
assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', html)
assert any(".js" in entry for entry in assets), "JavaScript de produção ausente"
for entry in assets:
    with urlopen(base + entry, timeout=4) as res:
        assert res.status == 200 and res.read(1), entry
PY
(cd "$out" && sha256sum image.tar > SHA256SUMS)
