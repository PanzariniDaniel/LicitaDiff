"""Configuração do pipeline, lida de variáveis de ambiente."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from licitadiff.erros import ErroDefinitivo

FUSO = ZoneInfo("America/Sao_Paulo")

MODALIDADES = {
    1: "Leilão Eletrônico",
    2: "Diálogo Competitivo",
    3: "Concurso",
    4: "Concorrência Eletrônica",
    5: "Concorrência Presencial",
    6: "Pregão Eletrônico",
    7: "Pregão Presencial",
    8: "Dispensa",
    9: "Inexigibilidade",
    10: "Manifestação de Interesse",
    11: "Pré-qualificação",
    12: "Credenciamento",
    13: "Leilão Presencial",
}

# Data usada no lugar de "hoje" em cada cenário. As mesmas datas estão em simulador/dados.py,
# e um teste garante que continuam iguais.
CENARIOS = {
    "dia_1": date(2026, 6, 10),
    "dia_2": date(2026, 6, 11),
    "instavel": date(2026, 6, 11),
    "fora_do_ar": date(2026, 6, 12),
}

# A demonstração tem modalidades fixas, para que as contagens sejam sempre as mesmas.
MODALIDADES_DEMO = (4, 6, 8, 9)


@dataclass(frozen=True)
class Config:
    """Tudo o que muda entre a execução real e a demonstração."""

    db_url: str
    base_url: str
    uf: str
    modalidades: tuple[int, ...]
    endpoint: str = "atualizacao"
    intervalo_segundos: float = 3.0
    tentativas_http: int = 5
    espera_maxima_segundos: float = 120.0
    tamanho_pagina: int = 50
    carga_inicial_dias: int = 7
    sobreposicao_dias: int = 1
    alerta_variacao_valor_pct: float = 20.0
    alerta_prazo_dias: int = 3
    alerta_webhook_url: str = ""
    data_fixa: date | None = None

    @property
    def data_referencia(self) -> date:
        """Data do cenário, na demonstração, ou o dia atual em Brasília."""
        return self.data_fixa or datetime.now(FUSO).date()

    @property
    def instante_referencia(self) -> datetime:
        """Momento a partir do qual um prazo conta como aberto: agora ou o início do dia do cenário."""
        if self.data_fixa:
            return datetime.combine(self.data_fixa, time.min, FUSO)
        return datetime.now(FUSO)


def ler_modalidades(texto: str) -> tuple[int, ...]:
    """Converte "4,6,8" em (4, 6, 8), sem repetições e recusando códigos desconhecidos."""
    try:
        codigos = tuple(dict.fromkeys(int(parte) for parte in texto.split(",") if parte.strip()))
    except ValueError as erro:
        raise ErroDefinitivo(f"PNCP_MODALIDADES inválida: {texto!r}") from erro
    desconhecidos = [codigo for codigo in codigos if codigo not in MODALIDADES]
    if not codigos or desconhecidos:
        raise ErroDefinitivo(
            f"PNCP_MODALIDADES inválida: {texto!r}. Use códigos de 1 a 13 separados por vírgula."
        )
    return codigos


def carregar(cenario: str | None = None, ambiente: Mapping[str, str] = os.environ) -> Config:
    """Monta a configuração real (sem cenário) ou a de demonstração (com cenário)."""
    comum = {
        "uf": ambiente.get("PNCP_UF", "ES").strip().upper(),
        "carga_inicial_dias": int(ambiente.get("CARGA_INICIAL_DIAS", "7")),
        "sobreposicao_dias": int(ambiente.get("SOBREPOSICAO_DIAS", "1")),
        "alerta_variacao_valor_pct": float(ambiente.get("ALERTA_VARIACAO_VALOR_PCT", "20")),
        "alerta_prazo_dias": int(ambiente.get("ALERTA_PRAZO_DIAS", "3")),
        "alerta_webhook_url": ambiente.get("ALERTA_WEBHOOK_URL", "").strip(),
    }
    if cenario is not None:
        if cenario not in CENARIOS:
            raise ErroDefinitivo(f"Cenário desconhecido: {cenario!r}. Use um de {list(CENARIOS)}.")
        return Config(
            db_url=ambiente["LICITADIFF_DEMO_DB_URL"],
            base_url=f"{ambiente['SIMULADOR_URL'].rstrip('/')}/{cenario}/api/consulta",
            modalidades=MODALIDADES_DEMO,
            intervalo_segundos=0.1,
            tentativas_http=3,
            espera_maxima_segundos=2.0,
            data_fixa=CENARIOS[cenario],
            **comum,
        )

    endpoint = ambiente.get("PNCP_ENDPOINT", "atualizacao").strip()
    if endpoint not in ("atualizacao", "publicacao"):
        raise ErroDefinitivo(f"PNCP_ENDPOINT inválido: {endpoint!r}. Use atualizacao ou publicacao.")
    return Config(
        db_url=ambiente["LICITADIFF_DB_URL"],
        base_url=ambiente.get("PNCP_BASE_URL", "https://pncp.gov.br/api/consulta").rstrip("/"),
        modalidades=ler_modalidades(ambiente.get("PNCP_MODALIDADES", "4,6,8,9")),
        endpoint=endpoint,
        intervalo_segundos=float(ambiente.get("PNCP_INTERVALO_SEGUNDOS", "3")),
        **comum,
    )
