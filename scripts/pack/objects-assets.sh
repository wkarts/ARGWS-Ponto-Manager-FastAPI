#!/usr/bin/env bash
# Copies the optional, already exercised MinIO flavor into an installation bundle.
set -euo pipefail
handoff=${1:?}
pack=${2:?}
repo=${3:?}
[[ "$repo" =~ ^ghcr\.io/[a-z0-9_.-]+/[a-z0-9_.-]+$ ]]
[[ -f "$handoff/objects.tar" ]] || exit 0
src="oci-archive:$(realpath "$handoff/objects.tar")"
digest=$(skopeo inspect --raw "$src" | sha256sum | cut -d' ' -f1)
[[ "$digest" =~ ^[a-f0-9]{64}$ ]]
id=$(skopeo inspect --raw "$src" | jq -er '.config.digest')
[[ "$id" =~ ^sha256:[a-f0-9]{64}$ ]]
local_tag="ponto-minio-local:sha-$digest"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
skopeo copy "$src" "docker-archive:$tmp/objects.docker.tar:$local_tag"
gzip -n -1 <"$tmp/objects.docker.tar" >"$pack/objects-linux-amd64.docker.tar.gz"
printf '%s\n' "$local_tag" >"$pack/OBJECTS-IMAGE-TAG"
printf '%s\n' "$id" >"$pack/OBJECTS-IMAGE-ID"
printf '%s\n' "$repo-minio@sha256:$digest" >"$pack/OBJECTS-IMAGE-ONLINE"
printf '\n# Opcional: cofre privado de cópias SQLite\nPONTO_OBJECT_IMAGE=%s-minio@sha256:%s\n' "$repo" "$digest" >>"$pack/.env.example"
sed -e '/^    image:/s|.*|    image: "'"$local_tag"'"|' -e '/^    image:/a\    pull_policy: never' \
    "$pack/compose.objects.yaml" >"$pack/compose.objects.offline.yaml"
docker compose --profile objects --profile object-cli -f "$pack/compose.objects.offline.yaml" config --quiet
