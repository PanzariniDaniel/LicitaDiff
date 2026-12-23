"""Recursos compartilhados pelos testes."""

import os
from datetime import date

import psycopg
import pytest
from psycopg import conninfo

from licitadiff.banco import conectar, preparar
from licitadiff.config import Config
from licitadiff.erros import ErroTransitorio
from licitadiff.pncp.cliente import Pagina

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


@pytest.fixture(scope="session")
def esquema(url_teste):
    """Aplica a estrutura duas vezes, para garantir que repetir não causa erro."""
    config = montar_config(db_url=url_teste)
    preparar(config)
    preparar(config)
    return config


@pytest.fixture
def config(esquema):
    """Configuração ligada ao banco de teste, com todas as tabelas vazias."""
    with conectar(esquema.db_url) as conexao:
        tabelas = conexao.execute(
            """
            SELECT string_agg(format('%I.%I', schemaname, tablename), ', ') FROM pg_tables
            WHERE schemaname IN ('controle', 'bronze', 'silver', 'gold')
            """
        ).fetchone()[0]
        conexao.execute(f"TRUNCATE {tabelas} RESTART IDENTITY")
    return esquema


@pytest.fixture
def conexao(config):
    with conectar(config.db_url) as aberta:
        yield aberta


class FonteFalsa:
    """Substitui o ClientePNCP: devolve páginas prontas e pode falhar em uma delas."""

    def __init__(self, registros, por_pagina=2, falhar_na_pagina=None):
        self.registros = registros
        self.por_pagina = por_pagina
        self.falhar_na_pagina = falhar_na_pagina
        self.janelas = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def paginas(self, modalidade, inicio, fim):
        self.janelas.append((inicio, fim))
        do_bloco = [
            r
            for r in self.registros
            if inicio <= date.fromisoformat(r["dataAtualizacaoGlobal"][:10]) <= fim
        ]
        total = -(-len(do_bloco) // self.por_pagina)
        if total == 0:
            yield Pagina(1, 0, 0, [])
        for numero in range(1, total + 1):
            if numero == self.falhar_na_pagina:
                raise ErroTransitorio("a fonte caiu")
            comeco = (numero - 1) * self.por_pagina
            yield Pagina(numero, total, len(do_bloco), do_bloco[comeco : comeco + self.por_pagina])


def registro(numero="A", atualizada="2026-06-09T10:00:00", **mudancas):
    """Payload válido e mínimo, com as mudanças pedidas."""
    return {
        "numeroControlePNCP": numero,
        "anoCompra": 2026,
        "sequencialCompra": 1,
        "modalidadeId": 6,
        "modalidadeNome": "Pregão - Eletrônico",
        "situacaoCompraId": 1,
        "situacaoCompraNome": "Divulgada no PNCP",
        "objetoCompra": "Compra de teste",
        "srp": False,
        "valorTotalEstimado": 1000.0,
        "valorTotalHomologado": None,
        "dataAberturaProposta": "2026-06-10T09:00:00",
        "dataEncerramentoProposta": "2026-06-30T14:00:00",
        "dataPublicacaoPncp": "2026-06-05T08:00:00",
        "dataAtualizacaoGlobal": atualizada,
        "orgaoEntidade": {"cnpj": "1", "razaoSocial": "ÓRGÃO DE TESTE"},
        "unidadeOrgao": {"ufSigla": "ES", "municipioNome": "Teste"},
        **mudancas,
    }
