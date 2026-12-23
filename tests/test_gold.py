"""Gold e alertas, conferidos contra um conjunto pequeno calculado à mão."""

import dataclasses
from datetime import date, datetime, timedelta
from decimal import Decimal as D

import httpx
import pytest
from conftest import registro

from licitadiff import alertas, bronze, gold, silver
from licitadiff.config import FUSO
from licitadiff.erros import ErroTransitorio

ALFA = {"cnpj": "1", "razaoSocial": "ALFA"}
BETA = {"cnpj": "2", "razaoSocial": "BETA"}
DISPENSA = {"modalidadeId": 8, "modalidadeNome": "Dispensa"}

# Data de referência do conjunto: 10/06/2026.
CONJUNTO = [
    # A: órgão Alfa, pregão, 1000 → 1300 (+30%), encerramento 30/06 → 12/06.
    registro("A", "2026-06-05T10:00:00", orgaoEntidade=ALFA),
    registro(
        "A",
        "2026-06-06T10:00:00",
        orgaoEntidade=ALFA,
        valorTotalEstimado=1300.0,
        dataEncerramentoProposta="2026-06-12T14:00:00",
    ),
    # B: órgão Alfa, dispensa, 200 estimado e 150 homologado (25%), encerra no dia de referência.
    registro(
        "B",
        orgaoEntidade=ALFA,
        valorTotalEstimado=200.0,
        valorTotalHomologado=150.0,
        dataEncerramentoProposta="2026-06-10T08:00:00",
        **DISPENSA,
    ),
    # C: órgão Beta, pregão, valor não informado (zero), suspensa.
    registro("C", "2026-06-05T10:00:00", orgaoEntidade=BETA, valorTotalEstimado=0.0),
    registro(
        "C",
        "2026-06-07T10:00:00",
        orgaoEntidade=BETA,
        valorTotalEstimado=0.0,
        valorTotalHomologado=90.0,
        situacaoCompraId=4,
        situacaoCompraNome="Suspensa",
    ),
    # D: órgão Beta, publicada em maio, já encerrada, sem valor estimado.
    registro(
        "D",
        orgaoEntidade=BETA,
        valorTotalEstimado=None,
        dataPublicacaoPncp="2026-05-31T23:30:00",
        dataEncerramentoProposta="2026-06-09T23:59:00",
    ),
]


def processar(config, conexao, *payloads, run_id="run-1"):
    with conexao.transaction():
        bronze.gravar_pagina(conexao, run_id, 6, list(payloads))
    silver.transformar(config)
    for tabela in gold.TABELAS:
        gold.reconstruir(config, tabela)
    return alertas.gerar(config)


def consultar(conexao, consulta):
    return conexao.execute(consulta).fetchall()


def test_resumo_orgao(config, conexao):
    processar(config, conexao, *CONJUNTO)
    assert consultar(conexao, "SELECT * FROM gold.resumo_orgao ORDER BY 1") == [
        ("1", "ALFA", 2, D("1500.00"), D("150.00"), 2),
        ("2", "BETA", 2, D("0.00"), D("90.00"), 2),
    ]


def test_resumo_modalidade_mes(config, conexao):
    processar(config, conexao, *CONJUNTO)
    assert consultar(
        conexao,
        """
        SELECT mes, modalidade_id, quantidade, valor_estimado,
               participacao_quantidade_pct, participacao_valor_pct
        FROM gold.resumo_modalidade_mes ORDER BY 1, 2
        """,
    ) == [
        # 31/05 às 23h30 em Brasília já é junho em UTC, mas pertence a maio.
        (date(2026, 5, 1), 6, 1, D("0.00"), D("100.00"), None),
        (date(2026, 6, 1), 6, 2, D("1300.00"), D("66.67"), D("86.67")),
        (date(2026, 6, 1), 8, 1, D("200.00"), D("33.33"), D("13.33")),
    ]


def test_economia_ignora_valores_nao_informados(config, conexao):
    processar(config, conexao, *CONJUNTO)
    assert consultar(
        conexao, "SELECT numero_controle_pncp, diferenca, diferenca_pct FROM gold.economia_homologacao"
    ) == [("B", D("50.00"), D("25.00"))]


def test_prazos_abertos(config, conexao):
    processar(config, conexao, *CONJUNTO)
    # C está suspensa e D já encerrou. B encerra no próprio dia de referência.
    assert consultar(
        conexao, "SELECT numero_controle_pncp, dias_restantes FROM gold.prazos_abertos ORDER BY 1"
    ) == [("A", 2), ("B", 0)]


def test_com_dados_reais_prazo_vencido_ha_uma_hora_nao_esta_aberto(config, conexao):
    agora = datetime.now(FUSO)
    vencido, aberto = (
        registro(chave, dataEncerramentoProposta=f"{agora + diferenca:%Y-%m-%dT%H:%M:%S}")
        for chave, diferenca in (("A", timedelta(hours=-1)), ("B", timedelta(hours=1)))
    )
    assert processar(dataclasses.replace(config, data_fixa=None), conexao, vencido, aberto) == 1
    for tabela in ("gold.prazos_abertos", "gold.alerta"):
        assert consultar(conexao, f"SELECT numero_controle_pncp FROM {tabela}") == [("B",)]


def test_alertas_e_mensagens(config, conexao):
    assert processar(config, conexao, *CONJUNTO) == 5
    assert consultar(
        conexao, "SELECT tipo, numero_controle_pncp, mensagem FROM gold.alerta ORDER BY 1, 2"
    ) == [
        ("encerramento", "A", "Encerramento das propostas mudou de 30/06/2026 14:00 para 12/06/2026 14:00."),
        ("prazo", "A", "Prazo das propostas encerra em 12/06/2026 14:00."),
        ("prazo", "B", "Prazo das propostas encerra em 10/06/2026 08:00."),
        ("situacao", "C", 'Situação mudou de "Divulgada no PNCP" para "Suspensa".'),
        ("valor", "A", "Valor estimado mudou de R$ 1.000,00 para R$ 1.300,00 (+30,0%)."),
    ]


def test_repetir_ou_reconstruir_nao_duplica_alertas(config, conexao):
    processar(config, conexao, *CONJUNTO)
    assert processar(config, conexao, *CONJUNTO, run_id="run-2") == 0

    conexao.execute(
        "TRUNCATE silver.mudanca, silver.contratacao, silver.contratacao_versao, silver.rejeitado"
    )
    assert processar(config, conexao) == 0
    assert consultar(conexao, "SELECT count(*) FROM gold.alerta") == [(5,)]


@pytest.mark.parametrize(
    ("novo", "gera"), [(1200.0, False), (1200.01, True), (800.0, False), (799.99, True), (0.0, False)]
)
def test_limite_da_variacao_de_valor(config, conexao, novo, gera):
    alterado = registro("A", "2026-06-10T10:00:00", valorTotalEstimado=novo)
    assert processar(config, conexao, registro("A"), alterado) == int(gera)


@pytest.mark.parametrize(
    ("anterior", "novo", "mensagem"),
    [
        (None, "2026-06-30T14:00:00", None),
        ("2026-06-30T14:00:00", None, "mudou de 30/06/2026 14:00 para não informado."),
    ],
)
def test_encerramento_preenchido_ou_removido(config, conexao, anterior, novo, mensagem):
    processar(
        config,
        conexao,
        registro("A", dataEncerramentoProposta=anterior),
        registro("A", "2026-06-10T10:00:00", dataEncerramentoProposta=novo),
    )
    mensagens = [linha[0] for linha in consultar(conexao, "SELECT mensagem FROM gold.alerta")]
    assert len(mensagens) == (1 if mensagem else 0)
    assert all(texto.endswith(mensagem) for texto in mensagens)


def test_novo_encerramento_proximo_gera_novo_alerta_de_prazo(config, conexao):
    processar(config, conexao, registro("A", dataEncerramentoProposta="2026-06-11T14:00:00"))
    adiada = registro("A", "2026-06-10T10:00:00", dataEncerramentoProposta="2026-06-13T14:00:00")
    # Um pela alteração do encerramento e outro pelo novo prazo.
    assert processar(config, conexao, adiada, run_id="run-2") == 2


def test_notifica_cada_alerta_uma_unica_vez(config, conexao, caplog):
    processar(config, conexao, *CONJUNTO)
    with caplog.at_level("INFO"):
        assert alertas.notificar(config) == 5
    assert "DADOS SINTÉTICOS" in caplog.text
    assert "5 novos sinais" in caplog.text and "prazo: 2" in caplog.text
    assert alertas.notificar(config) == 0


def test_webhook_recebe_um_unico_resumo(config, conexao, monkeypatch):
    enviados = []

    def postar(url, json, timeout):
        enviados.append((url, json["text"]))
        return httpx.Response(200)

    monkeypatch.setattr(httpx, "post", postar)
    processar(config, conexao, *CONJUNTO)
    com_webhook = dataclasses.replace(config, alerta_webhook_url="https://exemplo.teste/segredo")
    assert alertas.notificar(com_webhook) == 5
    ((url, texto),) = enviados
    assert url == "https://exemplo.teste/segredo" and texto.count("\n- ") == 5


@pytest.mark.parametrize("falha", [httpx.Response(500), httpx.ConnectError("https://x/segredo")])
def test_falha_do_webhook_mantem_alertas_pendentes_e_nao_expoe_a_url(
    config, conexao, monkeypatch, falha
):
    def postar(*_, **__):
        if isinstance(falha, Exception):
            raise falha
        return falha

    monkeypatch.setattr(httpx, "post", postar)
    processar(config, conexao, *CONJUNTO)
    com_webhook = dataclasses.replace(config, alerta_webhook_url="https://exemplo.teste/segredo")
    with pytest.raises(ErroTransitorio) as erro:
        alertas.notificar(com_webhook)
    assert "segredo" not in str(erro.value)
    assert consultar(conexao, "SELECT count(*) FROM gold.alerta WHERE notificado_em IS NULL") == [(5,)]


def test_resumo_longo_e_cortado(config):
    pendentes = [(i, "prazo", f"n{i}", "Mensagem.") for i in range(40)]
    resumo = alertas.montar_resumo(config, pendentes)
    assert resumo.count("\n") == alertas.LINHAS_NO_RESUMO + 1
    assert resumo.endswith("e mais 25 em gold.alerta")


def test_tabela_desconhecida(config):
    with pytest.raises(ValueError):
        gold.reconstruir(config, "alerta; DROP TABLE x")
