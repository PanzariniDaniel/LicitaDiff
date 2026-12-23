"""Verificações que bloqueiam a Gold quando a Silver não está confiável."""

import logging

from licitadiff.banco import conectar, ler_sql
from licitadiff.config import Config
from licitadiff.erros import ErroDefinitivo

log = logging.getLogger(__name__)

LIMITE_REJEITADOS_PCT = 5
# Em um lote pequeno, um único registro ruim já passaria do limite percentual.
MINIMO_REJEITADOS = 2


def validar(config: Config, run_id: str) -> dict:
    """Roda todas as verificações e lança um único erro com tudo o que falhou."""
    with conectar(config.db_url) as conexao:
        verificacoes = conexao.execute(ler_sql("qualidade"), {"uf": config.uf}).fetchall()
        # O lote são as versões gravadas por esta execução.
        lote, rejeitados = conexao.execute(
            """
            SELECT count(*), count(r.bronze_id)
            FROM bronze.contratacao_raw b LEFT JOIN silver.rejeitado r ON r.bronze_id = b.id
            WHERE b.run_id = %s
            """,
            (run_id,),
        ).fetchone()

    problemas = [f"{nome}: {violacoes}" for nome, violacoes in verificacoes if violacoes]
    if rejeitados >= MINIMO_REJEITADOS and rejeitados * 100 >= LIMITE_REJEITADOS_PCT * lote:
        problemas.append(
            f"{rejeitados} de {lote} registros do lote rejeitados "
            f"({100 * rejeitados / lote:.1f}%; o limite é menos de {LIMITE_REJEITADOS_PCT}%)"
        )
    if problemas:
        raise ErroDefinitivo("Qualidade reprovada, Gold bloqueada. " + "; ".join(problemas))
    log.info("Qualidade aprovada: %d versões no lote, %d rejeitadas.", lote, rejeitados)
    return {"lote": lote, "rejeitados": rejeitados}
