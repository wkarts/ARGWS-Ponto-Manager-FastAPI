#!/usr/bin/env bash
set -euo pipefail
out=${1:?supply validated handoff}
repo=$GITHUB_REPOSITORY
sha=$GITHUB_SHA
version=$BUILD_VERSION
tag="v$version"
image="ghcr.io/${repo,,}"
case "$GITHUB_REF_NAME" in
  develop) alias=develop; release_args=(--prerelease --latest=false) ;;
  main) alias=latest; release_args=(--latest) ;;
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
tags=$(gh api --paginate "repos/$repo/git/matching-refs/tags/$tag" | jq -esc --arg ref "refs/tags/$tag" 'add|map(select(.ref==$ref))')
case "$(jq 'length' <<<"$tags")" in
  0) gh api "repos/$repo/git/refs" -f "ref=refs/tags/$tag" -f "sha=$sha" >/dev/null ;;
  1) jq -e --arg sha "$sha" '.[0].object.type == "commit" and .[0].object.sha == $sha' <<<"$tags" >/dev/null ;;
  *) exit 1 ;;
esac
# Não tratar indisponibilidade da API ou erro de autorização como 404.
release_exists=false
if gh api "repos/$repo/releases/tags/$tag" >"$out/release.json" 2>"$out/release.err"; then
  release_exists=true
elif ! grep -q 'HTTP 404' "$out/release.err"; then
  cat "$out/release.err" >&2; exit 1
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
    # Reexecução completa pode reconstruir bases com novos bytes. Só reutilizar
    # a publicação anterior se o recibo e a tag Git já ligam digest -> commit.
    if [[ "$release_exists" != true ]]; then
      echo "Tag OCI já reservada com bytes diferentes; reexecute os jobs falhos da execução original." >&2; exit 1
    fi
    jq -e --arg pin "$image@$published" --arg sha "$sha" '
      (.body|split("\n")) as $lines | ($lines|index($pin)) != null and ($lines|index("Commit: "+$sha)) != null
    ' "$out/release.json" >/dev/null
    expected=$published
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
if [[ "$release_exists" == true ]]; then
  jq -e --arg tag "$tag" --arg pin "$pinned" --arg sha "$sha" --arg alias "$alias" '
    .tag_name == $tag and .draft == false and .prerelease == ($alias == "develop") and
    ((.body|split("\n")) as $lines | ($lines|index($pin)) != null and ($lines|index("Commit: "+$sha)) != null)
  ' "$out/release.json" >/dev/null
else
  guard_head
  printf 'Imagem Linux amd64 validada (Web e worker).\n\n%s\nCommit: %s\n' "$pinned" "$sha" >"$out/notes.md"
  gh release create "$tag" --verify-tag --title "Ponto Manager Web $tag" --notes-file "$out/notes.md" "${release_args[@]}"
fi
guard_head
skopeo copy --preserve-digests "docker://$pinned" "docker://$image:$alias"
test "$(manifest_digest "docker://$image:$alias")" = "$expected"
printf 'Publicado: %s (%s)\n' "$pinned" "$alias" >> "$GITHUB_STEP_SUMMARY"
