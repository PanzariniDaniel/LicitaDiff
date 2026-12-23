"""Bronze: grava todas as versões observadas, exatamente como vieram da API."""

import hashlib
import json
import logging
import re
from datetime import date

from psycopg import Connection

from licitadiff import controle
from licitadiff.banco import conectar
from licitadiff.config import MODALIDADES, Config
from licitadiff.erros import ErroTransitorio
from licitadiff.pncp.cliente import ClientePNCP, FalhaTemporaria

log = logging.getLogger(__name__)

# Usada quando o registro vem sem numeroControlePNCP. A Silver o rejeita.
CHAVE_AUSENTE = "(ausente)"

# Um \u0000 escapado no JSON, sem confundir com uma barra literal seguida de "u0000".
CARACTERE_NULO = re.compile(r"(?<!\\)((?:\\\\)*)\\u0000")


def json_canonico(payload: dict) -> str:
    """Mesmo conteúdo, mesmo texto: chaves ordenadas e sem espaços.

    O caractere nulo é removido porque o PostgreSQL não o aceita em jsonb.
    """
    texto = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return CARACTERE_NULO.sub(r"\1", texto)


def calcular_hash(texto_canonico: str) -> str:
    return hashlib.sha256(texto_canonico.encode("utf-8")).hexdigest()


def gravar_pagina(conexao: Connection, run_id: str, modalidade: int, registros: list[dict]) -> int:
    """Grava os registros ainda não vistos e devolve quantos eram novos."""
    novos = 0
    with conexao.cursor() as cursor:
        for registro in registros:
            texto = json_canonico(registro)
            chave = str(registro.get("numeroControlePNCP") or "").strip() or CHAVE_AUSENTE
            cursor.execute(
                """
                INSERT INTO bronze.contratacao_raw
                    (numero_controle_pncp, payload, payload_hash, modalidade_id, run_id)
                VALUES (%s, %s::jsonb, %s, %s, %s)
                ON CONFLICT (numero_controle_pncp, payload_hash) DO NOTHING
                """,
                (chave, texto, calcular_hash(texto), modalidade, run_id),
            )
            novos += cursor.rowcount
    return novos


def verificar_fonte(config: Config, cliente: ClientePNCP | None = None) -> int:
    """Confirma que a API responde e devolve a modalidade que respondeu.

    Basta uma: a falha de uma modalidade isolada é tratada na ingestão.
    """
    hoje, ultimo_erro = config.data_referencia, None
    with cliente or ClientePNCP(config) as api:
        for modalidade in config.modalidades:
            try:
                pagina = api.buscar_pagina(modalidade, hoje, hoje, tamanho=10)
            except FalhaTemporaria as erro:
                log.warning("Modalidade %d não respondeu: %s", modalidade, erro)
                ultimo_erro = erro
                continue
            log.info("Fonte disponível: %d registros hoje.", pagina.total_registros)
            return modalidade
    raise ErroTransitorio(f"A fonte não respondeu em nenhuma modalidade: {ultimo_erro}")


def ingerir(
    config: Config, modalidade: int, run_id: str, cliente: ClientePNCP | None = None
) -> dict:
    """Captura a janela pendente de uma modalidade, bloco a bloco e página a página."""
    paginas = lidos = 0
    with conectar(config.db_url) as conexao, cliente or ClientePNCP(config) as api:
        janela = controle.calcular_janela(config, controle.ler_watermark(conexao, modalidade))
        controle.iniciar_execucao(conexao, run_id, modalidade, *janela)
        log.info("%s: janela de %s a %s.", MODALIDADES[modalidade], *janela)
        try:
            for bloco in controle.dividir_em_blocos(*janela):
                for pagina in api.paginas(modalidade, *bloco):
                    _gravar(conexao, config, run_id, modalidade, bloco[1], pagina)
                    paginas += 1
                    lidos += len(pagina.registros)
        except Exception as erro:
            _registrar_falha(conexao, run_id, modalidade, paginas, lidos, erro)
            raise
        novos = controle.finalizar_execucao(conexao, run_id, modalidade, paginas, lidos)
    log.info("%s: %d lidos, %d versões novas.", MODALIDADES[modalidade], lidos, novos)
    return {"modalidade": modalidade, "paginas": paginas, "lidos": lidos, "novos": novos}


def _gravar(
    conexao: Connection, config: Config, run_id: str, modalidade: int, fim_bloco: date, pagina
) -> None:
    """Grava uma página. Na última do bloco, avança o watermark na mesma transação."""
    with conexao.transaction():
        novos = gravar_pagina(conexao, run_id, modalidade, pagina.registros)
        # /publicacao não traz alterações antigas, então não pode marcar o período como coberto.
        if pagina.ultima and config.endpoint == "atualizacao":
            controle.avancar_watermark(conexao, modalidade, fim_bloco)
    log.info(
        "%s: página %d de %d gravada (%d registros no bloco, %d versões novas na página).",
        MODALIDADES[modalidade],
        pagina.numero,
        max(pagina.total_paginas, 1),
        pagina.total_registros,
        novos,
    )


def _registrar_falha(
    conexao: Connection, run_id: str, modalidade: int, paginas: int, lidos: int, erro: Exception
) -> None:
    """Registra a falha sem esconder o erro original, mesmo que o banco também tenha caído."""
    try:
        controle.finalizar_execucao(conexao, run_id, modalidade, paginas, lidos, str(erro)[:1000])
    except Exception:
        log.exception("Não foi possível registrar a falha da modalidade %d.", modalidade)
