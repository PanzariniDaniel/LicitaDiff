"""Bronze e watermark: idempotência, falha no meio e janelas."""

import dataclasses
from datetime import date

import pytest
from conftest import FonteFalsa, montar_config, registro

from licitadiff import bronze, controle
from licitadiff.banco import preparar
from licitadiff.erros import ErroDefinitivo, ErroTransitorio


def contar(conexao, tabela="bronze.contratacao_raw"):
    return conexao.execute(f"SELECT count(*) FROM {tabela}").fetchone()[0]


def execucao(conexao, run_id):
    return conexao.execute(
        "SELECT status, paginas, lidos, novos, erro FROM controle.execucao_ingestao WHERE run_id = %s",
        (run_id,),
    ).fetchone()


CINCO = [registro(numero=n, atualizada="2026-06-09T10:00:00") for n in "ABCDE"]


def test_repetir_a_ingestao_nao_cria_linhas(config, conexao):
    primeira = bronze.ingerir(config, 6, "run-1", FonteFalsa(CINCO))
    segunda = bronze.ingerir(config, 6, "run-2", FonteFalsa(CINCO))

    assert (primeira["lidos"], primeira["novos"]) == (5, 5)
    assert (segunda["lidos"], segunda["novos"]) == (5, 0)
    assert contar(conexao) == 5
    assert execucao(conexao, "run-2") == ("sucesso", 3, 5, 0, None)


def test_falha_no_meio_nao_avanca_o_watermark_e_o_retry_completa(config, conexao):
    with pytest.raises(ErroTransitorio, match="a fonte caiu"):
        bronze.ingerir(config, 6, "run-1", FonteFalsa(CINCO, falhar_na_pagina=3))

    # O primeiro bloco (3 a 9 de junho) falhou na última página: as duas primeiras ficaram gravadas.
    assert contar(conexao) == 4
    assert controle.ler_watermark(conexao, 6) is None
    assert execucao(conexao, "run-1") == ("falha", 2, 4, 4, "a fonte caiu")

    resultado = bronze.ingerir(config, 6, "run-1", FonteFalsa(CINCO))
    assert controle.ler_watermark(conexao, 6) == date(2026, 6, 10)
    # `novos` soma as duas tentativas da mesma execução.
    assert resultado["novos"] == 5
    assert execucao(conexao, "run-1")[0] == "sucesso"


def test_falha_no_segundo_bloco_preserva_o_primeiro(config, conexao):
    class FalhaNoSegundoBloco(FonteFalsa):
        def paginas(self, modalidade, inicio, fim):
            if self.janelas:
                raise ErroTransitorio("segundo bloco fora do ar")
            yield from super().paginas(modalidade, inicio, fim)

    with pytest.raises(ErroTransitorio):
        bronze.ingerir(config, 6, "run-1", FalhaNoSegundoBloco(CINCO))
    assert controle.ler_watermark(conexao, 6) == date(2026, 6, 9)


def test_falha_ao_gravar_a_ultima_pagina_desfaz_pagina_e_watermark(config, conexao, monkeypatch):
    def quebrar(*_):
        raise RuntimeError("queda entre a gravação e o watermark")

    monkeypatch.setattr(controle, "avancar_watermark", quebrar)
    with pytest.raises(RuntimeError):
        bronze.ingerir(config, 6, "run-1", FonteFalsa(CINCO))
    assert contar(conexao) == 4  # a quinta estava na página desfeita
    assert controle.ler_watermark(conexao, 6) is None


def test_a_b_a_gera_tres_versoes(config, conexao):
    versoes = [
        registro(atualizada="2026-06-08T10:00:00", situacaoCompraId=1),
        registro(atualizada="2026-06-09T10:00:00", situacaoCompraId=4),
        registro(atualizada="2026-06-10T10:00:00", situacaoCompraId=1),
    ]
    for posicao, versao in enumerate(versoes):
        bronze.ingerir(config, 6, f"run-{posicao}", FonteFalsa([versao]))
    assert contar(conexao) == 3


def test_janela_vazia_avanca_o_watermark(config, conexao):
    assert bronze.ingerir(config, 6, "run-1", FonteFalsa([]))["lidos"] == 0
    assert controle.ler_watermark(conexao, 6) == date(2026, 6, 10)


def test_modalidades_tem_watermarks_independentes(config, conexao):
    bronze.ingerir(config, 6, "run-1", FonteFalsa(CINCO))
    assert controle.ler_watermark(conexao, 8) is None


def test_contingencia_por_publicacao_nao_avanca_o_watermark(config, conexao):
    contingencia = dataclasses.replace(config, endpoint="publicacao")
    bronze.ingerir(contingencia, 6, "run-1", FonteFalsa(CINCO))
    assert contar(conexao) == 5
    assert controle.ler_watermark(conexao, 6) is None


def test_registro_sem_chave_tambem_e_idempotente(config, conexao):
    sem_chave = registro(numero=None)
    for run_id in ("run-1", "run-2"):
        bronze.ingerir(config, 6, run_id, FonteFalsa([sem_chave]))
    assert contar(conexao) == 1


def test_hash_ignora_a_ordem_das_chaves_e_o_caractere_nulo():
    um = bronze.json_canonico({"a": 1, "b": {"c": 2, "d": "x\u0000y"}})
    outro = bronze.json_canonico({"b": {"d": "xy", "c": 2}, "a": 1})
    assert bronze.calcular_hash(um) == bronze.calcular_hash(outro)
    # Uma barra literal seguida de u0000 não é um caractere nulo.
    assert bronze.json_canonico({"a": "\\u0000"}) == r'{"a":"\\u0000"}'


def test_grava_texto_com_caractere_nulo(config, conexao):
    bronze.ingerir(config, 6, "run-1", FonteFalsa([registro(objetoCompra="com\u0000nulo")]))
    objeto = conexao.execute("SELECT payload->>'objetoCompra' FROM bronze.contratacao_raw")
    assert objeto.fetchone()[0] == "comnulo"


def test_janelas_e_blocos():
    config = montar_config(carga_inicial_dias=7, sobreposicao_dias=1)
    hoje = date(2026, 6, 10)
    assert controle.calcular_janela(config, None) == (date(2026, 6, 3), hoje)
    assert controle.calcular_janela(config, date(2026, 6, 9)) == (date(2026, 6, 8), hoje)
    # Relógio atrás do watermark, como ao rodar dia_1 depois de dia_2.
    assert controle.calcular_janela(config, date(2026, 6, 20)) == (hoje, hoje)

    assert controle.dividir_em_blocos(date(2026, 6, 1), date(2026, 6, 16)) == [
        (date(2026, 6, 1), date(2026, 6, 7)),
        (date(2026, 6, 8), date(2026, 6, 14)),
        (date(2026, 6, 15), date(2026, 6, 16)),
    ]
    assert controle.dividir_em_blocos(hoje, hoje) == [(hoje, hoje)]


def test_watermark_nunca_recua(config, conexao):
    controle.avancar_watermark(conexao, 6, date(2026, 6, 10))
    controle.avancar_watermark(conexao, 6, date(2026, 6, 1))
    assert controle.ler_watermark(conexao, 6) == date(2026, 6, 10)


def test_recusa_uf_diferente_da_carregada(config, conexao):
    outra_uf = dataclasses.replace(config, uf="SP")
    preparar(outra_uf)  # com o banco vazio, a troca é livre
    bronze.ingerir(config, 6, "run-1", FonteFalsa(CINCO))
    preparar(config)
    with pytest.raises(ErroDefinitivo, match="PNCP_UF=SP, mas o banco já tem dados de ES"):
        preparar(outra_uf)


def test_conferir_execucao(config, conexao):
    bronze.ingerir(config, 6, "run-1", FonteFalsa(CINCO))
    resumo = controle.conferir_execucao(conexao, "run-1", (6,), etapas_concluidas=True)
    assert resumo == {"modalidades": 1, "paginas": 4, "lidos": 5, "novos": 5}

    with pytest.raises(ErroDefinitivo, match="modalidade 8: ingestão não iniciada"):
        controle.conferir_execucao(conexao, "run-1", (6, 8), etapas_concluidas=True)
    with pytest.raises(ErroDefinitivo, match="etapas posteriores"):
        controle.conferir_execucao(conexao, "run-1", (6,), etapas_concluidas=False)

    with pytest.raises(ErroTransitorio):
        bronze.ingerir(config, 6, "run-2", FonteFalsa(CINCO, falhar_na_pagina=1))
    with pytest.raises(ErroDefinitivo, match=r"modalidade 6: falha \(a fonte caiu\)"):
        controle.conferir_execucao(conexao, "run-2", (6,), etapas_concluidas=True)
