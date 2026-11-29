#!/usr/bin/env bash
# O merge humano é a decisão de promoção. Revisores adicionais são uma regra
# do repositório, não um pré-requisito oculto para o mantenedor individual.
set -euo pipefail
repo=$GITHUB_REPOSITORY
sha=$GITHUB_SHA
number=$(gh api --paginate "repos/$repo/commits/$sha/pulls" | jq -esr --arg repo "$repo" --arg sha "$sha" '
  add | map(select(.merged_at != null and .merge_commit_sha == $sha and
    .base.ref == "main" and .head.ref == "develop" and
    (.head.repo.full_name|ascii_downcase) == ($repo|ascii_downcase))) |
  if length == 1 then .[0].number else error("PR de promoção não identificada de forma única") end')
pr=$(gh api "repos/$repo/pulls/$number")
actor=$(jq -er --arg sha "$sha" --arg repo "$repo" '
  select(.merged == true and .merged_at != null and .merge_commit_sha == $sha and
    .base.ref == "main" and .head.ref == "develop" and
    (.head.repo.full_name|ascii_downcase) == ($repo|ascii_downcase) and
    .merged_by.type == "User") | .merged_by.login | select(type=="string" and length>0)' <<<"$pr")
printf 'Promoção estável confirmada pelo merge da PR #%s por %s (SHA %s).\n' "$number" "$actor" "$sha"
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  printf 'Promoção `develop → main`: merge da PR #%s por @%s em `%s`.\n' "$number" "$actor" "$sha" >> "$GITHUB_STEP_SUMMARY"
fi
