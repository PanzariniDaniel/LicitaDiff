"""Watermark, janelas de captura e registro das execuções."""

from datetime import date, timedelta

from psycopg import Connection

from licitadiff.config import Config
from licitadiff.erros import ErroDefinitivo

DIAS_POR_BLOCO = 7


def ler_watermark(conexao: Connection, modalidade: int) -> date | None:
    linha = conexao.execute(
        "SELECT data_coberta FROM controle.watermark WHERE modalidade_id = %s", (modalidade,)
    ).fetchone()
    return linha[0] if linha else None


def avancar_watermark(conexao: Connection, modalidade: int, data: date) -> None:
    """Avança a data coberta. Chame na mesma transação da última gravação do bloco.

    Nunca recua: reler um período antigo não pode desfazer o que já foi coberto.
    """
    conexao.execute(
        """
        INSERT INTO controle.watermark (modalidade_id, data_coberta) VALUES (%s, %s)
        ON CONFLICT (modalidade_id) DO UPDATE
        SET data_coberta = greatest(watermark.data_coberta, excluded.data_coberta),
            atualizado_em = now()
        """,
        (modalidade, data),
    )


def calcular_janela(config: Config, data_coberta: date | None) -> tuple[date, date]:
    """Início e fim da captura, com sobreposição sobre o que já foi coberto."""
    fim = config.data_referencia
    if data_coberta is None:
        return fim - timedelta(days=config.carga_inicial_dias), fim
    # min: com o relógio atrás do watermark, a janela ainda precisa ser válida.
    return min(data_coberta - timedelta(days=config.sobreposicao_dias), fim), fim


def dividir_em_blocos(inicio: date, fim: date) -> list[tuple[date, date]]:
    """Divide a janela em blocos de até 7 dias, com as duas pontas incluídas."""
    blocos = []
    while inicio <= fim:
        ultimo = min(inicio + timedelta(days=DIAS_POR_BLOCO - 1), fim)
        blocos.append((inicio, ultimo))
        inicio = ultimo + timedelta(days=1)
    return blocos


def iniciar_execucao(
    conexao: Connection, run_id: str, modalidade: int, inicio: date, fim: date
) -> None:
    """Registra o início. Em um retry, a mesma linha é reiniciada."""
    conexao.execute(
        """
        INSERT INTO controle.execucao_ingestao
            (run_id, modalidade_id, janela_inicio, janela_fim, status)
        VALUES (%s, %s, %s, %s, 'em_andamento')
        ON CONFLICT (run_id, modalidade_id) DO UPDATE
        SET janela_inicio = excluded.janela_inicio, janela_fim = excluded.janela_fim,
            status = excluded.status, paginas = 0, lidos = 0, novos = 0, erro = NULL,
            iniciado_em = now(), finalizado_em = NULL
        """,
        (run_id, modalidade, inicio, fim),
    )


def finalizar_execucao(
    conexao: Connection,
    run_id: str,
    modalidade: int,
    paginas: int,
    lidos: int,
    erro: str | None = None,
) -> int:
    """Registra o resultado e devolve o total de versões novas.

    `novos` é contado na Bronze, para incluir o que uma tentativa anterior já gravou.
    """
    (novos,) = conexao.execute(
        """
        UPDATE controle.execucao_ingestao
        SET status = %(status)s, paginas = %(paginas)s, lidos = %(lidos)s, erro = %(erro)s,
            finalizado_em = now(),
            novos = (SELECT count(*) FROM bronze.contratacao_raw
                     WHERE run_id = %(run_id)s AND modalidade_id = %(modalidade)s)
        WHERE run_id = %(run_id)s AND modalidade_id = %(modalidade)s
        RETURNING novos
        """,
        {
            "status": "falha" if erro else "sucesso",
            "paginas": paginas,
            "lidos": lidos,
            "erro": erro,
            "run_id": run_id,
            "modalidade": modalidade,
        },
    ).fetchone()
    return novos


def conferir_execucao(
    conexao: Connection, run_id: str, modalidades: tuple[int, ...], etapas_concluidas: bool
) -> dict:
    """Lança erro se alguma modalidade ou etapa posterior não terminou com sucesso."""
    linhas = conexao.execute(
        """
        SELECT modalidade_id, status, paginas, lidos, novos, erro
        FROM controle.execucao_ingestao WHERE run_id = %s
        """,
        (run_id,),
    ).fetchall()
    por_modalidade = {linha[0]: linha for linha in linhas}
    problemas = []
    for modalidade in modalidades:
        linha = por_modalidade.get(modalidade)
        if linha is None:
            problemas.append(f"modalidade {modalidade}: ingestão não iniciada")
        elif linha[1] != "sucesso":
            problemas.append(f"modalidade {modalidade}: {linha[1]} ({linha[5] or 'sem detalhes'})")
    if not etapas_concluidas:
        problemas.append("as etapas posteriores à ingestão não foram concluídas")
    if problemas:
        raise ErroDefinitivo("Execução incompleta: " + "; ".join(problemas))
    return {
        "modalidades": len(linhas),
        "paginas": sum(linha[2] for linha in linhas),
        "lidos": sum(linha[3] for linha in linhas),
        "novos": sum(linha[4] for linha in linhas),
    }
