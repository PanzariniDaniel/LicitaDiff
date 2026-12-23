"""Cliente HTTP: paginação, 204, repetição e erros definitivos."""

from datetime import date

import httpx
import pytest
from conftest import montar_config

from licitadiff.erros import ErroDefinitivo, ErroTransitorio
from licitadiff.pncp.cliente import ClientePNCP, FalhaTemporaria, ler_retry_after

INICIO, FIM = date(2026, 6, 3), date(2026, 6, 10)


def corpo(numero=1, total=1, registros=None):
    registros = [{"numeroControlePNCP": f"p{numero}"}] if registros is None else registros
    return {
        "data": registros,
        "totalRegistros": total,
        "totalPaginas": total,
        "numeroPagina": numero,
        "paginasRestantes": total - numero,
        "empty": not registros,
    }


class Servidor:
    """Devolve as respostas na ordem dada e guarda as requisições e esperas."""

    def __init__(self, *respostas):
        self.respostas = list(respostas)
        self.requisicoes = []
        self.esperas = []

    def __call__(self, requisicao):
        self.requisicoes.append(requisicao)
        resposta = self.respostas.pop(0)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    def cliente(self, **mudancas):
        return ClientePNCP(
            montar_config(**mudancas), httpx.MockTransport(self), dormir=self.esperas.append
        )


def ok(**kwargs):
    return httpx.Response(200, json=corpo(**kwargs))


def test_percorre_todas_as_paginas_com_os_parametros_da_api():
    servidor = Servidor(ok(numero=1, total=3), ok(numero=2, total=3), ok(numero=3, total=3))
    paginas = list(servidor.cliente().paginas(6, INICIO, FIM))

    assert [p.registros[0]["numeroControlePNCP"] for p in paginas] == ["p1", "p2", "p3"]
    assert [p.ultima for p in paginas] == [False, False, True]
    assert dict(servidor.requisicoes[1].url.params) == {
        "dataInicial": "20260603",
        "dataFinal": "20260610",
        "codigoModalidadeContratacao": "6",
        "uf": "ES",
        "pagina": "2",
        "tamanhoPagina": "50",
    }


def test_204_e_resultado_vazio_e_nao_erro():
    servidor = Servidor(httpx.Response(204))
    (pagina,) = servidor.cliente().paginas(6, INICIO, FIM)
    assert pagina.registros == [] and pagina.ultima
    assert len(servidor.requisicoes) == 1


def test_204_antes_da_ultima_pagina_anunciada_e_erro():
    servidor = Servidor(ok(numero=1, total=3), httpx.Response(204))
    with pytest.raises(ErroTransitorio, match="anunciado 3 páginas"):
        list(servidor.cliente().paginas(6, INICIO, FIM))


def test_429_em_html_respeita_retry_after():
    html = httpx.Response(429, html="<html>Too Many</html>", headers={"Retry-After": "17"})
    servidor = Servidor(html, ok())
    assert servidor.cliente().buscar_pagina(6, INICIO, FIM).registros
    assert servidor.esperas == [17.0]


def test_retry_after_nao_passa_do_teto():
    servidor = Servidor(httpx.Response(429, headers={"Retry-After": "9999"}), ok())
    servidor.cliente().buscar_pagina(6, INICIO, FIM)
    assert servidor.esperas == [30]


@pytest.mark.parametrize(
    "falha",
    [
        httpx.Response(500, text="erro"),
        httpx.Response(503),
        httpx.ReadTimeout("demorou"),
        httpx.ConnectError("sem rede"),
        httpx.Response(200, html="<html>manutenção</html>"),
        httpx.Response(200, json={"mensagem": "outro formato"}),
    ],
    ids=["500", "503", "timeout", "rede", "200-html", "200-fora-do-contrato"],
)
def test_falha_temporaria_e_repetida(falha):
    servidor = Servidor(falha, ok())
    assert servidor.cliente().buscar_pagina(6, INICIO, FIM).registros
    assert len(servidor.requisicoes) == 2


def test_backoff_cresce_e_desiste_apos_o_limite():
    servidor = Servidor(*[httpx.Response(500) for _ in range(4)])
    with pytest.raises(FalhaTemporaria, match="HTTP 500"):
        servidor.cliente(tentativas_http=4).buscar_pagina(6, INICIO, FIM)
    assert len(servidor.requisicoes) == 4
    primeira, segunda, terceira = servidor.esperas
    assert 2 <= primeira <= 3 and 4 <= segunda <= 5 and 8 <= terceira <= 9


@pytest.mark.parametrize("status", [400, 404, 422])
def test_erro_do_cliente_nao_e_repetido(status):
    servidor = Servidor(httpx.Response(status, json={"message": "Data Inicial inválida"}))
    with pytest.raises(ErroDefinitivo, match="Data Inicial inválida"):
        servidor.cliente().buscar_pagina(6, INICIO, FIM)
    assert len(servidor.requisicoes) == 1
    assert servidor.esperas == []


def test_respeita_o_intervalo_entre_chamadas():
    servidor = Servidor(ok(numero=1, total=2), ok(numero=2, total=2))
    list(servidor.cliente(intervalo_segundos=3).paginas(6, INICIO, FIM))
    # A primeira também espera: a task anterior pode ter acabado de chamar a API.
    assert len(servidor.esperas) == 2
    assert all(2.5 < espera <= 3 for espera in servidor.esperas)


def test_retry_after_em_data_ou_invalido():
    assert ler_retry_after("Wed, 01 Jan 2020 00:00:00 GMT") == 0
    assert ler_retry_after("Wed, 01 Jan 2020 00:00:00 -0000") == 0
    assert ler_retry_after("logo") is None
    assert ler_retry_after(None) is None
