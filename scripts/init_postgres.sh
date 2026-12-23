#!/bin/sh
# Cria os usuários e os três bancos. O PostgreSQL executa este script só quando o volume está vazio.
set -eu

psql -v ON_ERROR_STOP=1 -U postgres \
     -v senha_airflow="$AIRFLOW_DB_PASSWORD" -v senha_licitadiff="$LICITADIFF_DB_PASSWORD" <<'SQL'
CREATE ROLE airflow LOGIN PASSWORD :'senha_airflow';
-- CREATEDB: os testes de integração criam e removem um banco temporário.
CREATE ROLE licitadiff LOGIN CREATEDB PASSWORD :'senha_licitadiff';
CREATE DATABASE airflow OWNER airflow;
CREATE DATABASE licitadiff OWNER licitadiff;
CREATE DATABASE licitadiff_demo OWNER licitadiff;
SQL
