#!/bin/sh
# Somente inicializacao de volume vazio. Nao e mecanismo de migracao/rotacao.
set -eu
app_password=$(cat /run/secrets/metadata_app_password)
# O gerador produz hexadecimal. Rejeitar caracteres SQL antes da interpolacao.
case "$app_password" in ''|*[!0-9a-f]*) exit 1 ;; esac
[ "${#app_password}" -ge 64 ] || exit 1
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<EOSQL
SET log_statement = 'none';
SET log_min_error_statement = 'panic';
CREATE ROLE metadata_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '$app_password';
REVOKE ALL ON DATABASE agricultura FROM PUBLIC;
GRANT CONNECT ON DATABASE agricultura TO metadata_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA app AUTHORIZATION metadata_admin;
GRANT USAGE ON SCHEMA app TO metadata_app;
CREATE SCHEMA infra_validation AUTHORIZATION metadata_admin;
CREATE TABLE infra_validation.probes (
    run_id uuid PRIMARY KEY,
    object_key text NOT NULL,
    sha256 char(64) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
GRANT USAGE ON SCHEMA infra_validation TO metadata_app;
GRANT SELECT, INSERT ON infra_validation.probes TO metadata_app;
EOSQL
unset app_password
