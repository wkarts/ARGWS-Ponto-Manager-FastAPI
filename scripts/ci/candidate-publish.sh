#!/usr/bin/env bash
set -euo pipefail
out=${1:?diretório do artefato validado}
# Destino FIXO separado da imagem de release. Nenhum input vira nome/tag do registry.
readonly image=ghcr.io/wkarts/argws-ponto-manager-fastapi-homolog
readonly tag="pr-1-sha-$GITHUB_SHA"
bash scripts/ci/candidate-gate.sh
# Não aceite nomes/paths adicionais de um manifesto de checksum.
read -r checksum filename < "$out/SHA256SUMS"
[[ "$checksum" =~ ^[a-f0-9]{64}$ && "$filename" == image.tar ]]
[[ "$(sha256sum "$out/image.tar" | cut -d' ' -f1)" == "$checksum" ]]
src="oci-archive:$out/image.tar"
skopeo inspect --config "$src" | jq -e --arg sha "$GITHUB_SHA" --arg v "pr-1-$GITHUB_SHA" '
  .os=="linux" and .architecture=="amd64" and .config.Labels["org.opencontainers.image.revision"]==$sha
  and .config.Labels["org.opencontainers.image.version"]==$v
  and (.config.Labels["org.opencontainers.image.source"]|ascii_downcase)=="https://github.com/wkarts/argws-ponto-manager-fastapi"' >/dev/null
raw_digest() { skopeo inspect --raw "$1" | sha256sum | cut -d' ' -f1; }
digest="sha256:$(raw_digest "$src")"
authdir=$(mktemp -d)
trap 'rm -rf -- "$authdir"' EXIT
export REGISTRY_AUTH_FILE="$authdir/auth.json"
printf '%s' "$GH_TOKEN" | skopeo login --authfile "$REGISTRY_AUTH_FILE" --username "$GITHUB_ACTOR" --password-stdin ghcr.io
dest="docker://$image:$tag"
if skopeo inspect --raw "$dest" >"$authdir/manifest" 2>"$authdir/error"; then
  [[ "sha256:$(sha256sum "$authdir/manifest" | cut -d' ' -f1)" == "$digest" ]] || { echo "Tag já atribuída a outros bytes; não sobrescrever." >&2; exit 1; }
else
  grep -Eiq 'manifest unknown|name unknown|manifest_unknown|name_unknown' "$authdir/error" || { cat "$authdir/error" >&2; exit 1; }
  bash scripts/ci/candidate-gate.sh
  skopeo copy --preserve-digests "$src" "$dest"
fi
[[ "sha256:$(raw_digest "$dest")" == "$digest" && "sha256:$(raw_digest "docker://$image@$digest")" == "$digest" ]]
# Se a PR avançou durante o upload, não emitir recibo homologável; o digest antigo
# pode ter chegado ao registry e precisa ser identificado como tal, nunca promovido.
bash scripts/ci/candidate-gate.sh
printf '### Candidata Linux/amd64 (não implantada)\n\nPR: #1\n\nCommit: `%s`\n\nImagem: `%s@%s`\n\nTag de localização: `%s:%s`\n' "$GITHUB_SHA" "$image" "$digest" "$image" "$tag" >> "$GITHUB_STEP_SUMMARY"
