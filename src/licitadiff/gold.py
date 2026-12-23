"""Gold: indicadores reconstruídos por completo a partir da Silver."""

import logging

from psycopg import sql

from licitadiff.banco import conectar, ler_sql
from licitadiff.config import Config

log = logging.getLogger(__name__)

TABELAS = ("resumo_orgao", "resumo_modalidade_mes", "economia_homologacao", "prazos_abertos")


def reconstruir(config: Config, tabela: str) -> int:
    """Troca todo o conteúdo da tabela em uma transação e devolve o total de linhas.

    Quem estiver lendo vê a versão anterior completa até a confirmação.
    """
    if tabela not in TABELAS:
        raise ValueError(f"Tabela desconhecida na Gold: {tabela}")
    with conectar(config.db_url) as conexao, conexao.transaction():
        conexao.execute(sql.SQL("DELETE FROM {}").format(sql.Identifier("gold", tabela)))
        linhas = conexao.execute(
            ler_sql(f"gold_{tabela}"), {"instante_referencia": config.instante_referencia}
        ).rowcount
    log.info("gold.%s: %d linhas.", tabela, linhas)
    return linhas
