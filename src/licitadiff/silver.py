"""Silver: versões tipadas, estado atual e mudanças campo a campo."""

import logging

from psycopg import Connection, sql
from pydantic import ValidationError

from licitadiff.banco import conectar, ler_sql
from licitadiff.config import Config
from licitadiff.pncp.modelos import Contratacao, descrever_erro

log = logging.getLogger(__name__)

CHAVES_POR_TRANSACAO = 500
COLUNAS = ("bronze_id", *Contratacao.model_fields, "observada_em")
INSERIR_VERSAO = sql.SQL("INSERT INTO silver.contratacao_versao ({}) VALUES ({})").format(
    sql.SQL(", ").join(map(sql.Identifier, COLUNAS)),
    sql.SQL(", ").join(map(sql.Placeholder, COLUNAS)),
)
INSERIR_REJEITADO = """
    INSERT INTO silver.rejeitado (bronze_id, numero_controle_pncp, motivo, observado_em)
    VALUES (%s, %s, %s, %s)
"""


def transformar(config: Config) -> dict:
    """Recalcula por completo as contratações que têm versões novas na Bronze.

    Cada lote de chaves é uma transação: uma contratação nunca fica pela metade. Se a task cair,
    a próxima tentativa continua das chaves que faltam.
    """
    totais = {"contratacoes": 0, "versoes": 0, "rejeitados": 0, "mudancas": 0}
    with conectar(config.db_url) as conexao:
        while chaves := _chaves_pendentes(conexao):
            with conexao.transaction():
                parcial = recalcular(conexao, chaves)
            for nome, quantidade in parcial.items():
                totais[nome] += quantidade
    log.info(
        "Silver: %(contratacoes)d contratações recalculadas, %(versoes)d versões, "
        "%(mudancas)d mudanças, %(rejeitados)d rejeitados.",
        totais,
    )
    return totais


def _chaves_pendentes(conexao: Connection) -> list[str]:
    linhas = conexao.execute(ler_sql("silver_pendentes"), {"limite": CHAVES_POR_TRANSACAO})
    return [linha[0] for linha in linhas]


def recalcular(conexao: Connection, chaves: list[str]) -> dict:
    """Apaga e recria a Silver das chaves a partir de todas as suas versões na Bronze."""
    parametros = {"chaves": chaves}
    for tabela in ("mudanca", "contratacao", "contratacao_versao", "rejeitado"):
        conexao.execute(
            sql.SQL("DELETE FROM {} WHERE numero_controle_pncp = ANY(%(chaves)s)").format(
                sql.Identifier("silver", tabela)
            ),
            parametros,
        )

    versoes, rejeitados = [], []
    brutos = conexao.execute(
        """
        SELECT id, numero_controle_pncp, payload, ingerido_em
        FROM bronze.contratacao_raw WHERE numero_controle_pncp = ANY(%(chaves)s) ORDER BY id
        """,
        parametros,
    )
    for bronze_id, chave, payload, ingerido_em in brutos:
        try:
            campos = Contratacao.de_payload(payload).model_dump()
        except ValidationError as erro:
            motivo = descrever_erro(erro)
            log.warning("Versão %d de %s rejeitada: %s", bronze_id, chave, motivo)
            rejeitados.append((bronze_id, chave, motivo, ingerido_em))
            continue
        campos |= {"bronze_id": bronze_id, "numero_controle_pncp": chave, "observada_em": ingerido_em}
        versoes.append(campos)

    with conexao.cursor() as cursor:
        cursor.executemany(INSERIR_VERSAO, versoes)
        cursor.executemany(INSERIR_REJEITADO, rejeitados)
        cursor.execute(ler_sql("silver_contratacao"), parametros)
        cursor.execute(ler_sql("silver_mudanca"), parametros)
        mudancas = cursor.rowcount
    return {
        "contratacoes": len(chaves),
        "versoes": len(versoes),
        "rejeitados": len(rejeitados),
        "mudancas": mudancas,
    }
