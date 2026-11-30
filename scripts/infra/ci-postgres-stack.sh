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
# Host access only for the integration runner; release Compose keeps both private.
cat > "$root/fixture.yaml" <<'YAML'
networks:
  fixture: {}
services:
  postgres:
    networks: [private, fixture]
    ports: ["127.0.0.1:0:5432"]
  minio:
    networks: [private, fixture]
    ports: ["127.0.0.1:0:9000"]
YAML
dc=(docker compose -f deploy/postgres/compose.yaml -f "$root/fixture.yaml" -p "$project")
trap cleanup EXIT
sudo python3 scripts/infra/init-stack-secrets.py "$PONTO_SECRET_DIR"
# Exercise leading hyphens deterministically using only disposable CI secrets.
sudo python3 - "$PONTO_SECRET_DIR" <<'PY'
from pathlib import Path
import sys

root = Path(sys.argv[1])
for relative in ("minio/root.password", "app/s3.password"):
    path = root / relative
    path.write_text("-" + path.read_text(encoding="utf-8"), encoding="utf-8")
PY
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

export PM_PG_TEST_DSN="postgresql://ponto_admin:$(sudo cat "$PONTO_SECRET_DIR/postgres/admin.password")@$("${dc[@]}" port postgres 5432)/ponto"
export PM_S3_TEST_ENDPOINT="http://$("${dc[@]}" port minio 9000)" PM_S3_TEST_BUCKET=ponto-arquivos
export PM_S3_TEST_ACCESS_KEY="$(sudo cat "$PONTO_SECRET_DIR/app/s3.user")"
export PM_S3_TEST_SECRET_KEY="$(sudo cat "$PONTO_SECRET_DIR/app/s3.password")"
export PM_PG_TEST_CONTAINER="$("${dc[@]}" ps -q postgres)"
export PM_PG_TEST_BIN="$root/pgbin"
mkdir "$PM_PG_TEST_BIN"
cat >"$PM_PG_TEST_BIN/pg_dump" <<'BASH'
#!/usr/bin/env bash
set -euo pipefail
options=()
file=
while (($#)); do
    if [[ "$1" == -f ]]; then file=$2; shift 2; else options+=("$1"); shift; fi
done
docker exec -i -e PGHOST=127.0.0.1 -e PGPORT=5432 -e PGUSER -e PGDATABASE -e PGPASSWORD \
  "$PM_PG_TEST_CONTAINER" pg_dump "${options[@]}" >"${file:?}"
BASH
cat >"$PM_PG_TEST_BIN/pg_restore" <<'BASH'
#!/usr/bin/env bash
set -euo pipefail
docker exec -i -e PGHOST=127.0.0.1 -e PGPORT=5432 -e PGUSER -e PGDATABASE -e PGPASSWORD \
  "$PM_PG_TEST_CONTAINER" pg_restore "${@:1:$#-1}" <"${@: -1}"
BASH
chmod 755 "$PM_PG_TEST_BIN"/pg_*
python3 -m pytest -q tests/test_postgres.py
# State is not discarded on restart. No image in this check is pushed.
"${dc[@]}" restart web worker
"${dc[@]}" --profile worker up -d --wait --wait-timeout 120 web worker
# Compose can reassign a loopback bind configured with port 0 after restart.
web=$("${dc[@]}" port web 8000)
curl --fail --silent --show-error "http://$web/health/live" | jq -e '.status=="ok"'
