"""Silver e qualidade: mudanças, ordem de chegada, reconstrução e bloqueios."""

import itertools
from datetime import timedelta
from decimal import Decimal

import pytest
from conftest import registro

from licitadiff import bronze, qualidade, silver
from licitadiff.erros import ErroDefinitivo

V1 = registro(atualizada="2026-06-05T10:00:00")
V2 = registro(
    atualizada="2026-06-06T10:00:00",
    situacaoCompraId=4,
    situacaoCompraNome="Suspensa",
    valorTotalEstimado=1500.0,
)
V3 = registro(
    atualizada="2026-06-07T10:00:00",
    valorTotalEstimado=1500.0,
    dataEncerramentoProposta="2026-07-10T14:00:00",
)
# Só a data de atualização mudou em relação a V3.
V4 = V3 | {"dataAtualizacaoGlobal": "2026-06-08T10:00:00"}

MUDANCAS = [
    ("2026-06-06", "situacao", "Divulgada no PNCP", "Suspensa"),
    ("2026-06-06", "valor_estimado", "1000.00", "1500.00"),
    ("2026-06-07", "data_encerramento", "2026-06-30T14:00:00-03:00", "2026-07-10T14:00:00-03:00"),
    ("2026-06-07", "situacao", "Suspensa", "Divulgada no PNCP"),
]


def carregar(conexao, *payloads, run_id="run-1"):
    with conexao.transaction():
        bronze.gravar_pagina(conexao, run_id, 6, list(payloads))


def mudancas(conexao):
    return conexao.execute(
        """
        SELECT alterado_em::date::text, campo, valor_anterior, valor_novo
        FROM silver.mudanca ORDER BY alterado_em, campo
        """
    ).fetchall()


def retrato(conexao):
    """Todo o conteúdo da Silver, para comparar reconstruções."""
    return {
        tabela: conexao.execute(f"SELECT * FROM silver.{tabela} ORDER BY 1, 2").fetchall()
        for tabela in ("contratacao_versao", "contratacao", "mudanca", "rejeitado")
    }


def test_mudancas_campo_a_campo(config, conexao):
    carregar(conexao, V1, V2, V3, V4)
    totais = silver.transformar(config)

    assert totais == {"contratacoes": 1, "versoes": 4, "rejeitados": 0, "mudancas": 4}
    assert mudancas(conexao) == MUDANCAS


@pytest.mark.parametrize("ordem", list(itertools.permutations([V1, V2, V3])))
def test_ordem_de_chegada_nao_altera_o_resultado(config, conexao, ordem):
    # Transforma a cada chegada, como em execuções separadas.
    for posicao, versao in enumerate(ordem):
        carregar(conexao, versao, run_id=f"run-{posicao}")
        silver.transformar(config)

    assert mudancas(conexao) == MUDANCAS
    atual = conexao.execute(
        "SELECT situacao_id, valor_estimado, data_encerramento FROM silver.contratacao"
    ).fetchall()
    assert [(s, v, d.isoformat()) for s, v, d in atual] == [
        (1, Decimal("1500.00"), "2026-07-10T14:00:00-03:00")
    ]


def test_apagar_e_reconstruir_produz_dados_identicos(config, conexao):
    invalida = registro(numero="C", valorTotalEstimado=-1)
    carregar(conexao, V3, V1, registro(numero="B"), invalida, V2)
    silver.transformar(config)
    antes = retrato(conexao)

    conexao.execute(
        "TRUNCATE silver.mudanca, silver.contratacao, silver.contratacao_versao, silver.rejeitado"
    )
    silver.transformar(config)

    assert retrato(conexao) == antes
    assert all(antes.values())


def test_sem_versoes_novas_nada_e_recalculado(config, conexao):
    carregar(conexao, V1, V2)
    silver.transformar(config)
    antes = retrato(conexao)
    assert silver.transformar(config)["contratacoes"] == 0
    assert retrato(conexao) == antes


def test_processa_mais_chaves_do_que_cabem_em_uma_transacao(config, conexao, monkeypatch):
    monkeypatch.setattr(silver, "CHAVES_POR_TRANSACAO", 2)
    carregar(conexao, *[registro(numero=n) for n in "ABCDE"])
    assert silver.transformar(config)["contratacoes"] == 5


def test_registro_invalido_nao_derruba_o_lote(config, conexao):
    carregar(conexao, V1, registro(numero="B", situacaoCompraId=None), registro(numero=None))
    totais = silver.transformar(config)
    assert (totais["versoes"], totais["rejeitados"]) == (1, 2)
    rejeitados = conexao.execute(
        "SELECT numero_controle_pncp, motivo FROM silver.rejeitado ORDER BY 1"
    ).fetchall()
    assert [chave for chave, _ in rejeitados] == ["(ausente)", "B"]
    assert "numero_controle_pncp" in rejeitados[0][1] and "situacao_id" in rejeitados[1][1]


def test_versao_invalida_nao_apaga_o_estado_anterior(config, conexao):
    carregar(conexao, V1)
    silver.transformar(config)
    carregar(conexao, V2 | {"valorTotalEstimado": -5})
    silver.transformar(config)
    assert conexao.execute("SELECT situacao_id FROM silver.contratacao").fetchall() == [(1,)]
    assert mudancas(conexao) == []


def test_mudanca_de_nome_sem_mudar_o_codigo_e_ignorada(config, conexao):
    carregar(conexao, V1, V1 | {"dataAtualizacaoGlobal": "2026-06-06T10:00:00", "modalidadeNome": "Pregão"})
    silver.transformar(config)
    assert mudancas(conexao) == []


def test_campo_preenchido_ou_apagado_e_mudanca(config, conexao):
    vazio = V1 | {"valorTotalEstimado": None, "dataAtualizacaoGlobal": "2026-06-06T10:00:00"}
    carregar(conexao, V1, vazio, V1 | {"dataAtualizacaoGlobal": "2026-06-07T10:00:00"})
    silver.transformar(config)
    assert [linha[1:] for linha in mudancas(conexao)] == [
        ("valor_estimado", "1000.00", None),
        ("valor_estimado", None, "1000.00"),
    ]


def test_data_da_silver_tem_fuso(config, conexao):
    carregar(conexao, V1)
    silver.transformar(config)
    (data,) = conexao.execute("SELECT data_atualizacao FROM silver.contratacao").fetchone()
    assert data.utcoffset() == timedelta(hours=-3) and data.hour == 10


def test_qualidade_aprova_lote_bom_e_lote_vazio(config, conexao):
    carregar(conexao, V1)
    silver.transformar(config)
    assert qualidade.validar(config, "run-1") == {"lote": 1, "rejeitados": 0}
    assert qualidade.validar(config, "run-sem-novidades") == {"lote": 0, "rejeitados": 0}


@pytest.mark.parametrize(("bons", "aprovado"), [(38, False), (39, True)])
def test_qualidade_limita_os_rejeitados_a_menos_de_5_por_cento(config, conexao, bons, aprovado):
    # 2 em 40 são exatamente 5% e reprovam; 2 em 41 passam.
    carregar(conexao, *[registro(numero=f"ruim{i}", valorTotalEstimado=-1) for i in range(2)])
    carregar(conexao, *[registro(numero=f"n{i}") for i in range(bons)])
    silver.transformar(config)
    if aprovado:
        assert qualidade.validar(config, "run-1")["rejeitados"] == 2
    else:
        with pytest.raises(ErroDefinitivo, match=r"2 de 40 registros do lote rejeitados \(5.0%"):
            qualidade.validar(config, "run-1")


def test_um_unico_rejeitado_em_lote_pequeno_nao_bloqueia_a_gold(config, conexao):
    carregar(conexao, registro(numero="ruim", valorTotalEstimado=-1))
    silver.transformar(config)
    assert qualidade.validar(config, "run-1") == {"lote": 1, "rejeitados": 1}


def test_qualidade_bloqueia_uf_e_valor_errados(config, conexao):
    carregar(conexao, V1, registro(numero="B", unidadeOrgao={"ufSigla": "SP"}))
    silver.transformar(config)
    conexao.execute("UPDATE silver.contratacao SET valor_estimado = -1 WHERE numero_controle_pncp = 'A'")
    with pytest.raises(ErroDefinitivo) as erro:
        qualidade.validar(config, "run-1")
    assert "valor negativo em silver.contratacao: 1" in str(erro.value)
    assert "UF diferente da configurada (ES): 1" in str(erro.value)
