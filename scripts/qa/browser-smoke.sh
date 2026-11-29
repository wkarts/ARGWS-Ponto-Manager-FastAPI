#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
root=$(mktemp -d)
export PONTO_WEB_DATABASE="$root/synthetic.sqlite"
port=${PONTO_SMOKE_PORT:-48150}
export PONTO_SMOKE_URL="http://127.0.0.1:$port"
PYTHONPATH=. python scripts/qa/browser-seed.py
python -m uvicorn app.main:app --host 127.0.0.1 --port "$port" >"$root/server.log" 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; rm -f "$root"/synthetic.sqlite* "$root/server.log"; rmdir "$root" || true' EXIT
ready=0
for i in $(seq 1 30);do
 kill -0 "$pid" || { cat "$root/server.log"; exit 1; }
 if curl -fsS "$PONTO_SMOKE_URL/health/live" >/dev/null 2>&1;then ready=1; break;fi
 sleep .2
done
test "$ready" -eq 1
node scripts/qa/browser.cjs
