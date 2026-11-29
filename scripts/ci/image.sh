#!/usr/bin/env bash
set -euo pipefail
out=${1:?supply output directory}
mkdir -p "$out"
tag=ponto-web-ci:build
ready=ponto-web-ci:verified
python_base=${PONTO_PYTHON_BASE:-python:3.12-slim}
runtime=runtime_default
if [[ "${PONTO_REGISTRY_HANDOFF:-false}" == true ]]; then
  repo="ghcr.io/${GITHUB_REPOSITORY,,}"
  key=$( { printf '%s\n' "$python_base" linux/amd64; sed -n '/^FROM .* AS runtime_default$/,/^FROM .* AS runtime$/{ /^FROM .* AS runtime$/d; p; }' Dockerfile; cat requirements.txt; } | sha256sum | cut -d' ' -f1)
  printf '%s\n' "$key" >"$out/RUNTIME-KEY"
  dockerconfig=$(mktemp -d)
  export DOCKER_CONFIG="$dockerconfig"
  trap 'rm -rf -- "$dockerconfig"' EXIT
  printf '%s' "$PONTO_READ_TOKEN" | docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin >&2
  base="docker://$repo-base:sha-$key"
  if skopeo inspect --raw "$base" >"$dockerconfig/manifest" 2>"$dockerconfig/err"; then
    digest=$(sha256sum "$dockerconfig/manifest" | cut -d' ' -f1)
    runtime="$repo-base@sha256:$digest"
    skopeo inspect --config "docker://$runtime" | jq -e --arg key "$key" '.config.Labels["io.ponto.runtime.key"] == $key' >/dev/null
    printf 'Base GHCR reutilizada: %s\n' "$runtime"
  else
    if ! grep -Eiq 'manifest unknown|name unknown|manifest_unknown|name_unknown|404 Not Found' "$dockerconfig/err"; then
      cat "$dockerconfig/err" >&2; exit 1
    fi
    docker buildx build --load --platform linux/amd64 --provenance=false --target runtime_default \
      --build-arg "PONTO_PYTHON_BASE=$python_base" --label "io.ponto.runtime.key=$key" \
      --label "org.opencontainers.image.source=$GITHUB_SERVER_URL/$GITHUB_REPOSITORY" -t ponto-web-ci:runtime .
    skopeo copy --format oci docker-daemon:ponto-web-ci:runtime "oci-archive:$out/base.tar:runtime"
  fi
fi
docker buildx build --load --platform linux/amd64 --provenance=false \
  --build-arg "PONTO_NODE_BASE=${PONTO_NODE_BASE:-node:24-slim}" \
  --build-arg "PONTO_PYTHON_BASE=$python_base" \
  --build-arg "PONTO_RUNTIME_BASE=$runtime" \
  --label "org.opencontainers.image.revision=$GITHUB_SHA" \
  --label "org.opencontainers.image.version=$BUILD_VERSION" \
  --label "org.opencontainers.image.source=$GITHUB_SERVER_URL/$GITHUB_REPOSITORY" \
  -t "$tag" .
skopeo copy --format oci "docker-daemon:$tag" "oci-archive:$out/image.tar:ponto"
skopeo copy "oci-archive:$out/image.tar" "docker-daemon:$ready"
test "$(docker inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$ready")" = "$GITHUB_SHA"
cid=$(docker run -d --network none "$ready")
trap 'docker logs "$cid" >&2; docker rm -f "$cid" >/dev/null; if [[ -n "${dockerconfig:-}" ]]; then rm -rf -- "$dockerconfig"; fi' EXIT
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
(cd "$out"; files=(image.tar); [[ ! -f base.tar ]] || files+=(base.tar); [[ ! -f RUNTIME-KEY ]] || files+=(RUNTIME-KEY); sha256sum "${files[@]}" > SHA256SUMS)
