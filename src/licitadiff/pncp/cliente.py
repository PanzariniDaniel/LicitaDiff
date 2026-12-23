"""Cliente HTTP da API de consulta do PNCP: ritmo, repetição e paginação."""

import json
import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime

import httpx
from tenacity import RetryCallState, Retrying, retry_if_exception_type, stop_after_attempt
from tenacity.wait import wait_exponential_jitter

from licitadiff.config import Config
from licitadiff.erros import ErroDefinitivo, ErroTransitorio

log = logging.getLogger(__name__)


class FalhaTemporaria(ErroTransitorio):
    """429, 5xx, timeout, erro de rede ou corpo que não é o JSON esperado."""

    def __init__(self, mensagem: str, esperar: float | None = None):
        super().__init__(mensagem)
        self.esperar = esperar


@dataclass(frozen=True)
class Pagina:
    """Uma página de resultados. `numero` 1 e `total_paginas` 0 indicam consulta sem resultados."""

    numero: int
    total_paginas: int
    total_registros: int
    registros: list[dict]

    @property
    def ultima(self) -> bool:
        return self.numero >= self.total_paginas


def ler_retry_after(valor: str | None) -> float | None:
    """Interpreta o cabeçalho Retry-After, em segundos ou como data HTTP."""
    if not valor:
        return None
    try:
        return max(0.0, float(valor))
    except ValueError:
        pass
    try:
        instante = parsedate_to_datetime(valor)
    except ValueError:
        return None
    if instante.tzinfo is None:
        instante = instante.replace(tzinfo=timezone.utc)
    return max(0.0, (instante - datetime.now(timezone.utc)).total_seconds())


class ClientePNCP:
    """Consulta contratações respeitando um intervalo mínimo entre chamadas."""

    def __init__(
        self,
        config: Config,
        transporte: httpx.BaseTransport | None = None,
        dormir: Callable[[float], None] = time.sleep,
    ):
        self._config = config
        self._dormir = dormir
        # Conta a partir da criação: cada task tem um cliente novo e não sabe quando a anterior fez a
        # última chamada. Sem isso, a primeira chamada de uma modalidade sairia logo após a última da outra.
        self._ultima_chamada = time.monotonic()
        self._http = httpx.Client(
            timeout=httpx.Timeout(60.0, connect=15.0),
            headers={"Accept": "application/json", "User-Agent": "LicitaDiff/1.0"},
            transport=transporte,
        )
        self._espera_padrao = wait_exponential_jitter(
            initial=min(2.0, config.espera_maxima_segundos),
            max=config.espera_maxima_segundos,
            jitter=1.0,
        )

    def __enter__(self) -> "ClientePNCP":
        return self

    def __exit__(self, *_) -> None:
        self._http.close()

    def paginas(self, modalidade: int, inicio: date, fim: date) -> Iterator[Pagina]:
        """Percorre todas as páginas da janela. Sem resultados, devolve uma única página vazia."""
        numero, anterior = 1, None
        while True:
            pagina = self.buscar_pagina(modalidade, inicio, fim, numero)
            if anterior is not None and not pagina.registros:
                # Encerrar aqui avançaria o watermark com dados faltando.
                raise ErroTransitorio(
                    f"Modalidade {modalidade}: página {numero} vazia, "
                    f"mas a API havia anunciado {anterior.total_paginas} páginas."
                )
            yield pagina
            if pagina.ultima:
                return
            numero, anterior = numero + 1, pagina

    def buscar_pagina(
        self, modalidade: int, inicio: date, fim: date, numero: int = 1, tamanho: int | None = None
    ) -> Pagina:
        """Busca uma página, repetindo a chamada nas falhas temporárias."""
        url = f"{self._config.base_url}/v1/contratacoes/{self._config.endpoint}"
        parametros = {
            "dataInicial": f"{inicio:%Y%m%d}",
            "dataFinal": f"{fim:%Y%m%d}",
            "codigoModalidadeContratacao": modalidade,
            "uf": self._config.uf,
            "pagina": numero,
            "tamanhoPagina": tamanho or self._config.tamanho_pagina,
        }
        repetir = Retrying(
            retry=retry_if_exception_type(FalhaTemporaria),
            stop=stop_after_attempt(self._config.tentativas_http),
            wait=self._calcular_espera,
            before_sleep=self._registrar_espera,
            sleep=self._dormir,
            reraise=True,
        )
        corpo = repetir(self._chamar, url, parametros)
        if corpo is None:
            return Pagina(numero, 0, 0, [])
        return Pagina(numero, corpo["totalPaginas"], corpo["totalRegistros"], corpo["data"])

    def _chamar(self, url: str, parametros: dict) -> dict | None:
        self._respeitar_intervalo()
        try:
            resposta = self._http.get(url, params=parametros)
        except httpx.TransportError as erro:  # inclui timeouts
            raise FalhaTemporaria(f"{type(erro).__name__} ao chamar {url}: {erro}") from erro
        finally:
            self._ultima_chamada = time.monotonic()

        status = resposta.status_code
        if status == 204:
            return None
        if status == 429 or status >= 500:
            raise FalhaTemporaria(
                f"HTTP {status} em {resposta.url}",
                esperar=ler_retry_after(resposta.headers.get("Retry-After")),
            )
        if status != 200:
            raise ErroDefinitivo(f"HTTP {status} em {resposta.url}: {resposta.text[:300]}")

        try:
            corpo = json.loads(resposta.content)
        except ValueError as erro:
            raise FalhaTemporaria(f"Resposta 200 sem JSON válido em {resposta.url}") from erro
        if not self._corpo_valido(corpo):
            raise FalhaTemporaria(f"Resposta 200 fora do contrato em {resposta.url}")
        return corpo

    @staticmethod
    def _corpo_valido(corpo: object) -> bool:
        return (
            isinstance(corpo, dict)
            and isinstance(corpo.get("data"), list)
            and isinstance(corpo.get("totalPaginas"), int)
            and isinstance(corpo.get("totalRegistros"), int)
        )

    def _respeitar_intervalo(self) -> None:
        falta = self._config.intervalo_segundos - (time.monotonic() - self._ultima_chamada)
        if falta > 0:
            self._dormir(falta)

    def _calcular_espera(self, estado: RetryCallState) -> float:
        """O maior valor entre o backoff e o Retry-After, até o teto configurado."""
        erro = estado.outcome.exception()
        pedido = getattr(erro, "esperar", None) or 0.0
        return min(max(self._espera_padrao(estado), pedido), self._config.espera_maxima_segundos)

    def _registrar_espera(self, estado: RetryCallState) -> None:
        log.warning(
            "Tentativa %d de %d falhou: %s. Nova tentativa em %.1f s.",
            estado.attempt_number,
            self._config.tentativas_http,
            estado.outcome.exception(),
            estado.next_action.sleep,
        )
