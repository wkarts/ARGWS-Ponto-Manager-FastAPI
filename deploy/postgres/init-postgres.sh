#!/bin/sh
# Executed only when PostgreSQL initializes a new data directory.
set -eu
export PONTO_APP_PASSWORD
PONTO_APP_PASSWORD=$(cat /run/db-secret/app.password)
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" <<'SQL'
\getenv app_password PONTO_APP_PASSWORD
CREATE ROLE ponto_web LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_password';
REVOKE ALL ON DATABASE ponto FROM PUBLIC;
GRANT CONNECT, TEMP ON DATABASE ponto TO ponto_web;
GRANT USAGE, CREATE ON SCHEMA public TO ponto_web;
SQL
