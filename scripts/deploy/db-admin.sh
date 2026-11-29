#!/usr/bin/env bash
# Operação do SQLite; não substitui o volume ativo.
set -euo pipefail
umask 077
compose_file=${PONTO_COMPOSE_FILE:-compose.image.yaml}
compose=(docker compose -f "$compose_file")
db=/data/ponto-web.sqlite3
usage() {
  echo 'Uso: db-admin.sh {status|backup|verificar ARQUIVO [SHA-256]|restaurar ARQUIVO SHA-256 DIRETÓRIO_NOVO}' >&2
  exit 2
}
case "${1:-}" in
  status)
    [[ "$#" == 1 ]] || usage
    "${compose[@]}" ps web
    "${compose[@]}" exec -T web python /usr/local/bin/ponto-health web
    ;;
  backup)
    [[ "$#" == 1 ]] || usage
    name="backup-$(date -u +%Y%m%dT%H%M%SZ)-$(openssl rand -hex 6).sqlite3"
    "${compose[@]}" exec -T web python -m app.backup create "$db" "/data/$name"
    printf 'Arquivo no volume privado: %s\n' "$name"
    ;;
  verificar|restaurar)
    [[ "$#" -ge 2 && -f "$2" && ! -L "$2" ]] || usage
    file=$(realpath -- "$2")
    hash=${3:-}
    [[ -z "$hash" || "$hash" =~ ^[0-9a-f]{64}$ ]] || usage
    args=()
    if [[ -n "$hash" ]]; then args+=(--expect-sha256 "$hash"); fi
    if [[ "$1" == restaurar ]]; then [[ "$#" == 4 && -n "$hash" ]] || usage; fi
    "${compose[@]}" run --no-build --no-deps --rm -T -v "$(dirname -- "$file"):/transfer:ro" \
      --entrypoint python web -m app.backup verify "/transfer/$(basename -- "$file")" "${args[@]}"
    if [[ "$1" == restaurar ]]; then
      mkdir -m 0700 -- "$4"  # Existing destinations always fail.
      tmp=$(mktemp "$4/.ponto-restore-XXXXXXXX")
      trap 'rm -f -- "$tmp"' EXIT
      install -m 0600 -- "$file" "$tmp"
      printf '%s  %s\n' "$hash" "$tmp" | sha256sum --check --strict
      ln -- "$tmp" "$4/ponto-web.sqlite3"
      echo "Base preparada em diretório novo; o volume ativo não foi alterado."
    fi
    ;;
  *) usage;;
esac
