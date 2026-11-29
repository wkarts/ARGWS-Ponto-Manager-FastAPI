#!/usr/bin/env bash
# Prova opt-in somente no runner efêmero, com uma cópia SQLite sintética.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
snapshot=${1:?snapshot sintético}
checksum=${2:?hash}
[[ "$checksum" =~ ^[0-9a-f]{64}$ ]]
if [[ "${PONTO_OBJECT_LOCAL_QA:-}" == 1 ]]; then
  [[ "${PONTO_OBJECT_IMAGE:?imagem local de teste}" == "ponto-objects-qa:run-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" ]]
  [[ "$(docker inspect --format '{{index .Config.Labels "org.opencontainers.image.title"}}' "$PONTO_OBJECT_IMAGE")" == "Ponto MinIO QA (local only)" ]]
else
  [[ "${PONTO_OBJECT_IMAGE:?imagem MinIO de teste}" =~ ^[a-zA-Z0-9_.:/-]+@sha256:[0-9a-f]{64}$ ]]
fi
printf '%s  %s\n' "$checksum" "$snapshot" | sudo sha256sum --check --strict
umask 077
tmp=$(mktemp -d)
project="ponto-objects-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
export PONTO_OBJECT_DATA_DIR="$tmp/objects" PONTO_OBJECT_CREDENTIALS_DIR="$tmp/secrets"
export PONTO_OBJECT_TRANSFER_DIR="$tmp/transfer"
vol=(docker compose --profile objects -p "$project" -f compose.objects.yaml)
cleanup() {
  "${vol[@]}" down --timeout 10 >/dev/null || true
  sudo rm -rf -- "$tmp" # Only the directory created by this invocation.
}
trap cleanup EXIT
sudo install -d -m 0700 -o 10001 -g 10001 "$tmp"/{objects,secrets,transfer}
openssl rand -hex 16 >"$tmp/user"
openssl rand -hex 32 >"$tmp/pass"
sudo install -m 0400 -o 10001 -g 10001 "$tmp/user" "$tmp/secrets/user"
sudo install -m 0400 -o 10001 -g 10001 "$tmp/pass" "$tmp/secrets/password"
rm -- "$tmp/user" "$tmp/pass"
sudo install -m 0600 -o 10001 -g 10001 "$snapshot" "$tmp/transfer/$checksum.sqlite3"
"${vol[@]}" --profile object-cli config --format json | jq -e '
  .networks.backup_private.internal and
  ([.services[] | ((has("ports")|not) and (has("build")|not))] | all)' >/dev/null
if [[ "${PONTO_OBJECT_LOCAL_QA:-}" != 1 ]]; then "${vol[@]}" pull objects; fi
"${vol[@]}" up -d --no-build objects
timeout 70 "${vol[@]}" run --rm --no-deps object-transfer init
"${vol[@]}" run --rm --no-deps object-transfer put "$checksum"
sudo rm -- "$tmp/transfer/$checksum.sqlite3"
# Keep the MinIO object live across an isolated rollout/rollback of the app;
# the backup transfer test below confirms it is byte-identical afterwards.
if [[ -n "${3:-}" ]]; then
  [[ "$3" == "ponto-web-ci:ponto-img-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" ]]
  sudo --preserve-env=GITHUB_ACTIONS,RUNNER_ENVIRONMENT,GITHUB_RUN_ID,GITHUB_RUN_ATTEMPT \
    python3 scripts/deploy/verify-rollout.py "$snapshot" "$3"
fi
"${vol[@]}" up -d --no-build --force-recreate objects
timeout 70 "${vol[@]}" run --rm --no-deps object-transfer init
"${vol[@]}" run --rm --no-deps object-transfer get "$checksum"
printf '%s  %s\n' "$checksum" "$tmp/transfer/$checksum.sqlite3" | sudo sha256sum --check --strict
sudo cmp -- "$snapshot" "$tmp/transfer/$checksum.sqlite3"
if "${vol[@]}" run --rm --no-deps object-transfer get "$checksum"; then
  echo "O download não pode sobrescrever uma cópia existente." >&2; exit 2
fi
echo "MinIO isolado: upload, persistência, download íntegro e proteção contra sobrescrita comprovados."
