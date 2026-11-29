#!/usr/bin/env bash
# Build in CI before use by Compose; this script never writes to GHCR.
set -euo pipefail
ret=${1:?}
mkdir -p "$ret/mirrors"
for service in postgres pgadmin redis; do
  ref=$(jq -er --arg service "$service" '.[$service] | select(test("@sha256:[a-f0-9]{64}$"))' deploy/postgres/upstreams.json)
  docker buildx build --load --platform linux/amd64 --network none --provenance=false \
   --build-arg "UPSTREAM_IMAGE=$ref" --build-arg "PONTO_UPSTREAM=$ref" \
   --build-arg "PONTO_IMAGE_SOURCE=$GITHUB_SERVER_URL/$GITHUB_REPOSITORY" \
   -f scripts/infra/mirror.Dockerfile -t "ponto-infra-ci:$service" .
  skopeo copy --format oci "docker-daemon:ponto-infra-ci:$service" "oci-archive:$ret/mirrors/$service.tar:$service"
  (cd "$ret"; sha256sum "mirrors/$service.tar" >>SHA256SUMS)
done
