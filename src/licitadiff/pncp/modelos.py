"""Validação e tipagem de uma contratação devolvida pela API."""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, ValidationError

from licitadiff.config import FUSO


def _normalizar_texto(valor: Any) -> Any:
    """Remove espaços repetidos e trata texto vazio como nulo."""
    if isinstance(valor, str):
        return " ".join(valor.split()) or None
    return valor


def _arredondar(valor: Decimal | None) -> Decimal | None:
    return None if valor is None else valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _com_fuso(valor: datetime | None) -> datetime | None:
    """A API devolve datas sem fuso, no horário de Brasília."""
    if valor is not None and valor.tzinfo is None:
        return valor.replace(tzinfo=FUSO)
    return valor


Texto = Annotated[str, BeforeValidator(_normalizar_texto)]
TextoOpcional = Annotated[str | None, BeforeValidator(_normalizar_texto)]
# Menor que 10^16 para caber em NUMERIC(18,2).
Valor = Annotated[Decimal | None, Field(ge=0, lt=Decimal(10) ** 16), AfterValidator(_arredondar)]
DataHora = Annotated[datetime, AfterValidator(_com_fuso)]
DataHoraOpcional = Annotated[datetime | None, AfterValidator(_com_fuso)]


class Contratacao(BaseModel):
    """Campos usados pelo pipeline. Os nomes são os das colunas da Silver."""

    numero_controle_pncp: Texto
    ano_compra: int | None
    sequencial_compra: int | None
    numero_compra: TextoOpcional
    processo: TextoOpcional
    modalidade_id: int
    modalidade_nome: TextoOpcional
    situacao_id: int
    situacao_nome: TextoOpcional
    objeto: Texto
    srp: bool | None
    valor_estimado: Valor
    valor_homologado: Valor
    data_abertura: DataHoraOpcional
    data_encerramento: DataHoraOpcional
    data_publicacao: DataHora
    data_atualizacao: DataHora
    orgao_cnpj: Texto
    orgao_razao_social: TextoOpcional
    orgao_esfera: TextoOpcional
    orgao_poder: TextoOpcional
    unidade_nome: TextoOpcional
    municipio_nome: TextoOpcional
    municipio_ibge: TextoOpcional
    uf: TextoOpcional
    link_sistema_origem: TextoOpcional

    @classmethod
    def de_payload(cls, payload: dict) -> "Contratacao":
        """Converte o JSON da API. Lança ValidationError se o registro for inválido."""
        orgao = payload.get("orgaoEntidade") or {}
        unidade = payload.get("unidadeOrgao") or {}
        return cls.model_validate(
            {
                "numero_controle_pncp": payload.get("numeroControlePNCP"),
                "ano_compra": payload.get("anoCompra"),
                "sequencial_compra": payload.get("sequencialCompra"),
                "numero_compra": payload.get("numeroCompra"),
                "processo": payload.get("processo"),
                "modalidade_id": payload.get("modalidadeId"),
                "modalidade_nome": payload.get("modalidadeNome"),
                "situacao_id": payload.get("situacaoCompraId"),
                "situacao_nome": payload.get("situacaoCompraNome"),
                "objeto": payload.get("objetoCompra"),
                "srp": payload.get("srp"),
                "valor_estimado": payload.get("valorTotalEstimado"),
                "valor_homologado": payload.get("valorTotalHomologado"),
                "data_abertura": payload.get("dataAberturaProposta"),
                "data_encerramento": payload.get("dataEncerramentoProposta"),
                "data_publicacao": payload.get("dataPublicacaoPncp"),
                "data_atualizacao": payload.get("dataAtualizacaoGlobal")
                or payload.get("dataAtualizacao"),
                "orgao_cnpj": orgao.get("cnpj"),
                "orgao_razao_social": orgao.get("razaoSocial") or orgao.get("razaosocial"),
                "orgao_esfera": orgao.get("esferaId"),
                "orgao_poder": orgao.get("poderId"),
                "unidade_nome": unidade.get("nomeUnidade"),
                "municipio_nome": unidade.get("municipioNome"),
                "municipio_ibge": unidade.get("codigoIbge"),
                "uf": unidade.get("ufSigla"),
                "link_sistema_origem": payload.get("linkSistemaOrigem"),
            }
        )


def descrever_erro(erro: ValidationError) -> str:
    """Resume os problemas de validação em uma linha."""
    return "; ".join(
        f"{'.'.join(str(parte) for parte in item['loc'])}: {item['msg']}" for item in erro.errors()
    )
