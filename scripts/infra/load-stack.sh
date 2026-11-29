#!/usr/bin/env bash
# Local Docker import only. Does not start any containers.
set -euo pipefail
cd "$(dirname "$0")"
sha256sum --check --strict SHA256SUMS
{ IFS= read -r header; while IFS=$'\t' read -r service digest id local remote; do
  [[ "$service" =~ ^(web|postgres|minio|pgadmin|redis)$ && "$digest" =~ ^sha256:[0-9a-f]{64}$ && "$id" =~ ^sha256:[0-9a-f]{64}$ ]]
  [[ "$local" == "ponto-$service-local:sha-${digest#sha256:}" ]]
  docker image load --input "images/$service-linux-amd64.tar.gz"
  [[ "$(docker image inspect -f '{{.Id}}' "$local")" == "$id" ]]
done; } < IMAGES.tsv
echo 'Imagens locais verificadas. Nenhuma stack foi iniciada.'
