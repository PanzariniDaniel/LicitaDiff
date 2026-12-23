"""Conexão com o PostgreSQL e leitura dos arquivos .sql."""

from functools import cache
from importlib.resources import files

import psycopg

from licitadiff.config import FUSO, Config
from licitadiff.erros import ErroDefinitivo

# Evita que duas execuções criem a estrutura ao mesmo tempo.
TRAVA_ESQUEMA = 7_061_820


def conectar(url: str) -> psycopg.Connection:
    """Abre uma conexão no fuso de Brasília.

    Fica em autocommit: cada bloco `with conexao.transaction()` é uma transação completa.
    """
    return psycopg.connect(
        url, autocommit=True, connect_timeout=10, options=f"-c TimeZone={FUSO.key}"
    )


@cache
def ler_sql(nome: str) -> str:
    """Lê um arquivo de licitadiff/sql."""
    return files("licitadiff").joinpath("sql", f"{nome}.sql").read_text(encoding="utf-8")


def preparar(config: Config) -> None:
    """Cria o que faltar no banco e recusa uma UF diferente da já carregada."""
    with conectar(config.db_url) as conexao:
        with conexao.transaction():
            conexao.execute("SELECT pg_advisory_xact_lock(%s)", (TRAVA_ESQUEMA,))
            conexao.execute(ler_sql("esquema"))
        carregada = conexao.execute(ler_sql("uf_carregada")).fetchone()
    if carregada and carregada[0] != config.uf:
        raise ErroDefinitivo(
            f"PNCP_UF={config.uf}, mas o banco já tem dados de {carregada[0]}. "
            "Volte à UF anterior ou limpe o banco antes de trocar (veja o README)."
        )
