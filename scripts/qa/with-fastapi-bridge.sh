#!/usr/bin/env bash
# Launch FastAPI TLS and invoke the separately authorized simulator test in one local process namespace.
set -euo pipefail
if (( $# == 0 )); then echo "Uso: $0 <comando de teste local> [argumentos...]" >&2; exit 2; fi
root=$(cd "$(dirname "$0")/../.." && pwd)
export PYTHONPATH="$root"
out=$(mktemp)
chmod 600 "$out"
p=${PONTO_FASTAPI_PYTHON:-python3}
"$p" "$root/scripts/qa/bridge-v2-cross-fixture.py" > "$out" &
server=$!
cleanup() {
 if [[ -s "$out" ]]; then
   touch "$(dirname "$(head -1 "$out")")/DONE"
 else
   kill "$server" 2>/dev/null || true
 fi
 wait "$server" || true
 rm -- "$out"
}
trap cleanup EXIT
for _ in $(seq 1 80); do
 kill -0 "$server" 2>/dev/null || exit 1
 if [[ -s "$out" ]]; then break; fi
 sleep .1
done
[[ -s "$out" ]]
export PM_FASTAPI_FIXTURE_PARAMS="$(cat "$(head -1 "$out")")"
"$@"
