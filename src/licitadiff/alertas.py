"""Alertas: sinais de acompanhamento sobre mudanças e prazos."""

import logging
from collections import Counter

import httpx

from licitadiff.banco import conectar, ler_sql
from licitadiff.config import Config
from licitadiff.erros import ErroTransitorio

log = logging.getLogger(__name__)
# Em INFO, o httpx registra a URL completa, e a do webhook costuma conter um segredo.
logging.getLogger("httpx").setLevel(logging.WARNING)

LINHAS_NO_RESUMO = 15


def gerar(config: Config) -> int:
    """Aplica as regras e devolve quantos alertas novos surgiram."""
    with conectar(config.db_url) as conexao:
        novos = conexao.execute(
            ler_sql("alertas"),
            {
                "variacao_pct": config.alerta_variacao_valor_pct,
                "prazo_dias": config.alerta_prazo_dias,
            },
        ).rowcount
    log.info("%d alertas novos.", novos)
    return novos


def notificar(config: Config) -> int:
    """Envia um único resumo com os alertas ainda não notificados.

    A marcação vem depois do envio: uma queda entre os dois pode repetir o resumo, mas não omiti-lo.
    """
    with conectar(config.db_url) as conexao:
        pendentes = conexao.execute(
            """
            SELECT id, tipo, numero_controle_pncp, mensagem
            FROM gold.alerta WHERE notificado_em IS NULL ORDER BY id
            """
        ).fetchall()
        if not pendentes:
            log.info("Nenhum alerta pendente de notificação.")
            return 0
        resumo = montar_resumo(config, pendentes)
        if config.alerta_webhook_url:
            _enviar(config.alerta_webhook_url, resumo)
        log.info("%s", resumo)
        conexao.execute(
            "UPDATE gold.alerta SET notificado_em = now() WHERE id = ANY(%s)",
            ([linha[0] for linha in pendentes],),
        )
    return len(pendentes)


def montar_resumo(config: Config, pendentes: list[tuple]) -> str:
    por_tipo = Counter(tipo for _, tipo, _, _ in pendentes)
    origem = "LicitaDiff (DADOS SINTÉTICOS)" if config.data_fixa else "LicitaDiff"
    linhas = [
        f"{origem}: {len(pendentes)} novos sinais para acompanhamento em {config.uf} "
        f"({', '.join(f'{tipo}: {total}' for tipo, total in sorted(por_tipo.items()))})"
    ]
    linhas += [f"- {numero}: {texto}" for _, _, numero, texto in pendentes[:LINHAS_NO_RESUMO]]
    if len(pendentes) > LINHAS_NO_RESUMO:
        linhas.append(f"- e mais {len(pendentes) - LINHAS_NO_RESUMO} em gold.alerta")
    return "\n".join(linhas)


def _enviar(url: str, resumo: str) -> None:
    """Envia ao webhook. O erro não inclui a URL, que pode conter um segredo."""
    try:
        resposta = httpx.post(url, json={"text": resumo}, timeout=15)
    except httpx.HTTPError as erro:
        raise ErroTransitorio(f"Falha ao chamar o webhook: {type(erro).__name__}") from None
    if resposta.is_error:
        raise ErroTransitorio(f"O webhook respondeu HTTP {resposta.status_code}")
