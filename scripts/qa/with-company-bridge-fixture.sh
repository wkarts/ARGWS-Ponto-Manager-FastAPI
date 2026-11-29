#!/usr/bin/env bash
# Start an isolated HTTPS receiver and run a caller (e.g. a Connector test).
# Set PATH to the FastAPI virtualenv before invoking. No persistent DB or credentials.
set -euo pipefail
(( $# > 0 )) || { echo "Informe o comando de teste do Conector." >&2; exit 2; }
source_root="$(cd "$(dirname "$0")/../.." && pwd)"
temp="$(mktemp -d)"
trap 'if [[ -n ${pid:-} ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi; rm -rf "$temp"' EXIT
export PONTO_WEB_DATABASE="$temp/sintetico.sqlite"
export PYTHONPATH="$source_root${PYTHONPATH:+:$PYTHONPATH}"
export PM_REP_FIRST=00000000-0000-4000-8000-000000000001
export PM_REP_SECOND=00000000-0000-4000-8000-000000000002
export PM_REP_FOREIGN=00000000-0000-4000-8000-000000000003
export PM_BRIDGE_CERT="$temp/cert.pem"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -keyout "$temp/key.pem" -out "$PM_BRIDGE_CERT" \
    -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" \
    -addext "basicConstraints=critical,CA:FALSE" >"$temp/openssl.log" 2>&1
python - <<'PY'
import os
from app.auth import hash_password
from app.config import Config
from app.db import connect,initialize

p=Config.from_env().database
assert not p.exists()
initialize(p)
with connect(p) as db:
    db.execute("INSERT INTO account VALUES(?,?,1)",("fixture",hash_password("fixture-only-password")))
    db.executemany("INSERT INTO company VALUES(?,?)",[(1,"Empresa de teste Bridge"),(2,"Outra empresa de teste")])
    filial=db.execute("INSERT INTO establishment(company_id,name) VALUES(1,'Filial Teste')").lastrowid
    db.execute("INSERT INTO device(company_id,name,timezone,connector_uuid) VALUES(1,'REP matriz','America/Bahia',?)",(os.environ["PM_REP_FIRST"],))
    db.execute("INSERT INTO device(company_id,name,timezone,connector_uuid,establishment_id) VALUES(1,'REP filial','America/Bahia',?,?)",(os.environ["PM_REP_SECOND"],filial))
    db.execute("INSERT INTO device(company_id,name,timezone,connector_uuid) VALUES(2,'REP externo','America/Bahia',?)",(os.environ["PM_REP_FOREIGN"],))
PY
port="${PONTO_TEST_BRIDGE_PORT:-48216}"
export PM_BRIDGE_ORIGIN="https://127.0.0.1:$port"
python -m uvicorn app.main:app --host 127.0.0.1 --port "$port" --ssl-certfile "$PM_BRIDGE_CERT" \
    --ssl-keyfile "$temp/key.pem" >"$temp/uvicorn.log" 2>&1 &
pid=$!
for attempt in {1..40}; do
  kill -0 "$pid" || { cat "$temp/uvicorn.log" >&2; exit 1; }
  if curl -fsS --cacert "$PM_BRIDGE_CERT" "$PM_BRIDGE_ORIGIN/health/live" >/dev/null 2>&1; then break; fi
  sleep 0.2
done
PM_BRIDGE_TOKEN="$(curl -fsS --cacert "$PM_BRIDGE_CERT" -u fixture:fixture-only-password -H 'Content-Type: application/json' \
    -d '{}' "$PM_BRIDGE_ORIGIN/api/v1/admin/companies/1/bridge/token" | python -c 'import json,sys; print(json.load(sys.stdin)["token"])')"
export PM_BRIDGE_TOKEN
"$@"
