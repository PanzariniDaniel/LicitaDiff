"""Simulador da API de consulta do PNCP, com dados sintéticos e falhas controladas.

O cenário faz parte da URL base: http://simulador:8000/{cenario}/api/consulta
"""

import itertools
import math
import os
from datetime import date, datetime
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response

from dados import DATAS, gerar

UF = os.environ.get("PNCP_UF", "ES").strip().upper()
REGISTROS = gerar(UF)

app = FastAPI(title="Simulador do PNCP (dados sintéticos)")
_chamadas_instavel = itertools.count(1)


@app.exception_handler(RequestValidationError)
def parametros_invalidos(_: Request, erro: RequestValidationError) -> JSONResponse:
    """A API real responde 400 a parâmetros ausentes ou fora dos limites."""
    return _erro(400, "; ".join(f"{e['loc'][-1]}: {e['msg']}" for e in erro.errors()))


def _erro(status: int, mensagem: str) -> JSONResponse:
    return JSONResponse({"status": str(status), "message": mensagem}, status_code=status)


def _ler_data(texto: str) -> date | None:
    if len(texto) != 8:
        return None
    try:
        return datetime.strptime(texto, "%Y%m%d").date()
    except ValueError:
        return None


def _falha_do_cenario(cenario: str) -> Response | None:
    """Falha a devolver agora, se o cenário pedir uma.

    No `instavel`, em cada quatro chamadas a primeira recebe 429 em HTML e a terceira recebe 500.
    Nunca há duas falhas seguidas, então a repetição sempre tem sucesso.
    """
    if cenario == "fora_do_ar":
        return _erro(503, "Serviço indisponível (cenário fora_do_ar)")
    if cenario == "instavel":
        vez = next(_chamadas_instavel) % 4
        if vez == 1:
            pagina = "<html><body><h1>429 Too Many Requests</h1></body></html>"
            return HTMLResponse(pagina, status_code=429, headers={"Retry-After": "1"})
        if vez == 3:
            return _erro(500, "Erro interno (cenário instavel)")
    return None


@app.get("/saude")
def saude() -> dict:
    return {"status": "ok"}


@app.get("/{cenario}/api/consulta/v1/contratacoes/{consulta}")
def contratacoes(
    cenario: str,
    consulta: Literal["atualizacao", "publicacao"],
    dataInicial: str,
    dataFinal: str,
    codigoModalidadeContratacao: int,
    pagina: int,
    tamanhoPagina: int = 50,
    uf: str | None = None,
) -> Response:
    """Mesmo contrato de /v1/contratacoes/atualizacao e /v1/contratacoes/publicacao."""
    if cenario not in DATAS:
        return _erro(404, f"Cenário desconhecido: {cenario}")
    falha = _falha_do_cenario(cenario)
    if falha is not None:
        return falha
    if not 10 <= tamanhoPagina <= 50 or pagina < 1:
        return _erro(400, "Tamanho de página inválido")
    inicio, fim = _ler_data(dataInicial), _ler_data(dataFinal)
    if inicio is None or fim is None:
        return _erro(422, "Data inválida, deve estar no formato yyyyMMdd.")
    if inicio > fim:
        return _erro(422, "Data Inicial deve ser anterior ou igual à Data Final")

    campo = "dataAtualizacaoGlobal" if consulta == "atualizacao" else "dataPublicacaoPncp"
    encontrados = [
        registro
        for registro in REGISTROS[cenario]
        if registro["modalidadeId"] == codigoModalidadeContratacao
        and (uf is None or registro["unidadeOrgao"]["ufSigla"] == uf)
        and inicio <= datetime.fromisoformat(registro[campo]).date() <= fim
    ]
    total_paginas = math.ceil(len(encontrados) / tamanhoPagina)
    if pagina > total_paginas:
        return Response(status_code=204)
    return JSONResponse(
        {
            "data": encontrados[(pagina - 1) * tamanhoPagina : pagina * tamanhoPagina],
            "totalRegistros": len(encontrados),
            "totalPaginas": total_paginas,
            "numeroPagina": pagina,
            "paginasRestantes": total_paginas - pagina,
            "empty": False,
        }
    )
