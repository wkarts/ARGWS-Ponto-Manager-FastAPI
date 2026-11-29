#!/usr/bin/env bash
# Assembles attachments before the publisher obtains any write credentials.
set -euo pipefail
handoff=${1:?handoff OCI já validado}
branch=${GITHUB_REF_NAME:?}
version=${BUILD_VERSION:?}
repo=${GITHUB_REPOSITORY:?}
sha=${GITHUB_SHA:?}
[[ "$sha" =~ ^[0-9a-f]{40}$ ]]
case "$branch" in develop) profile=homologacao;; main) profile=producao;; *) exit 2;; esac
(cd "$handoff"; sha256sum --check --strict SHA256SUMS)
archive="oci-archive:$(realpath "$handoff/image.tar")"
manifest=$(skopeo inspect --raw "$archive")
# Use raw bytes (without shell command substitution stripping trailing newlines).
digest="sha256:$(skopeo inspect --raw "$archive" | sha256sum | cut -d' ' -f1)"
id=$(jq -er '.config.digest | select(test("^sha256:[0-9a-f]{64}$"))' <<<"$manifest")
skopeo inspect --config "$archive" | jq -e --arg sha "$sha" --arg version "$version" '
  .config.Labels["org.opencontainers.image.revision"]==$sha and
  .config.Labels["org.opencontainers.image.version"]==$version' >/dev/null
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
pack="$tmp/$profile"
mkdir "$pack"
tag="ponto-manager-local:v$version"
python3 scripts/pack/profiles.py "$profile" "$pack" "$tag" "${digest#sha256:}" "ghcr.io/${repo,,}" --release
skopeo copy "$archive" "docker-archive:$tmp/docker.tar:$tag"
gzip -n -1 <"$tmp/docker.tar" >"$pack/ponto-linux-amd64.docker.tar.gz"
rm -- "$tmp/docker.tar"
printf '%s\n' "$id" > "$pack/IMAGE-ID"
printf '%s\n' "$tag" > "$pack/IMAGE-TAG"
printf '%s\n' "$digest" > "$pack/IMAGE-MANIFEST-SHA256"
printf 'VERSAO_PROJETO=%s\nVERSAO_BUILD_OCI=%s\n' "$(cat VERSION)" "$version" >"$pack/VERSAO"
printf 'COMMIT_TESTADO=%s\nPERFIL=%s\nCANAL=%s\n' "$sha" "$profile" "$branch" >"$pack/REVISAO"
cp docs/INSTALAR.md docs/INFRAESTRUTURA.md docs/BACKUP-RESTAURACAO.md docs/PONTE-OPERACOES-REP.md "$pack/"
cp docs/OFFLINE.md "$pack/LEIA-ME.md"
cp scripts/deploy/db-admin.sh scripts/pack/load-offline.sh compose.objects.yaml "$pack/"
mkdir -p "$pack/scripts/deploy"
cp scripts/deploy/object-transfer.sh "$pack/scripts/deploy/"
bash scripts/pack/objects-assets.sh "$handoff" "$pack" "ghcr.io/${repo,,}"
(cd "$pack"; find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum >"$tmp/SHA256SUMS")
mv -- "$tmp/SHA256SUMS" "$pack/SHA256SUMS"
bash "$pack/load-offline.sh"
bash scripts/pack/verify-offline-profile.sh "$pack" "$profile"
python3 scripts/pack/release_assets.py package "$handoff/release-assets" "$branch" "$version" "$sha" "$digest" "$id" --source "$pack"
python3 scripts/pack/release_assets.py verify "$handoff/release-assets" "$branch" "$version" "$sha" "$digest" "$id"
