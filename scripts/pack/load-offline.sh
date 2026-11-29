#!/usr/bin/env bash
# Este script verifica e carrega a imagem no daemon local; não inicia serviços.
set -euo pipefail
cd "$(dirname "$0")"
sha256sum --check --strict SHA256SUMS
id=$(cat IMAGE-ID); tag=$(cat IMAGE-TAG); sha=$(sed -n 's/^\(MERGE_TESTADO\|COMMIT_TESTADO\)=//p' REVISAO)
[[ "$id" =~ ^sha256:[a-f0-9]{64}$ && "$tag" =~ ^ponto-manager-(local|homolog):(pr-[0-9]+-[a-f0-9]{40}|v[0-9]+\.[0-9]+\.[0-9]+([-\.][a-zA-Z0-9.-]+)?)$ && "$sha" =~ ^[a-f0-9]{40}$ ]]
if [[ -f IMAGE-MANIFEST-SHA256 && -f VERSAO ]]; then
  [[ "$(cat IMAGE-MANIFEST-SHA256)" =~ ^sha256:[a-f0-9]{64}$ ]]
  version=$(sed -n 's/^VERSAO_BUILD_OCI=//p' VERSAO)
  [[ "$version" =~ ^[0-9A-Za-z][0-9A-Za-z.+-]*$ ]]
fi
docker image load --input ponto-linux-amd64.docker.tar.gz
[[ "$(docker image inspect -f '{{.Id}}' "$tag")" == "$id" ]]
[[ "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$tag")" == "$sha" ]]
if [[ -n "${version:-}" ]]; then
  [[ "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.version"}}' "$tag")" == "$version" ]]
fi
echo "Imagem local verificada: $tag ($id). Nenhuma stack foi iniciada."

if [[ -f OBJECTS-IMAGE-TAG ]]; then
  objects_tag=$(cat OBJECTS-IMAGE-TAG)
  objects_id=$(cat OBJECTS-IMAGE-ID)
  [[ "$objects_tag" =~ ^ponto-minio-local:sha-[a-f0-9]{64}$ && "$objects_id" =~ ^sha256:[a-f0-9]{64}$ ]]
  docker image load --input objects-linux-amd64.docker.tar.gz
  [[ "$(docker image inspect -f '{{.Id}}' "$objects_tag")" == "$objects_id" ]]
  echo "Imagem opcional de objetos verificada: $objects_tag. Use compose.objects.offline.yaml se optar pelo MinIO."
fi
