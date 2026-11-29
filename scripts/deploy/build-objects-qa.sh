#!/usr/bin/env bash
# CI only: construct a known-source MinIO fixture without downloading an unofficial image
# binary. Includes exact upstream source snapshots and upstream license files.
# Stdout is only its local runner tag.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
umask 077
tmp=$(mktemp -d)
cleanup() { rm -rf -- "$tmp"; }
trap cleanup EXIT
tag="ponto-objects-qa:run-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
server=9e49d5e7a648f00e26f2246f4dc28e6b07f8c84a # official RELEASE.2025-10-15T17-29-55Z
client=7394ce0dd2a80935aded936b09fa12cbb3cb8096 # official RELEASE.2025-08-13T08-35-41Z
export GOTOOLCHAIN=go1.24.8 GOBIN="$tmp/bin" CGO_ENABLED=0 GOSUMDB=sum.golang.org
export GOFLAGS="-trimpath -p=2"
go install "github.com/minio/minio@$server" >&2
go install "github.com/minio/mc@$client" >&2
chmod 755 "$tmp/bin/minio" "$tmp/bin/mc"
mkdir "$tmp/source"
for module in "github.com/minio/minio@$server" "github.com/minio/mc@$client"; do
  name=${module%\@*}; name=${name##*/}
  source_zip=$(go mod download -json "$module" | jq -er .Zip)
  cp "$source_zip" "$tmp/source/$name.zip"
done
printf '%s\n' "MinIO server: $server" "MinIO client: $client" \
  'Build: go1.24.8, CGO_ENABLED=0, Go checksum database, -trimpath.' \
  'The source ZIPs include their upstream license and module lock files.' >"$tmp/source/BUILD-INFO"
cp "$0" "$tmp/source/build-objects.sh"
cat >"$tmp/runner-minio" <<'SH'
#!/bin/sh
set -eu
[ -n "${MINIO_ROOT_USER_FILE:-}" ] && [ -n "${MINIO_ROOT_PASSWORD_FILE:-}" ]
MINIO_ROOT_USER=$(cat "$MINIO_ROOT_USER_FILE")
MINIO_ROOT_PASSWORD=$(cat "$MINIO_ROOT_PASSWORD_FILE")
[ "${#MINIO_ROOT_USER}" -ge 8 ] && [ "${#MINIO_ROOT_PASSWORD}" -ge 32 ]
export MINIO_ROOT_USER MINIO_ROOT_PASSWORD
exec minio "$@"
SH
chmod 755 "$tmp/runner-minio"
cat >"$tmp/Dockerfile" <<'DOCKER'
FROM python:3.12-slim-bookworm
LABEL org.opencontainers.image.title="Ponto MinIO QA (local only)" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later"
COPY bin/minio bin/mc runner-minio /usr/local/bin/
COPY source /usr/share/ponto-objects-source
ENTRYPOINT ["/usr/local/bin/runner-minio"]
DOCKER
docker build --platform linux/amd64 --network none \
  --label "org.opencontainers.image.source=$GITHUB_SERVER_URL/$GITHUB_REPOSITORY" --tag "$tag" "$tmp" >&2
printf '%s\n' "$tag"
