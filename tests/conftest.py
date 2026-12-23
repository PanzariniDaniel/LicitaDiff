"""Recursos compartilhados pelos testes."""

import os
from datetime import date

import psycopg
import pytest
from psycopg import conninfo

from licitadiff.config import Config

BANCO_TESTE = "licitadiff_teste"


def montar_config(**mudancas) -> Config:
    """Configuração rápida, sem esperas, usada como base nos testes."""
    base = {
        "db_url": "",
        "base_url": "http://pncp.teste/api/consulta",
        "uf": "ES",
        "modalidades": (6,),
        "intervalo_segundos": 0,
        "tentativas_http": 3,
        "espera_maxima_segundos": 30,
        "data_fixa": date(2026, 6, 10),
    }
    return Config(**{**base, **mudancas})


@pytest.fixture(scope="session")
def url_teste():
    """Cria um banco temporário e o remove no fim. Não toca nos bancos do projeto."""
    url_admin = os.environ["TESTE_DB_ADMIN_URL"]
    with psycopg.connect(url_admin, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {BANCO_TESTE} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {BANCO_TESTE}")
        yield conninfo.make_conninfo(url_admin, dbname=BANCO_TESTE)
        admin.execute(f"DROP DATABASE {BANCO_TESTE} WITH (FORCE)")
