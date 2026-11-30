#!/bin/sh
# Bootstrap a private application identity distinct from the MinIO admin.
set -eu
admin=$(cat /run/minio/root.user)
password=$(cat /run/minio/root.password)
app_user=$(cat /run/ponto/s3.user)
app_password=$(cat /run/ponto/s3.password)
tries=0
until mc alias set -- private http://minio:9000 "$admin" "$password" >/dev/null 2>&1 &&
      mc ready private >/dev/null 2>&1; do
    tries=$((tries+1))
    [ "$tries" -lt 40 ] || { echo "MinIO não inicializou." >&2; exit 1; }
    sleep 2
done
mc mb --ignore-existing private/ponto-arquivos >/dev/null
cat > /tmp/ponto-policy.json <<'JSON'
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["s3:GetBucketLocation","s3:ListBucket"],"Resource":["arn:aws:s3:::ponto-arquivos"]},
 {"Effect":"Allow","Action":["s3:GetObject","s3:PutObject","s3:AbortMultipartUpload"],"Resource":["arn:aws:s3:::ponto-arquivos/*"]}
]}
JSON
mc admin policy create private ponto-arquivos /tmp/ponto-policy.json >/dev/null
# Treat passwords beginning with a hyphen as values, never as options.
# Some CLI errors print the rejected argument; do not write credentials to logs.
if ! mc admin user add -- private "$app_user" "$app_password" >/dev/null 2>&1; then
  echo "Não foi possível criar o usuário de aplicação no MinIO." >&2
  exit 1
fi
if ! mc admin policy attach private ponto-arquivos --user "$app_user" >/tmp/ponto-policy-result 2>&1; then
  grep -qiE 'already associated|no policy association to change' /tmp/ponto-policy-result || {
    echo 'Não foi possível associar a política privada.' >&2; exit 1; }
fi
