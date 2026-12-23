"""Dados sintéticos do simulador.

Órgãos, municípios, objetos e números são fictícios. A geração é determinística: a mesma UF
sempre produz os mesmos registros, para que as contagens da demonstração não variem.
"""

import copy
import random
from datetime import date, datetime, time, timedelta

# As mesmas datas estão em src/licitadiff/config.py, e um teste garante que continuam iguais.
DATAS = {
    "dia_1": date(2026, 6, 10),
    "dia_2": date(2026, 6, 11),
    "instavel": date(2026, 6, 11),
    "fora_do_ar": date(2026, 6, 12),
}

SITUACOES = {1: "Divulgada no PNCP", 2: "Revogada", 3: "Anulada", 4: "Suspensa"}
MODALIDADES = {
    4: "Concorrência - Eletrônica",
    6: "Pregão - Eletrônico",
    8: "Dispensa",
    9: "Inexigibilidade",
}
# 120 contratações. O pregão passa de 50 para exercitar a paginação.
CARGA_INICIAL = {4: 18, 6: 60, 8: 30, 9: 12}
NOVAS_DIA_2 = {4: 2, 6: 4, 8: 3, 9: 1}

ORGAOS = [
    ("00000000000101", "PREFEITURA FICTÍCIA DE VILA EXEMPLO", "Vila Exemplo", "M", "E"),
    ("00000000000202", "PREFEITURA FICTÍCIA DE PORTO MODELO", "Porto Modelo", "M", "E"),
    ("00000000000303", "CÂMARA FICTÍCIA DE SERRA IMAGINÁRIA", "Serra Imaginária", "M", "L"),
    ("00000000000404", "SECRETARIA FICTÍCIA DE SAÚDE", "Capital Exemplo", "E", "E"),
    ("00000000000505", "UNIVERSIDADE FICTÍCIA DO LITORAL", "Praia Modelo", "F", "E"),
    ("00000000000606", "AUTARQUIA FICTÍCIA DE SANEAMENTO", "Lagoa Fictícia", "M", "N"),
]
OBJETOS = [
    "Aquisição de material de escritório",
    "Contratação de serviço de limpeza predial",
    "Reforma de unidade escolar",
    "Aquisição de medicamentos básicos",
    "Locação de veículos",
    "Manutenção de equipamentos de informática",
    "Fornecimento de merenda escolar",
    "Pavimentação de via urbana",
]


def _texto(momento: datetime) -> str:
    """Mesmo formato da API: sem fuso."""
    return momento.strftime("%Y-%m-%dT%H:%M:%S")


def _contratacao(sorteio: random.Random, uf: str, modalidade: int, sequencial: int, dia: date) -> dict:
    """Uma contratação publicada no dia informado."""
    cnpj, razao_social, municipio, esfera, poder = ORGAOS[sequencial % len(ORGAOS)]
    publicada = datetime.combine(dia, time(8)) + timedelta(minutes=sorteio.randrange(600))
    aberta = datetime.combine(dia + timedelta(days=1), time(9))
    encerra = datetime.combine(dia + timedelta(days=sorteio.randrange(12, 30)), time(14))
    tem_proposta = modalidade != 9
    return {
        "numeroControlePNCP": f"{cnpj}-1-{sequencial:06d}/2026",
        "anoCompra": 2026,
        "sequencialCompra": sequencial,
        "numeroCompra": f"{sequencial}/2026",
        "processo": f"FICTÍCIO-{sequencial:04d}/2026",
        "modalidadeId": modalidade,
        "modalidadeNome": MODALIDADES[modalidade],
        "situacaoCompraId": 1,
        "situacaoCompraNome": SITUACOES[1],
        "objetoCompra": f"[DADO SINTÉTICO] {OBJETOS[sequencial % len(OBJETOS)]}, lote {sequencial}",
        "srp": modalidade == 6 and sequencial % 2 == 0,
        "valorTotalEstimado": round(sorteio.uniform(5_000, 900_000), 2),
        "valorTotalHomologado": None,
        "dataAberturaProposta": _texto(aberta) if tem_proposta else None,
        "dataEncerramentoProposta": _texto(encerra) if tem_proposta else None,
        "dataPublicacaoPncp": _texto(publicada),
        "dataInclusao": _texto(publicada),
        "dataAtualizacao": _texto(publicada),
        "dataAtualizacaoGlobal": _texto(publicada),
        "orgaoEntidade": {
            "cnpj": cnpj,
            # A documentação da API usa as duas grafias.
            ("razaosocial" if cnpj.endswith("606") else "razaoSocial"): razao_social,
            "esferaId": esfera,
            "poderId": poder,
        },
        "unidadeOrgao": {
            "codigoUnidade": "1",
            "nomeUnidade": f"Unidade Fictícia de Compras de {municipio}",
            "municipioNome": municipio,
            "codigoIbge": "0000000",
            "ufSigla": uf,
            "ufNome": uf,
        },
        "linkSistemaOrigem": None,
        "usuarioNome": "Simulador LicitaDiff",
    }


def _dia_1(sorteio: random.Random, uf: str) -> list[dict]:
    """Carga inicial: 120 contratações publicadas nos sete dias até a data de referência."""
    hoje, registros, sequencial = DATAS["dia_1"], [], 0
    for modalidade, quantidade in CARGA_INICIAL.items():
        for _ in range(quantidade):
            sequencial += 1
            dia = hoje - timedelta(days=sorteio.randrange(7))
            registros.append(_contratacao(sorteio, uf, modalidade, sequencial, dia))

    # Dois prazos curtos já na carga inicial (os dois primeiros registros).
    for registro, dias in zip(registros[:2], (2, 3)):
        registro["dataEncerramentoProposta"] = _texto(
            datetime.combine(hoje + timedelta(days=dias), time(14))
        )
    # Dez já homologadas, abaixo do estimado, e duas com valor não informado.
    for registro in registros[40:50]:
        registro["valorTotalHomologado"] = round(registro["valorTotalEstimado"] * 0.9, 2)
    for registro in registros[50:52]:
        registro["valorTotalEstimado"] = 0.0
    return registros


def _alterar_15(registros: list[dict]) -> None:
    """Altera 15 contratações no dia 2, cobrindo todas as regras de alerta."""
    hoje = DATAS["dia_2"]

    def situacao(registro: dict, codigo: int) -> None:
        registro["situacaoCompraId"] = codigo
        registro["situacaoCompraNome"] = SITUACOES[codigo]

    def adiar(registro: dict, dias: int) -> None:
        atual = datetime.fromisoformat(registro["dataEncerramentoProposta"])
        registro["dataEncerramentoProposta"] = _texto(atual + timedelta(days=dias))

    def valor(registro: dict, fator: float) -> None:
        registro["valorTotalEstimado"] = round(registro["valorTotalEstimado"] * fator, 2)

    # Uma a cada sete, para espalhar as alterações entre concorrência, pregão e dispensa.
    alteradas = registros[2:107:7]
    # Situação: 2 suspensas, 2 revogadas e 1 anulada.
    for registro, codigo in zip(alteradas[:5], (4, 4, 2, 2, 3)):
        situacao(registro, codigo)
    # Encerramento: 4 prorrogadas; a última também muda de valor, acima do limite.
    for registro in alteradas[5:9]:
        adiar(registro, 10)
    valor(alteradas[8], 1.5)
    # Valor estimado: 2 acima do limite de 20% e 1 abaixo, que não gera alerta.
    valor(alteradas[9], 1.35)
    valor(alteradas[10], 0.6)
    valor(alteradas[11], 1.05)
    # Encerramento antecipado para daqui a 2 dias: gera também alerta de prazo.
    alteradas[12]["dataEncerramentoProposta"] = _texto(
        datetime.combine(hoje + timedelta(days=2), time(14))
    )
    # Sem alerta: um homologado informado e uma correção de objeto.
    alteradas[13]["valorTotalHomologado"] = round(alteradas[13]["valorTotalEstimado"] * 0.85, 2)
    alteradas[14]["objetoCompra"] += " (texto corrigido)"

    for posicao, registro in enumerate(alteradas):
        momento = _texto(datetime.combine(hoje, time(9)) + timedelta(minutes=posicao))
        registro["dataAtualizacao"] = registro["dataAtualizacaoGlobal"] = momento


def _dia_2(sorteio: random.Random, uf: str, base: list[dict]) -> list[dict]:
    """Estado do dia seguinte: 15 alteradas, 10 novas e 1 registro inválido."""
    registros = copy.deepcopy(base)
    _alterar_15(registros)
    sequencial = len(registros)
    for modalidade, quantidade in NOVAS_DIA_2.items():
        for _ in range(quantidade):
            sequencial += 1
            registros.append(_contratacao(sorteio, uf, modalidade, sequencial, DATAS["dia_2"]))

    invalido = _contratacao(sorteio, uf, 8, sequencial + 1, DATAS["dia_2"])
    invalido["situacaoCompraId"] = None
    invalido["valorTotalEstimado"] = -1.0
    registros.append(invalido)
    return registros


def gerar(uf: str) -> dict[str, list[dict]]:
    """Estado devolvido em cada cenário, ordenado pela data de atualização, como na API."""
    sorteio = random.Random(20260610)
    dia_1 = _dia_1(sorteio, uf)
    dia_2 = _dia_2(sorteio, uf, dia_1)
    cenarios = {"dia_1": dia_1, "dia_2": dia_2, "instavel": dia_2, "fora_do_ar": []}
    return {
        nome: sorted(registros, key=lambda r: (r["dataAtualizacaoGlobal"], r["numeroControlePNCP"]))
        for nome, registros in cenarios.items()
    }
