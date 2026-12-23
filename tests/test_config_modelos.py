"""Configuração por ambiente e validação dos registros."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import dados
import pytest
from pydantic import ValidationError

from licitadiff import config
from licitadiff.erros import ErroDefinitivo
from licitadiff.pncp.modelos import Contratacao, descrever_erro

AMBIENTE = {
    "LICITADIFF_DB_URL": "postgresql://real",
    "LICITADIFF_DEMO_DB_URL": "postgresql://demo",
    "SIMULADOR_URL": "http://simulador:8000",
}


@pytest.fixture
def payload():
    return dados.gerar("ES")["dia_1"][0]


def test_config_real_e_demo_usam_bancos_e_fontes_diferentes():
    real, demo = config.carregar(ambiente=AMBIENTE), config.carregar("dia_1", AMBIENTE)
    assert real.db_url == "postgresql://real" and real.data_fixa is None
    assert real.intervalo_segundos >= 3
    assert demo.db_url == "postgresql://demo"
    assert demo.base_url == "http://simulador:8000/dia_1/api/consulta"
    assert demo.data_referencia == date(2026, 6, 10)


@pytest.mark.parametrize("texto", ["", "4,99", "a,b"])
def test_modalidades_invalidas(texto):
    with pytest.raises(ErroDefinitivo, match="PNCP_MODALIDADES"):
        config.ler_modalidades(texto)


def test_modalidades_sem_repeticao():
    assert config.ler_modalidades("6, 4,6") == (6, 4)


def test_cenario_e_endpoint_invalidos():
    with pytest.raises(ErroDefinitivo, match="Cenário"):
        config.carregar("dia_9", AMBIENTE)
    with pytest.raises(ErroDefinitivo, match="PNCP_ENDPOINT"):
        config.carregar(ambiente={**AMBIENTE, "PNCP_ENDPOINT": "outro"})


def test_tipos_fuso_e_textos_normalizados(payload):
    payload |= {
        "objetoCompra": "  Compra\n de   papel ",
        "processo": "   ",
        "valorTotalEstimado": 1234.565,
        "dataAtualizacaoGlobal": "2026-06-10T23:30:00",
    }
    contratacao = Contratacao.de_payload(payload)
    assert contratacao.objeto == "Compra de papel"
    assert contratacao.processo is None
    assert contratacao.valor_estimado == Decimal("1234.57")
    assert contratacao.data_atualizacao == datetime(
        2026, 6, 10, 23, 30, tzinfo=timezone(timedelta(hours=-3))
    )


def test_usa_data_atualizacao_quando_a_global_falta(payload):
    payload |= {"dataAtualizacaoGlobal": None, "dataAtualizacao": "2026-06-09T08:00:00"}
    assert Contratacao.de_payload(payload).data_atualizacao.day == 9


@pytest.mark.parametrize("grafia", ["razaoSocial", "razaosocial"])
def test_aceita_as_duas_grafias_da_razao_social(payload, grafia):
    payload["orgaoEntidade"] = {"cnpj": "1", grafia: "ÓRGÃO"}
    assert Contratacao.de_payload(payload).orgao_razao_social == "ÓRGÃO"


@pytest.mark.parametrize(
    ("campo", "valor", "coluna"),
    [
        ("numeroControlePNCP", None, "numero_controle_pncp"),
        ("valorTotalEstimado", -1, "valor_estimado"),
        ("valorTotalHomologado", "abc", "valor_homologado"),
        ("valorTotalEstimado", 1e17, "valor_estimado"),
        ("dataAtualizacaoGlobal", "ontem", "data_atualizacao"),
        ("situacaoCompraId", None, "situacao_id"),
        ("orgaoEntidade", None, "orgao_cnpj"),
    ],
)
def test_registro_invalido_explica_o_motivo(payload, campo, valor, coluna):
    with pytest.raises(ValidationError) as erro:
        Contratacao.de_payload({**payload, campo: valor})
    assert coluna in descrever_erro(erro.value)
