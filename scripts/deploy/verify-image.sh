#!/usr/bin/env bash
# Só o runner hospedado/descartável. Sem registry, conector, proxy ou stack existente.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Somente runner descartável do GitHub." >&2; exit 2; }
handoff=${1:?artefato validado}
(cd "$handoff"; sha256sum --check --strict SHA256SUMS)
umask 077
tmp=$(mktemp -d)
project="ponto-img-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
tag="ponto-web-ci:$project"
export PONTO_WEB_IMAGE_SHA256
PONTO_WEB_IMAGE_SHA256=$(skopeo inspect --raw "oci-archive:$handoff/image.tar" | sha256sum | cut -d' ' -f1)
export PONTO_WEB_DATA_DIR="$tmp/data" PONTO_WEB_SECRETS_DIR="$tmp/secrets" PONTO_WEB_PORT=0
export PONTO_WEB_BOOTSTRAP_TOKEN_FILE=/run/ponto-secrets/bootstrap PONTO_WEB_BOOTSTRAP_TOKEN= PONTO_WEB_BOOTSTRAP_ORIGIN=
export PONTO_WEB_PROXY_IPS=127.0.0.1
export COMPOSE_PROFILES=
cat > "$tmp/local.yml" <<YML
services:
  web:
    image: "$tag"
    pull_policy: never
    ports: ["127.0.0.1:0:8443"]
  worker: {image: "$tag", pull_policy: never}
YML
compose=(docker compose -p "$project" -f compose.image.yaml -f "$tmp/local.yml")
cleanup() {
  "${compose[@]}" --profile worker down >/dev/null || true
  docker image rm "$tag" >/dev/null 2>&1 || true
  sudo chown -Rh "$(id -u):$(id -g)" "$tmp"
  rm -rf -- "$tmp"
}
trap cleanup EXIT
sudo install -d -m 0700 -o 10001 -g 10001 "$tmp/data" "$tmp/secrets"
openssl rand -hex 32 > "$tmp/fixture"
sudo install -m 0400 -o 10001 -g 10001 "$tmp/fixture" "$tmp/secrets/bootstrap"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -keyout "$tmp/key" -out "$tmp/cert" \
  -subj /CN=localhost -addext subjectAltName=IP:127.0.0.1 </dev/null >/dev/null 2>&1
sudo install -m 0400 -o 10001 -g 10001 "$tmp/key" "$tmp/cert" scripts/deploy/fixture-proxy.py "$tmp/secrets/"
# Confere a referência digest do manifesto real; a única substituição no smoke
# é carregar esses mesmos bytes do handoff no daemon sem um registry público.
docker compose -p "$project" -f compose.image.yaml --profile worker config --format json | jq -e --arg d "$PONTO_WEB_IMAGE_SHA256" '
  [.services[] | ((.image|endswith("@sha256:"+$d)) and (has("build")|not))] | all' >/dev/null
skopeo copy "oci-archive:$handoff/image.tar" "docker-daemon:$tag"
"${compose[@]}" up -d --no-build --wait --wait-timeout 90
[[ "$("${compose[@]}" ps --services --status running)" == web ]]
probe() {
  local address
  address=$("${compose[@]}" port web 8000)
  python3 scripts/deploy/smoke-setup.py "$1" "http://$address" "$tmp/fixture" "$tmp/pass"
}
probe_tls() {
  local address
  address=$("${compose[@]}" port web 8443)
  "${compose[@]}" exec -T -d web python /run/ponto-secrets/fixture-proxy.py /run/ponto-secrets/cert /run/ponto-secrets/key
  python3 scripts/deploy/smoke-stack.py "$1" "https://$address" "$tmp/cert" "$tmp/pass" "$tmp/state"
}
probe bootstrap
probe_tls exercise
# Retira o segredo; mesma base em contêiner recriado não reabre o setup.
sudo rm -- "$tmp/secrets/bootstrap"
unset PONTO_WEB_BOOTSTRAP_TOKEN_FILE
"${compose[@]}" up --force-recreate -d --no-build --wait --wait-timeout 90 web
probe verify
probe_tls persist
# Prove recovery in an independent data volume, not only a process restart.
backup=$("${compose[@]}" exec -T web python -m app.backup create /data/ponto-web.sqlite3 /data/snapshot-probe.sqlite | jq -er '.sha256')
sudo install -d -m 0700 -o 10001 -g 10001 "$tmp/restored"
sudo install -m 0600 -o 10001 -g 10001 "$tmp/data/snapshot-probe.sqlite" "$tmp/restored/ponto-web.sqlite3"
[[ "$(sudo sha256sum "$tmp/restored/ponto-web.sqlite3" | cut -d' ' -f1)" == "$backup" ]]
export PONTO_WEB_DATA_DIR="$tmp/restored"
"${compose[@]}" up --force-recreate -d --no-build --wait --wait-timeout 90 web
probe verify
probe_tls persist
echo "Restauração de backup comprovada em volume descartável independente."
if [[ -n "${PONTO_OBJECT_IMAGE:-}" && "${PONTO_REGISTRY_HANDOFF:-false}" != true ]]; then
  bash scripts/deploy/verify-objects.sh "$tmp/data/snapshot-probe.sqlite" "$backup"
else
  object_tag=$(bash scripts/deploy/build-objects-qa.sh)
  # Validate the exact MinIO bytes before allowing any release or offline use.
  PONTO_OBJECT_IMAGE="$object_tag" PONTO_OBJECT_LOCAL_QA=1 \
    bash scripts/deploy/verify-objects.sh "$tmp/data/snapshot-probe.sqlite" "$backup"
  skopeo copy --format oci "docker-daemon:$object_tag" "oci-archive:$handoff/objects.tar:objects"
  (cd "$handoff"; sha256sum objects.tar >> SHA256SUMS)
  docker image rm "$object_tag" >/dev/null
fi
"${compose[@]}" --profile worker up -d --no-build --wait --wait-timeout 90
"${compose[@]}" exec -T worker python /usr/local/bin/ponto-health worker
"${compose[@]}" exec -T worker python -c 'import os, sqlite3; assert os.getuid() == os.getgid() == 10001; db=sqlite3.connect("file:/data/ponto-web.sqlite3?mode=ro",uri=True); assert db.execute("select count(*) from job").fetchone()[0] == 0'
