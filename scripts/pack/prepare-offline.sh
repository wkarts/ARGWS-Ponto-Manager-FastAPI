#!/usr/bin/env bash
# CI: montar o pacote offline exclusivamente da imagem que já passou pela prova de importação e setup.
set -euo pipefail
dest=${1:?destino}
: "${GITHUB_SHA:?}" "${PR_HEAD_SHA:?}" "${PR_NUMBER:?}"
[[ "$GITHUB_SHA" =~ ^[0-9a-f]{40}$ && "$PR_HEAD_SHA" =~ ^[0-9a-f]{40}$ && "$PR_NUMBER" =~ ^[0-9]+$ ]]
mkdir -p "$dest"
local_image="ponto-manager-homolog:pr-$PR_NUMBER-$GITHUB_SHA"
verified=ponto-web-ci:verified
[[ "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$verified")" == "$GITHUB_SHA" ]]
docker tag "$verified" "$local_image"
docker image save "$local_image" | gzip -1 >"$dest/ponto-linux-amd64.docker.tar.gz"
docker image inspect -f '{{.Id}}' "$verified" > "$dest/IMAGE-ID"
printf '%s\n' "$local_image" > "$dest/IMAGE-TAG"
printf 'PR=%s\nHEAD_PR=%s\nMERGE_TESTADO=%s\n' "$PR_NUMBER" "$PR_HEAD_SHA" "$GITHUB_SHA" > "$dest/REVISAO"
# Reutiliza a mesma stack image-only. Só muda a origem da imagem, com pull proibido.
python3 - "$local_image" "$dest" <<'PY'
from pathlib import Path
import re,sys
tag,dest=sys.argv[1:]
text=Path("compose.image.yaml").read_text()
new,n=re.subn(r'^  image: .*$', '  image: "'+tag+'"\n  pull_policy: never',text,flags=re.M)
assert n==1
Path(dest,"compose.offline.yaml").write_text(new)
PY
cp scripts/pack/load-offline.sh "$dest/"
cp docs/INSTALAR.md "$dest/INSTALAR.md"
cp docs/OFFLINE.md "$dest/LEIA-ME.md"
cp docs/INFRAESTRUTURA.md "$dest/INFRAESTRUTURA.md"
cp scripts/deploy/db-admin.sh "$dest/db-admin.sh"
cp docs/BACKUP-RESTAURACAO.md docs/PONTE-OPERACOES-REP.md "$dest/"
cp compose.objects.yaml "$dest/"
mkdir -p "$dest/scripts/deploy"
cp scripts/deploy/object-transfer.sh "$dest/scripts/deploy/"
(cd "$dest" && sha256sum ponto-linux-amd64.docker.tar.gz IMAGE-ID IMAGE-TAG REVISAO compose.offline.yaml load-offline.sh INSTALAR.md LEIA-ME.md INFRAESTRUTURA.md db-admin.sh BACKUP-RESTAURACAO.md PONTE-OPERACOES-REP.md compose.objects.yaml scripts/deploy/object-transfer.sh >SHA256SUMS)
# Provar também especificamente o caminho load/save e o Compose distribuído, sem subida de serviço.
docker image rm "$local_image" >/dev/null
bash "$dest/load-offline.sh"
docker compose --profile worker -f "$dest/compose.offline.yaml" config --format json | jq -e --arg image "$local_image" '
 [.services[] | .image==$image and .pull_policy=="never" and (has("build")|not)] | all' >/dev/null
