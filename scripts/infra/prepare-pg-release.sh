#!/usr/bin/env bash
# Assemble one PostgreSQL release archive from CI handoff; never pull or publish.
set -euo pipefail
handoff=${1:?}
: "${GITHUB_REF_NAME:?}" "${BUILD_VERSION:?}" "${GITHUB_REPOSITORY:?}" "${GITHUB_SHA:?}"
case "$GITHUB_REF_NAME" in develop) profile=homologacao; env=develop;; main) profile=producao; env=production;; *) exit 2;; esac
repo="ghcr.io/${GITHUB_REPOSITORY,,}"
(cd "$handoff"; sha256sum --check --strict SHA256SUMS)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
pack="$tmp/$profile"
mkdir -p "$pack/images"
printf 'service\tmanifest\timage_id\tlocal\tremote\n' > "$pack/IMAGES.tsv"
cp deploy/postgres/{compose.yaml,init-postgres.sh,init-minio.sh,pgadmin-servers.json,README.md,upstreams.json} "$pack/"
cp scripts/infra/init-stack-secrets.py "$pack/"
cp "deploy/postgres/.env.$env.example" "$pack/.env.example"
touch "$pack/.refs"
for service in web postgres minio pgadmin redis; do
  case "$service" in
    web) archive="$handoff/image.tar"; remote="$repo"; key=PONTO_WEB_IMAGE ;;
    minio) archive="$handoff/objects.tar"; remote="$repo-minio"; key=PONTO_MINIO_IMAGE ;;
    *) archive="$handoff/mirrors/$service.tar"; remote="$repo-$service"; key="PONTO_${service^^}_IMAGE" ;;
  esac
  src="oci-archive:$(realpath "$archive")"
  digest="sha256:$(skopeo inspect --raw "$src" | sha256sum | cut -d' ' -f1)"
  id=$(skopeo inspect --raw "$src" | jq -er '.config.digest|select(test("^sha256:[0-9a-f]{64}$"))')
  [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]
  local="ponto-$service-local:sha-${digest#sha256:}"
  skopeo copy "$src" "docker-archive:$tmp/$service.tar:$local"
  gzip -n -1 <"$tmp/$service.tar" > "$pack/images/$service-linux-amd64.tar.gz"
  rm -- "$tmp/$service.tar"
  printf '%s\t%s\t%s\t%s\t%s\n' "$service" "$digest" "$id" "$local" "$remote@$digest" >> "$pack/IMAGES.tsv"
  printf '%s=%s\n' "$key" "$local" >>"$pack/.refs"
  sed -i "s|^$key=.*|$key=$remote@$digest|" "$pack/.env.example"
  if [[ "$service" == web ]]; then web_digest=$digest; web_id=$id; fi
done
grep -vE '^PONTO_(WEB|POSTGRES|MINIO|PGADMIN|REDIS)_IMAGE=' "$pack/.env.example" > "$pack/.env.offline.example"
cat "$pack/.refs" >> "$pack/.env.offline.example"
printf 'PONTO_PULL_POLICY=never\n' >> "$pack/.env.offline.example"
rm -- "$pack/.refs"
cp scripts/infra/load-stack.sh "$pack/load-offline.sh"
for f in docs/{POSTGRESQL,INFRAESTRUTURA,BACKUP-RESTAURACAO,PONTE-OPERACOES-REP}.md; do
  [[ ! -f "$f" ]] || cp "$f" "$pack/"
done
printf 'COMMIT_TESTADO=%s\nVERSAO_BUILD_OCI=%s\nPERFIL=%s\n' "$GITHUB_SHA" "$BUILD_VERSION" "$profile" > "$pack/REVISAO"
(cd "$pack"; find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum >"$tmp/SHA256SUMS")
mv "$tmp/SHA256SUMS" "$pack/SHA256SUMS"
bash "$pack/load-offline.sh"
docker compose --env-file "$pack/.env.offline.example" -f "$pack/compose.yaml" --profile worker --profile tools --profile redis config --quiet
python3 scripts/pack/release_assets.py package "$handoff/release-assets" "$GITHUB_REF_NAME" "$BUILD_VERSION" "$GITHUB_SHA" "$web_digest" "$web_id" --source "$pack"
python3 scripts/pack/release_assets.py verify "$handoff/release-assets" "$GITHUB_REF_NAME" "$BUILD_VERSION" "$GITHUB_SHA" "$web_digest" "$web_id"
