#!/bin/sh
# Runs inside the optional internal backup network.
set -eu
umask 077
read_secret() {
    val=$(cat "$1")
    case "$val" in ''|*[!A-Za-z0-9]*) echo "Credencial local inválida." >&2; exit 2;; esac
    printf %s "$val"
}
user=$(read_secret /run/ponto-objects/user)
secret=$(read_secret /run/ponto-objects/password)
[ "${#user}" -ge 8 ] && [ "${#secret}" -ge 32 ]
export MC_HOST_vault="http://$user:$secret@objects:9000"
unset user secret
mc() { command mc --config-dir /tmp/ponto-mc "$@"; }
bucket=vault/ponto-backups
case "${1:-}" in
    init)
        mc ready vault >/dev/null
        mc mb --ignore-existing "$bucket"
        ;;
    put|get)
        [ "$#" -eq 2 ]
        checksum=$2
        case "$checksum" in ''|*[!0-9a-f]*) exit 2;; esac
        [ "${#checksum}" -eq 64 ]
        file="/transfer/$checksum.sqlite3"
        object="$bucket/$checksum.sqlite3"
        if [ "$1" = put ]; then
            [ -f "$file" ] && [ ! -L "$file" ]
            printf '%s  %s\n' "$checksum" "$file" | sha256sum -c >/dev/null
            if mc stat "$object" >/dev/null 2>&1; then
                echo "Objeto de backup já existe; não foi alterado." >&2
                exit 2
            fi
            mc cp --quiet "$file" "$object"
        else
            [ ! -e "$file" ] && [ ! -L "$file" ]
            temporary=$(mktemp /transfer/.ponto-download-XXXXXXXX)
            trap 'rm -f -- "$temporary"' EXIT
            mc cp --quiet "$object" "$temporary"
            printf '%s  %s\n' "$checksum" "$temporary" | sha256sum -c >/dev/null
            ln "$temporary" "$file"
        fi
        ;;
    list) mc ls "$bucket";;
    *) echo "Use init, list, put SHA-256 ou get SHA-256." >&2; exit 2;;
esac
