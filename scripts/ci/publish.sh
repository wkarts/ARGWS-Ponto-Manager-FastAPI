#!/usr/bin/env bash
set -euo pipefail
out=${1:?supply validated handoff}
repo=$GITHUB_REPOSITORY
sha=$GITHUB_SHA
version=$BUILD_VERSION
tag="v$version"
image="ghcr.io/${repo,,}"
case "$GITHUB_REF_NAME" in
  develop) alias=develop; draft_args=(--prerelease); release_args=(--prerelease --latest=false) ;;
  main) alias=latest; draft_args=(); release_args=(--latest) ;;
  *) echo "Canal não publicável" >&2; exit 1 ;;
esac
guard_head() {
  test "$(gh api "repos/$repo/git/ref/heads/$GITHUB_REF_NAME" --jq .object.sha)" = "$sha" || {
    echo "Execução superada: não alterar tags/alias." >&2; exit 1; }
}
guard_head
(cd "$out"; sha256sum --check --strict SHA256SUMS)
src="oci-archive:$out/image.tar"
config=$(skopeo inspect --config "$src")
jq -e --arg sha "$sha" --arg version "$version" '
  .config.Labels["org.opencontainers.image.revision"] == $sha and
  .config.Labels["org.opencontainers.image.version"] == $version' <<<"$config" >/dev/null
manifest_digest() {
  local hash
  hash=$(skopeo inspect --raw "$1" | sha256sum)
  echo "sha256:${hash%% *}"
}
expected=$(manifest_digest "$src")
id=$(skopeo inspect --raw "$src" | jq -er '.config.digest | select(test("^sha256:[0-9a-f]{64}$"))')
assetdir="$out/release-assets"
inventory=$(python3 scripts/pack/release_assets.py verify "$assetdir" "$GITHUB_REF_NAME" "$version" "$sha" "$expected" "$id")
reserve_tag=false
tags=$(gh api --paginate "repos/$repo/git/matching-refs/tags/$tag" | jq -esc --arg ref "refs/tags/$tag" 'add|map(select(.ref==$ref))')
case "$(jq 'length' <<<"$tags")" in
  0) reserve_tag=true ;;
  1) jq -e --arg sha "$sha" '.[0].object.type == "commit" and .[0].object.sha == $sha' <<<"$tags" >/dev/null ;;
  *) exit 1 ;;
esac
# A listagem inclui drafts para o token com escrita. O endpoint por tag
# pode omitir drafts; não criar um segundo release se a execução foi interrompida.
lookup_release() {
  gh api --paginate "repos/$repo/releases" | jq -sc --arg tag "$tag" '
    (add // []) | map(select(.tag_name == $tag))
    | if length <= 1 then .[0] // null else error("Mais de um release para a tag") end
  ' >"$out/release.json"
}
lookup_release
release_exists=false
if jq -e ". != null" "$out/release.json" >/dev/null; then release_exists=true; fi
release_meta() {
  jq -e --arg tag "$tag" --arg pin "$image@$expected" --arg sha "$sha" --arg alias "$alias" '
    .tag_name == $tag and .prerelease == ($alias == "develop") and
    ((.body|split("\n")) as $lines | ($lines|index($pin)) != null and ($lines|index("Commit: "+$sha)) != null)
  ' "$out/release.json" >/dev/null
}
asset_preflight() {
  local release_id
  release_id=$(jq -er '.id | select(type=="number" and .>0)' "$out/release.json")
  gh api --paginate "repos/$repo/releases/$release_id/assets" | jq -esc 'add // []' >"$out/remote-assets.json"
  jq -e --argjson desired "$inventory" '
    map(select(.name|startswith("ponto-fastapi-"))) as $ours
    | ($ours | length) == ($ours | map(.name) | unique | length)
    and all($ours[]; .state == "uploaded" and $desired[.name] != null and .digest == $desired[.name])
  ' "$out/remote-assets.json" >/dev/null || {
    echo "Já existe anexo com bytes/canal divergentes; não sobrescrever." >&2
    exit 1
  }
}
assets_complete() {
  jq -e --argjson desired "$inventory" '
    (map(select(.name|startswith("ponto-fastapi-"))) | length) == ($desired|length)
  ' "$out/remote-assets.json" >/dev/null
}
if [[ "$release_exists" == true ]]; then
  release_meta
  asset_preflight
  if jq -e '.draft == false' "$out/release.json" >/dev/null && ! assets_complete; then
    echo "Release já finalizada com anexo ausente; não a alterar automaticamente." >&2
    exit 1
  fi
fi
# O authfile é efêmero e não integra o artefato.
export REGISTRY_AUTH_FILE="$RUNNER_TEMP/ponto-auth.json"
trap 'rm -f "$REGISTRY_AUTH_FILE"' EXIT
printf '%s' "$GH_TOKEN" | skopeo login --authfile "$REGISTRY_AUTH_FILE" --username "$GITHUB_ACTOR" --password-stdin ghcr.io
versioned="docker://$image:$version"
if skopeo inspect --raw "$versioned" >"$out/manifest.remote" 2>"$out/registry.err"; then
  read -r raw _ < <(sha256sum "$out/manifest.remote")
  published="sha256:$raw"
  if [[ "$published" != "$expected" ]]; then
    echo "Tag OCI já reservada com bytes diferentes; use o handoff da execução original, sem sobrescrever." >&2
    exit 1
  fi
else
  if ! grep -Eiq 'manifest unknown|name unknown|manifest_unknown|name_unknown' "$out/registry.err"; then
    cat "$out/registry.err" >&2; exit 1
  fi
  # Se já há release, nunca repovoar uma tag removida com digest diferente.
  if [[ "$release_exists" == true ]]; then
    jq -e --arg pin "$image@$expected" '(.body|split("\n")|index($pin)) != null' "$out/release.json" >/dev/null
  fi
  guard_head
  skopeo copy --preserve-digests "$src" "$versioned"
fi
test "$(manifest_digest "$versioned")" = "$expected"
pinned="$image@$expected"
if [[ "$reserve_tag" == true ]]; then
  guard_head
  gh api "repos/$repo/git/refs" -f "ref=refs/tags/$tag" -f "sha=$sha" >/dev/null
fi
if [[ "$release_exists" == false ]]; then
  guard_head
  printf 'Imagem Linux amd64 validada (Web e worker).\n\n%s\nCommit: %s\n\nAnexos: pacote offline do canal publicado, manifesto e SHA256SUMS.\n' "$pinned" "$sha" >"$out/notes.md"
  gh release create "$tag" --verify-tag --draft --title "Ponto Manager Web $tag" --notes-file "$out/notes.md" "${draft_args[@]}" --repo "$repo"
  lookup_release
  release_meta
  asset_preflight
fi
while IFS= read -r name; do
  if ! jq -e --arg name "$name" 'any(.[]; .name==$name)' "$out/remote-assets.json" >/dev/null; then
    guard_head
    gh release upload "$tag" "$assetdir/$name" --repo "$repo"
  fi
done < <(jq -r 'keys[]' <<<"$inventory")
asset_preflight
assets_complete
if jq -e '.draft == true' "$out/release.json" >/dev/null; then
  guard_head
  gh release edit "$tag" --draft=false "${release_args[@]}" --repo "$repo"
fi
lookup_release
release_meta
jq -e '.draft == false' "$out/release.json" >/dev/null
guard_head
skopeo copy --preserve-digests "docker://$pinned" "docker://$image:$alias"
test "$(manifest_digest "docker://$image:$alias")" = "$expected"
printf 'Publicado: %s (%s)\n' "$pinned" "$alias" >> "$GITHUB_STEP_SUMMARY"
