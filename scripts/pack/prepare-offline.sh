#!/usr/bin/env bash
# Independent install profiles, not independent builds. Only uses validated OCI handoff.
set -euo pipefail
dest=${1:?destino vazio}
handoff=${2:?handoff OCI validado}
: "${GITHUB_SHA:?}" "${PR_HEAD_SHA:?}" "${PR_NUMBER:?}" "${GITHUB_REPOSITORY:?}"
[[ "$GITHUB_SHA" =~ ^[0-9a-f]{40}$ && "$PR_HEAD_SHA" =~ ^[0-9a-f]{40}$ && "$PR_NUMBER" =~ ^[0-9]+$ ]]
[[ ! -e "$dest" && ! -L "$dest" ]]
mkdir -p "$dest"
(cd "$handoff" && sha256sum --check --strict SHA256SUMS)
local_image="ponto-manager-local:pr-$PR_NUMBER-$GITHUB_SHA"
verified=ponto-web-ci:verified
[[ "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$verified")" == "$GITHUB_SHA" ]]
built_version=$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.version"}}' "$verified")
[[ "$built_version" =~ ^[0-9A-Za-z][0-9A-Za-z.+-]*$ ]]
digest=$(skopeo inspect --raw "oci-archive:$handoff/image.tar" | sha256sum | cut -d' ' -f1)
docker tag "$verified" "$local_image"
docker image save "$local_image" | gzip -1 >"$dest/image-shared.tar.gz"
image_id=$(docker image inspect -f '{{.Id}}' "$verified")
for profile in homologacao producao; do
  pack="$dest/$profile"
  mkdir "$pack"
  cp --reflink=auto "$dest/image-shared.tar.gz" "$pack/ponto-linux-amd64.docker.tar.gz"
  printf '%s\n' "$image_id" > "$pack/IMAGE-ID"
  printf '%s\n' "$local_image" > "$pack/IMAGE-TAG"
  printf 'sha256:%s\n' "$digest" > "$pack/IMAGE-MANIFEST-SHA256"
  printf 'VERSAO_PROJETO=%s\nVERSAO_BUILD_OCI=%s\n' "$(cat VERSION)" "$built_version" > "$pack/VERSAO"
  printf 'PR=%s\nHEAD_PR=%s\nMERGE_TESTADO=%s\nPERFIL=%s\nESTADO=VALIDACAO_PR_NAO_PUBLICADA\n' \
    "$PR_NUMBER" "$PR_HEAD_SHA" "$GITHUB_SHA" "$profile" > "$pack/REVISAO"
  python3 scripts/pack/profiles.py "$profile" "$pack" "$local_image" "$digest" "ghcr.io/${GITHUB_REPOSITORY,,}"
  cp scripts/pack/load-offline.sh "$pack/"
  cp docs/INSTALAR.md docs/INFRAESTRUTURA.md docs/BACKUP-RESTAURACAO.md docs/PONTE-OPERACOES-REP.md "$pack/"
  cp docs/OFFLINE.md "$pack/LEIA-ME.md"
  cp scripts/deploy/db-admin.sh "$pack/db-admin.sh"
  cp compose.objects.yaml "$pack/"
  mkdir -p "$pack/scripts/deploy"
  cp scripts/deploy/object-transfer.sh "$pack/scripts/deploy/"
  (cd "$pack" && sha256sum \
    .env.example ponto-linux-amd64.docker.tar.gz IMAGE-ID IMAGE-TAG IMAGE-MANIFEST-SHA256 VERSAO REVISAO \
    "compose.$profile.yaml" compose.offline.yaml PERFIL.md ORIGEM-DO-PERFIL.md load-offline.sh INSTALAR.md LEIA-ME.md INFRAESTRUTURA.md \
    db-admin.sh BACKUP-RESTAURACAO.md PONTE-OPERACOES-REP.md compose.objects.yaml scripts/deploy/object-transfer.sh > SHA256SUMS)
  docker image rm "$local_image" >/dev/null
  bash "$pack/load-offline.sh"
  bash scripts/pack/verify-offline-profile.sh "$pack" "$profile"
done
rm -- "$dest/image-shared.tar.gz"
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  printf '### Pacotes offline PR %s\n\n- Homologação: Compose e boot verificados.\n- Produção: **perfil de ensaio**, Compose e boot verificados; não é release estável.\n\nManifesto OCI compartilhado: sha256:%s\n' "$PR_NUMBER" "$digest" >>"$GITHUB_STEP_SUMMARY"
fi
