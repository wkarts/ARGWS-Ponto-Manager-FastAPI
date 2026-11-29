#!/usr/bin/env bash
# Reabre apenas o que foi empacotado, em um Docker descartável do GitHub.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
pack=$(realpath -- "${1:?diretório do pacote}")
profile=${2:?perfil}
case "$profile" in
  homologacao) expected_port=48150; suffix=homolog; source=develop; channel=develop;;
  producao) expected_port=48151; suffix=prod; source=production; channel=latest;;
  *) exit 2;;
esac
docker compose --env-file "deploy/$source/.env.example" --profile worker -f "deploy/$source/compose.yaml" \
  config --format json | jq -e --arg port "$expected_port" --arg suffix "$suffix" --arg tag "$channel" '
  all(.services[]; .image==("ghcr.io/wkarts/argws-ponto-manager-fastapi:"+$tag)
     and .pull_policy=="always" and (has("build")|not)) and
  (.services.web.ports[0] | .host_ip=="127.0.0.1" and (.published|tostring)==$port) and
  any(.services.web.volumes[]; .target=="/data" and (.source|endswith("/data-"+$suffix)))' >/dev/null
image=$(cat "$pack/IMAGE-TAG")
base=(docker compose --project-directory "$pack" --env-file "$pack/.env.example")
proof() {
 jq -e --arg image "$image" --arg port "$expected_port" --arg suffix "$suffix" '
   all(.services[]; .image==$image and .pull_policy=="never" and (has("build")|not)) and
   (.services.web.ports[0] | .host_ip == "127.0.0.1" and (.published|tostring)==$port) and
   any(.services.web.volumes[]; .target=="/data" and (.source|endswith("/data-"+$suffix))) and
   any(.services.web.volumes[]; .target=="/run/ponto-secrets" and .read_only and (.source|endswith("/secrets-"+$suffix))) and
   (.services.worker.profiles == ["worker"])'
}
"${base[@]}" --profile worker -f "$pack/compose.offline.yaml" config --format json | proof >/dev/null
digest=$(cat "$pack/IMAGE-MANIFEST-SHA256")
"${base[@]}" --profile worker -f "$pack/compose.$profile.yaml" config --format json | jq -e --arg d "$digest" '
  all(.services[]; (.image|endswith("@"+$d)) and (has("build")|not))' >/dev/null

umask 077
temp=$(mktemp -d)
stack=("${base[@]}" -p "ponto-pack-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT-$profile" -f "$pack/compose.offline.yaml")
export PONTO_WEB_DATA_DIR="$temp/data" PONTO_WEB_SECRETS_DIR="$temp/secrets" PONTO_WEB_PORT=0
export PONTO_WEB_BOOTSTRAP_ORIGIN= PONTO_WEB_BOOTSTRAP_TOKEN= PONTO_WEB_PROXY_IPS=127.0.0.1 COMPOSE_PROFILES=
export PONTO_WEB_BOOTSTRAP_TOKEN_FILE=/run/ponto-secrets/bootstrap
cleanup() {
  "${stack[@]}" down --timeout 10 >/dev/null || true
  sudo chown -Rh "$(id -u):$(id -g)" "$temp"
  rm -rf -- "$temp"
}
trap cleanup EXIT
sudo install -d -o 10001 -g 10001 -m 0700 "$temp/data" "$temp/secrets"
openssl rand -hex 32 >"$temp/token"
sudo install -o 10001 -g 10001 -m 0400 "$temp/token" "$temp/secrets/bootstrap"
"${stack[@]}" up -d --no-build --wait --wait-timeout 90 web
probe() {
  local addr
  addr=$("${stack[@]}" port web 8000)
  python3 scripts/deploy/smoke-setup.py "$1" "http://$addr" "$temp/token" "$temp/pass"
}
probe bootstrap
sudo rm -- "$temp/secrets/bootstrap"
export PONTO_WEB_BOOTSTRAP_TOKEN_FILE=
"${stack[@]}" up -d --force-recreate --no-build --wait --wait-timeout 90 web
probe verify
"${stack[@]}" exec -T web python -m app.backup create /data/ponto-web.sqlite3 /data/package-proof.sqlite3
echo "Pacote $profile: os dois Compose passaram; boot, setup SQLite, backup e persistência aprovados."
