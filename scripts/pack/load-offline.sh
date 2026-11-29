#!/usr/bin/env bash
# Este script verifica e carrega a imagem no daemon local; não inicia serviços.
set -euo pipefail
cd "$(dirname "$0")"
sha256sum --check --strict SHA256SUMS
id=$(cat IMAGE-ID); tag=$(cat IMAGE-TAG); sha=$(sed -n 's/^MERGE_TESTADO=//p' REVISAO)
[[ "$id" =~ ^sha256:[a-f0-9]{64}$ && "$tag" =~ ^ponto-manager-homolog:pr-[0-9]+-[a-f0-9]{40}$ && "$sha" =~ ^[a-f0-9]{40}$ ]]
docker image load --input ponto-linux-amd64.docker.tar.gz
[[ "$(docker image inspect -f '{{.Id}}' "$tag")" == "$id" ]]
[[ "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$tag")" == "$sha" ]]
echo "Imagem local verificada: $tag ($id). Nenhuma stack foi iniciada."
