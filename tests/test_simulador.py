"""Simulador: mesmo contrato da API e cenários com as quantidades combinadas."""

from datetime import date

import dados
import httpx
import pytest
from app import app
from conftest import montar_config
from fastapi.testclient import TestClient

from licitadiff.config import CENARIOS, MODALIDADES_DEMO
from licitadiff.pncp.cliente import ClientePNCP, FalhaTemporaria

http = TestClient(app)
INICIO, FIM = date(2026, 6, 3), date(2026, 6, 11)


def consultar(cenario="dia_1", consulta="atualizacao", **mudancas) -> httpx.Response:
    parametros = {
        "dataInicial": "20260603",
        "dataFinal": "20260611",
        "codigoModalidadeContratacao": 6,
        "uf": "ES",
        "pagina": 1,
        "tamanhoPagina": 50,
        **mudancas,
    }
    return http.get(f"/{cenario}/api/consulta/v1/contratacoes/{consulta}", params=parametros)


def cliente(cenario: str) -> ClientePNCP:
    """Cliente real do pipeline, ligado ao simulador em memória."""

    def encaminhar(requisicao: httpx.Request) -> httpx.Response:
        resposta = http.get(requisicao.url.raw_path.decode())
        return httpx.Response(resposta.status_code, headers=resposta.headers, content=resposta.content)

    return ClientePNCP(
        montar_config(base_url=f"http://simulador/{cenario}/api/consulta"),
        httpx.MockTransport(encaminhar),
        dormir=lambda _: None,
    )


def baixar_tudo(cenario: str) -> dict[str, dict]:
    with cliente(cenario) as api:
        return {
            registro["numeroControlePNCP"]: registro
            for modalidade in MODALIDADES_DEMO
            for pagina in api.paginas(modalidade, INICIO, FIM)
            for registro in pagina.registros
        }


def test_datas_iguais_as_do_pipeline():
    assert dados.DATAS == CENARIOS


def test_paginacao():
    primeira, segunda = consultar().json(), consultar(pagina=2).json()
    assert (primeira["totalRegistros"], primeira["totalPaginas"]) == (60, 2)
    assert (primeira["paginasRestantes"], segunda["paginasRestantes"]) == (1, 0)
    assert (len(primeira["data"]), len(segunda["data"])) == (50, 10)


@pytest.mark.parametrize(
    "mudancas", [{"pagina": 3}, {"codigoModalidadeContratacao": 2}, {"uf": "SP"}]
)
def test_sem_resultados_responde_204_vazio(mudancas):
    resposta = consultar(**mudancas)
    assert resposta.status_code == 204 and resposta.content == b""


@pytest.mark.parametrize(
    ("mudancas", "status"),
    [
        ({"tamanhoPagina": 5}, 400),
        ({"tamanhoPagina": 51}, 400),
        ({"pagina": None}, 400),
        ({"dataInicial": "2026-06-03"}, 422),
        ({"dataInicial": "20260612"}, 422),
    ],
)
def test_parametros_invalidos(mudancas, status):
    assert consultar(**mudancas).status_code == status


def test_consulta_por_publicacao():
    resposta = consultar("dia_2", "publicacao", dataInicial="20260611")
    assert resposta.json()["totalRegistros"] == dados.NOVAS_DIA_2[6]


def test_dia_1_tem_120_e_dia_2_tem_10_novas_15_alteradas_e_1_invalida():
    antes, depois = baixar_tudo("dia_1"), baixar_tudo("dia_2")
    acrescentadas = [depois[chave] for chave in depois.keys() - antes.keys()]
    alteradas = [chave for chave in antes if antes[chave] != depois[chave]]

    assert len(antes) == 120
    assert len([r for r in acrescentadas if r["situacaoCompraId"]]) == 10
    assert len([r for r in acrescentadas if not r["situacaoCompraId"]]) == 1
    assert len(alteradas) == 15
    assert {antes[chave]["modalidadeId"] for chave in alteradas} == {4, 6, 8}


def test_instavel_alterna_falhas_e_entrega_os_dados_do_dia_2():
    respostas = [consultar("instavel") for _ in range(4)]
    assert sorted(r.status_code for r in respostas) == [200, 200, 429, 500]
    (limite,) = [r for r in respostas if r.status_code == 429]
    assert "text/html" in limite.headers["content-type"] and limite.headers["retry-after"] == "1"
    assert baixar_tudo("instavel") == baixar_tudo("dia_2")


def test_fora_do_ar_sempre_falha():
    with cliente("fora_do_ar") as api, pytest.raises(FalhaTemporaria, match="HTTP 503"):
        api.buscar_pagina(6, INICIO, FIM)


def test_dados_identificados_como_sinteticos():
    for registro in dados.gerar("ES")["dia_2"]:
        assert registro["objetoCompra"].startswith("[DADO SINTÉTICO]")
        assert "FICTÍCI" in str(registro["orgaoEntidade"])
