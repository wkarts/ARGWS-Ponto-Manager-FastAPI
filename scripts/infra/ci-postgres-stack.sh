#!/usr/bin/env bash
# Disposable GitHub-hosted CI only; no external app or persisted data is touched.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
handoff=${1:?}
root=$(mktemp -d)
project="ponto-pg-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
cleanup() {
  "${dc[@]}" logs --no-color --tail=35 >&2 || :
  "${dc[@]}" --profile worker --profile tools --profile redis down -v --remove-orphans || :
  sudo rm -rf -- "$root"
}
export PONTO_STACK_NAME="$project" PONTO_SECRET_DIR="$root/secrets"
export PONTO_WEB_PORT=0 PONTO_PGADMIN_PORT=0 PONTO_PULL_POLICY=never
export PONTO_WEB_BOOTSTRAP_TOKEN_FILE=/run/ponto/bootstrap
export PONTO_WEB_IMAGE=ponto-web-ci:verified
export PONTO_POSTGRES_IMAGE=ponto-infra-ci:postgres
export PONTO_PGADMIN_IMAGE=ponto-infra-ci:pgadmin
export PONTO_REDIS_IMAGE=ponto-infra-ci:redis
export PONTO_MINIO_IMAGE=ponto-infra-ci:minio
dc=(docker compose -f deploy/postgres/compose.yaml -p "$project")
trap cleanup EXIT
sudo python3 scripts/infra/init-stack-secrets.py "$PONTO_SECRET_DIR"
skopeo copy "oci-archive:$handoff/objects.tar" "docker-daemon:$PONTO_MINIO_IMAGE"
"${dc[@]}" --profile worker --profile tools --profile redis config --quiet
"${dc[@]}" --profile worker --profile tools --profile redis up -d --wait --wait-timeout 160
web=$("${dc[@]}" port web 8000)
admin=$("${dc[@]}" port pgadmin 5050)
curl --fail --silent --show-error "http://$web/health/live" | jq -e '.status=="ok"'
for ((n=0;n<20;n++)); do
  if curl --fail --silent "http://$admin/misc/ping" | grep -qx PING; then break; fi
  sleep 2
done
curl --fail --silent --show-error "http://$admin/misc/ping" | grep -qx PING
"${dc[@]}" exec -T postgres psql -v ON_ERROR_STOP=1 -U ponto_admin -d ponto -Atc \
 "select to_regclass('public.company') is not null and not (select rolsuper from pg_roles where rolname='ponto_web');" | grep -qx t
"${dc[@]}" exec -T worker test -f /tmp/ponto-worker.heartbeat
# State is not discarded on restart. No image in this check is pushed.
"${dc[@]}" restart web worker
"${dc[@]}" --profile worker up -d --wait --wait-timeout 120 web worker
curl --fail --silent --show-error "http://$web/health/live" | jq -e '.status=="ok"'
