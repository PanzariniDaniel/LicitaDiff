"""Dashboard do LicitaDiff: uma página, somente leitura, sobre o banco real ou o de demonstração."""

import os
from datetime import datetime
from zoneinfo import ZoneInfo

import psycopg
import streamlit as st
from psycopg.rows import dict_row

FUSO = ZoneInfo("America/Sao_Paulo")

REAL = "Dados reais (licitadiff)"
DEMO = "Demonstração (licitadiff_demo)"
BANCOS = {REAL: "LICITADIFF_DB_URL", DEMO: "LICITADIFF_DEMO_DB_URL"}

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

CAMPOS = {
    "situacao": "Situação",
    "valor_estimado": "Valor estimado",
    "valor_homologado": "Valor homologado",
    "data_abertura": "Abertura das propostas",
    "data_encerramento": "Encerramento das propostas",
    "objeto": "Objeto",
    "modalidade": "Modalidade",
}

LIMITE_MUDANCAS = 500
LIMITE_PRAZOS = 50

PRIMEIROS_PASSOS = """
Dispare as DAGs no Airflow (http://localhost:8080), nesta ordem:

1. `licitadiff_pncp_demo` com o parâmetro `cenario` igual a `dia_1`;
2. `licitadiff_pncp_demo` com `dia_2`;
3. `licitadiff_pncp`, que consulta a API real e leva alguns minutos.

Ou por comando, um de cada vez, esperando o anterior terminar:

```
docker compose exec airflow-scheduler airflow dags trigger licitadiff_pncp_demo --conf '{"cenario": "dia_1"}'
docker compose exec airflow-scheduler airflow dags trigger licitadiff_pncp_demo --conf '{"cenario": "dia_2"}'
docker compose exec airflow-scheduler airflow dags trigger licitadiff_pncp
```
"""


# ------------------------------------------------------------------ formatação


def formatar_numero(valor: int) -> str:
    return f"{valor:,}".replace(",", ".")


def formatar_valor(valor) -> str:
    if valor is None:
        return "não informado"
    texto = f"{float(valor):,.2f}"
    return "R$ " + texto.translate(str.maketrans(",.", ".,"))


def formatar_data(data: datetime | None) -> str:
    return data.astimezone(FUSO).strftime("%d/%m/%Y %H:%M") if data else "não informado"


def formatar_campo(campo: str, valor: str | None) -> str:
    """Os valores de silver.mudanca são texto: converte conforme o campo."""
    if valor is None:
        return "não informado"
    if campo.startswith("valor_"):
        return formatar_valor(valor)
    if campo.startswith("data_"):
        return formatar_data(datetime.fromisoformat(valor))
    return valor


# ------------------------------------------------------------------ leitura


def consultar(url: str, consulta: str, parametros: dict | None = None) -> list[dict]:
    with psycopg.connect(
        url,
        row_factory=dict_row,
        connect_timeout=5,
        options="-c default_transaction_read_only=on -c timezone=America/Sao_Paulo",
    ) as conexao:
        return conexao.execute(consulta, parametros).fetchall()


def tem_estrutura(url: str) -> bool:
    """Em um banco nunca usado os schemas não existem: quem os cria é a primeira execução."""
    return consultar(url, "SELECT to_regclass('gold.alerta') IS NOT NULL AS existe")[0]["existe"]


def tem_dados(url: str) -> bool:
    return tem_estrutura(url) and consultar(
        url,
        "SELECT EXISTS (SELECT 1 FROM controle.execucao_ingestao)"
        " OR EXISTS (SELECT 1 FROM controle.evento_task WHERE tipo = 'falha')"
        " OR EXISTS (SELECT 1 FROM silver.contratacao) AS existe",
    )[0]["existe"]


# ------------------------------------------------------------------ seções


def mostrar_falha(url: str) -> None:
    """Avisa quando a última execução falhou, mesmo que nenhuma modalidade tenha sido capturada."""
    linhas = consultar(
        url,
        """
        WITH ultima AS (
            SELECT run_id, ocorrido_em FROM controle.evento_task
            WHERE tipo = 'falha' ORDER BY ocorrido_em DESC LIMIT 1
        )
        -- O primeiro evento da execução é a causa; os seguintes são consequência.
        SELECT e.task_id, e.erro, e.ocorrido_em
        FROM controle.evento_task e JOIN ultima u USING (run_id)
        WHERE e.tipo = 'falha' AND NOT EXISTS (
            SELECT 1 FROM controle.execucao_ingestao i
            WHERE i.run_id <> u.run_id AND i.iniciado_em > u.ocorrido_em
        )
        ORDER BY e.ocorrido_em LIMIT 1
        """,
    )
    for linha in linhas:
        st.error(
            f"A última execução falhou em {formatar_data(linha['ocorrido_em'])}, na etapa "
            f"`{linha['task_id']}`. Os dados abaixo podem estar desatualizados."
        )
        st.code(linha["erro"] or "sem detalhes", language=None, wrap_lines=True)


def mostrar_execucao(url: str) -> None:
    st.subheader("Última captura por modalidade")
    linhas = consultar(
        url,
        """
        SELECT modalidade_id, e.status, e.iniciado_em, e.finalizado_em, e.paginas, e.lidos,
               e.novos, e.erro, w.data_coberta
        FROM (
            SELECT DISTINCT ON (modalidade_id) *
            FROM controle.execucao_ingestao ORDER BY modalidade_id, iniciado_em DESC
        ) e
        FULL JOIN controle.watermark w USING (modalidade_id)
        ORDER BY modalidade_id
        """,
    )
    situacoes = {"sucesso": "sucesso", "falha": "falha", "em_andamento": "em andamento"}
    st.dataframe(
        [
            {
                "Modalidade": MODALIDADES.get(linha["modalidade_id"], linha["modalidade_id"]),
                "Estado": situacoes.get(linha["status"], "sem execução"),
                "Coberto até (watermark)": (
                    linha["data_coberta"].strftime("%d/%m/%Y")
                    if linha["data_coberta"]
                    else "ainda não"
                ),
                "Início": formatar_data(linha["iniciado_em"]) if linha["iniciado_em"] else "",
                "Páginas": linha["paginas"],
                "Lidos": linha["lidos"],
                "Versões novas": linha["novos"],
            }
            for linha in linhas
        ],
        hide_index=True,
        width="stretch",
    )
    for linha in linhas:
        if linha["status"] == "falha":
            nome = MODALIDADES.get(linha["modalidade_id"], linha["modalidade_id"])
            st.warning(f"{nome}: a última captura falhou. {linha['erro'] or ''}")


def mostrar_indicadores(url: str) -> None:
    totais = consultar(
        url,
        """
        SELECT (SELECT count(*) FROM silver.contratacao) AS contratacoes,
               (SELECT count(*) FROM silver.mudanca) AS mudancas,
               (SELECT count(*) FROM gold.alerta) AS alertas,
               (SELECT sum(valor_estimado) FROM silver.contratacao) AS valor
        """,
    )[0]
    # Duas por linha: com quatro, os rótulos e o valor total são cortados em telas estreitas.
    colunas = [*st.columns(2), *st.columns(2)]
    colunas[0].metric("Contratações monitoradas", formatar_numero(totais["contratacoes"]))
    colunas[1].metric("Mudanças detectadas", formatar_numero(totais["mudancas"]))
    colunas[2].metric("Alertas", formatar_numero(totais["alertas"]))
    colunas[3].metric("Valor estimado total", formatar_valor(totais["valor"] or 0))
    st.caption("Alertas são sinais para acompanhamento de mudanças e prazos.")


def mostrar_mudancas(url: str) -> None:
    st.subheader("Linha do tempo das mudanças")
    opcoes = consultar(
        url,
        """
        SELECT DISTINCT c.orgao_cnpj, c.orgao_razao_social, m.campo
        FROM silver.mudanca m JOIN silver.contratacao c USING (numero_controle_pncp)
        """,
    )
    if not opcoes:
        st.info(
            "Nenhuma mudança detectada até agora. Uma mudança aparece quando uma contratação já "
            "vista volta diferente em uma captura posterior."
        )
        return

    orgaos = {o["orgao_cnpj"]: o["orgao_razao_social"] or o["orgao_cnpj"] for o in opcoes}
    coluna_orgao, coluna_campo = st.columns([2, 1])
    orgao = coluna_orgao.selectbox(
        "Órgão",
        [None, *sorted(orgaos, key=orgaos.get)],
        format_func=lambda cnpj: "Todos" if cnpj is None else f"{orgaos[cnpj]} ({cnpj})",
    )
    presentes = {o["campo"] for o in opcoes}
    campo = coluna_campo.selectbox(
        "Campo",
        [None, *(c for c in CAMPOS if c in presentes)],
        format_func=lambda c: "Todos" if c is None else CAMPOS[c],
    )

    linhas = consultar(
        url,
        """
        SELECT m.alterado_em, m.campo, m.valor_anterior, m.valor_novo, m.numero_controle_pncp,
               c.orgao_razao_social, c.objeto, count(*) OVER () AS total
        FROM silver.mudanca m JOIN silver.contratacao c USING (numero_controle_pncp)
        WHERE (%(orgao)s::text IS NULL OR c.orgao_cnpj = %(orgao)s)
          AND (%(campo)s::text IS NULL OR m.campo = %(campo)s)
        ORDER BY m.alterado_em DESC, m.numero_controle_pncp, m.campo
        LIMIT %(limite)s
        """,
        {"orgao": orgao, "campo": campo, "limite": LIMITE_MUDANCAS},
    )
    if not linhas:
        st.info("Nenhuma mudança com esses filtros.")
        return
    total = linhas[0]["total"]
    if total > len(linhas):
        st.caption(f"Mostrando as {len(linhas)} mais recentes de {formatar_numero(total)}.")
    st.dataframe(
        [
            {
                "Quando": formatar_data(linha["alterado_em"]),
                "Campo": CAMPOS.get(linha["campo"], linha["campo"]),
                "Valor anterior": formatar_campo(linha["campo"], linha["valor_anterior"]),
                "Valor novo": formatar_campo(linha["campo"], linha["valor_novo"]),
                "Órgão": linha["orgao_razao_social"],
                "Objeto": linha["objeto"],
                "Número de controle PNCP": linha["numero_controle_pncp"],
            }
            for linha in linhas
        ],
        hide_index=True,
        width="stretch",
    )


def mostrar_volume(url: str) -> None:
    st.subheader("Volume por modalidade")
    linhas = consultar(
        url,
        """
        SELECT coalesce(max(modalidade_nome), modalidade_id::text) AS modalidade,
               sum(quantidade)::int AS quantidade, sum(valor_estimado) AS valor
        FROM gold.resumo_modalidade_mes GROUP BY modalidade_id ORDER BY quantidade DESC
        """,
    )
    if not linhas:
        st.info("Os indicadores ainda não foram calculados.")
        return
    st.bar_chart(
        [{"Modalidade": x["modalidade"], "Contratações": x["quantidade"]} for x in linhas],
        x="Modalidade",
        y="Contratações",
        horizontal=True,
    )
    st.dataframe(
        [
            {
                "Modalidade": x["modalidade"],
                "Contratações": x["quantidade"],
                "Valor estimado": formatar_valor(x["valor"]),
            }
            for x in linhas
        ],
        hide_index=True,
        width="stretch",
    )


def mostrar_prazos(url: str, demonstracao: bool) -> None:
    st.subheader("Prazos que encerram em breve")
    linhas = consultar(
        url,
        """
        SELECT data_encerramento, dias_restantes, data_referencia, orgao_razao_social,
               modalidade_nome, objeto, valor_estimado, numero_controle_pncp,
               count(*) OVER () AS total
        FROM gold.prazos_abertos
        -- Com dados reais, um prazo pode vencer entre uma execução e outra.
        WHERE %(demonstracao)s OR data_encerramento >= now()
        ORDER BY data_encerramento, numero_controle_pncp
        LIMIT %(limite)s
        """,
        {"limite": LIMITE_PRAZOS, "demonstracao": demonstracao},
    )
    if not linhas:
        st.info("Nenhuma contratação divulgada com prazo de propostas em aberto.")
        return
    st.caption(
        f"{len(linhas)} de {formatar_numero(linhas[0]['total'])} contratações com prazo aberto, "
        f"contados a partir de {linhas[0]['data_referencia']:%d/%m/%Y}."
    )
    st.dataframe(
        [
            {
                "Encerra em": formatar_data(linha["data_encerramento"]),
                "Dias": linha["dias_restantes"],
                "Órgão": linha["orgao_razao_social"],
                "Modalidade": linha["modalidade_nome"],
                "Objeto": linha["objeto"],
                "Valor estimado": formatar_valor(linha["valor_estimado"] or None),
                "Número de controle PNCP": linha["numero_controle_pncp"],
            }
            for linha in linhas
        ],
        hide_index=True,
        width="stretch",
    )


# ------------------------------------------------------------------ página


def main() -> None:
    st.set_page_config(page_title="LicitaDiff", layout="wide")
    st.title("LicitaDiff")
    st.caption("O que mudou nas licitações públicas, quando mudou e qual era o valor anterior")

    try:
        # Abre no banco real, a não ser que só o de demonstração tenha dados.
        so_demo = not tem_dados(os.environ[BANCOS[REAL]]) and tem_dados(os.environ[BANCOS[DEMO]])
        nome = st.sidebar.radio("Banco", list(BANCOS), index=1 if so_demo else 0)
        url = os.environ[BANCOS[nome]]
        if nome == DEMO:
            st.warning("Dados sintéticos: órgãos, objetos e valores fictícios, gerados pelo simulador.")

        if not tem_dados(url):
            st.info("Este banco ainda não tem dados.")
            st.markdown(PRIMEIROS_PASSOS)
            return

        mostrar_falha(url)
        mostrar_execucao(url)
        mostrar_indicadores(url)
        mostrar_mudancas(url)
        mostrar_volume(url)
        mostrar_prazos(url, demonstracao=nome == DEMO)
    except psycopg.OperationalError:
        st.error("Não foi possível conectar ao banco. Confira os serviços com `docker compose ps`.")


main()
