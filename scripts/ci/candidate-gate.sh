#!/usr/bin/env bash
# Somente leitura. Não aceite destino, PR ou origem fornecidos por um workflow caller.
set -euo pipefail
deny() { printf 'Candidata recusada: %s\n' "$*" >&2; exit 1; }
readonly repo=wkarts/ARGWS-Ponto-Manager-FastAPI
readonly branch=homologacao/fastapi-pr-1
[[ "${GITHUB_REPOSITORY,,}" == "${repo,,}" && "$GITHUB_REF" == "refs/heads/$branch" && "$GITHUB_REF_PROTECTED" == true ]] || deny "repositório/ref protegida"
[[ "$GITHUB_SHA" =~ ^[0-9a-f]{40}$ && "$EXPECTED_SHA" == "$GITHUB_SHA" ]] || deny "SHA esperado"
case "$GITHUB_EVENT_NAME" in
  push) jq -e --arg sha "$GITHUB_SHA" '.after == $sha and .deleted == false and .forced == false' "$GITHUB_EVENT_PATH" >/dev/null || deny "push não permitido" ;;
  workflow_dispatch) ;;
  *) deny "evento não permitido" ;;
esac
# Em re-runs exija também que o solicitante original continue autorizado.
for actor in "$GITHUB_ACTOR" "${GITHUB_TRIGGERING_ACTOR:-$GITHUB_ACTOR}"; do
  [[ "$actor" =~ ^[a-zA-Z0-9-]+$ ]] || deny "identidade de operador"
  gh api "repos/$repo/collaborators/$actor/permission" | jq -e '.permission == "admin" or .permission == "maintain" or .role_name == "maintain"' >/dev/null || deny "exige mantenedor"
done
gh api "repos/$repo/pulls/1" | jq -e --arg repo "${repo,,}" --arg sha "$GITHUB_SHA" '
  .number == 1 and .state == "open" and .merged == false and
  (.head.repo.full_name | ascii_downcase) == $repo and .head.ref == "feat/ponto-web-fastapi" and .head.sha == $sha and
  (.base.repo.full_name | ascii_downcase) == $repo and .base.ref == "develop"' >/dev/null || deny "a PR #1 aberta já não corresponde à origem, destino ou revisão"
[[ "$(gh api "repos/$repo/git/ref/heads/$branch" --jq .object.sha)" == "$GITHUB_SHA" ]] || deny "ref de homologação avançou"
