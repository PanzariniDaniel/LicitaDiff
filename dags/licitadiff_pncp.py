"""DAGs do LicitaDiff.

Uma fábrica gera duas DAGs com o mesmo código e configurações diferentes:

- `licitadiff_pncp`: API real, a cada 6 horas.
- `licitadiff_pncp_demo`: simulador, com disparo manual e escolha do cenário.

A lógica está em `src/licitadiff`. Aqui ficam só o encadeamento e as políticas de execução.
"""

from contextlib import contextmanager
from datetime import timedelta

from airflow.sdk import DAG, CronTriggerTimetable, Param, get_current_context, task, task_group
from airflow.sdk.exceptions import AirflowFailException

from licitadiff import alertas, banco, bronze, controle, gold, qualidade, silver
from licitadiff.callbacks import criar_callback
from licitadiff.config import CENARIOS, MODALIDADES, Config, carregar
from licitadiff.erros import ErroDefinitivo

DOC_COMUM = """
### Fluxo

`preparar_banco` → `verificar_fonte` → `listar_modalidades` → `ingerir_bronze` (uma por modalidade)
→ `transformar_silver` → `validar_qualidade` → `gold` → `gerar_alertas` → `notificar`
→ `consolidar_execucao`

- **Pode ser repetida à vontade:** executar de novo não duplica dados nem alertas.
- **Falha de uma modalidade:** as outras são processadas, mas a execução termina como falha.
- **Onde investigar:** log da task, `controle.execucao_ingestao` e `controle.evento_task`.
"""

DOC_REAL = """
## LicitaDiff: dados reais do PNCP

Captura as contratações novas ou alteradas da UF configurada, a cada 6 horas (minuto 17).
A primeira carga cobre `CARGA_INICIAL_DIAS` dias e leva alguns minutos, porque há uma espera entre
as chamadas. O andamento, página a página, aparece no log de `ingerir_bronze`.
"""

DOC_DEMO = """
## LicitaDiff: demonstração com dados sintéticos

Usa o simulador e grava em `licitadiff_demo`. Dispare nesta ordem, escolhendo o parâmetro `cenario`:

1. `dia_1`: carga inicial, com 120 contratações.
2. `dia_2`: 10 novas, 15 alteradas e 1 registro inválido, com todos os tipos de alerta.
3. `instavel`: dados do `dia_2`, com erros 429 e 500 no caminho. Termina com sucesso.
4. `fora_do_ar`: a fonte responde 503. **A falha é o resultado esperado**, e o watermark não avança.
"""


# Sem start_date e com run_immediately zerado, subir o projeto pela primeira vez não dispara uma carga
# real sozinha: a primeira execução é manual ou no próximo horário. O valor False não basta, porque
# ainda aceita um horário perdido há pouco tempo.
A_CADA_6_HORAS = CronTriggerTimetable(
    "17 */6 * * *", timezone="America/Sao_Paulo", run_immediately=timedelta(0)
)


@contextmanager
def falha_sem_retry():
    """Converte erros definitivos em uma falha que o Airflow não repete."""
    try:
        yield
    except ErroDefinitivo as erro:
        raise AirflowFailException(str(erro)) from erro


def criar_dag(dag_id: str, demo: bool) -> DAG:
    """Monta a DAG real ou a de demonstração."""
    variavel_db = "LICITADIFF_DEMO_DB_URL" if demo else "LICITADIFF_DB_URL"
    # Um pool por fonte: a demonstração não espera a carga real, e a API recebe uma chamada por vez.
    pool = "simulador" if demo else "pncp_api"

    def ler_config() -> Config:
        """Lê a configuração na execução da task, para que um erro nela não impeça a importação."""
        return carregar(get_current_context()["params"]["cenario"] if demo else None)

    with DAG(
        dag_id=dag_id,
        description="O que mudou nas licitações públicas, quando mudou e qual era o valor anterior",
        doc_md=(DOC_DEMO if demo else DOC_REAL) + DOC_COMUM,
        schedule=None if demo else A_CADA_6_HORAS,
        catchup=False,
        max_active_runs=1,
        tags=["licitadiff", "dados sintéticos" if demo else "dados reais"],
        params=(
            {
                "cenario": Param(
                    "dia_1",
                    type="string",
                    enum=list(CENARIOS),
                    title="Cenário",
                    description="Comece por dia_1 e depois rode dia_2.",
                )
            }
            if demo
            else {}
        ),
        default_args={
            "owner": "licitadiff",
            # Na demonstração, menos espera: o cenário fora_do_ar falha em até 2 minutos.
            "retries": 1 if demo else 3,
            "retry_delay": timedelta(seconds=3) if demo else timedelta(minutes=1),
            "retry_exponential_backoff": True,
            "max_retry_delay": timedelta(minutes=15),
            "execution_timeout": timedelta(minutes=10),
            "on_retry_callback": criar_callback("retry", variavel_db),
            "on_failure_callback": criar_callback("falha", variavel_db),
        },
    ) as dag:

        @task
        def preparar_banco() -> None:
            """Cria schemas e tabelas que faltarem e recusa uma UF diferente da já carregada."""
            with falha_sem_retry():
                banco.preparar(ler_config())

        @task(pool=pool)
        def verificar_fonte() -> int:
            """Confirma que a fonte responde antes de abrir as ingestões."""
            with falha_sem_retry():
                return bronze.verificar_fonte(ler_config())

        @task
        def listar_modalidades() -> list[int]:
            """Devolve os códigos que serão mapeados em `ingerir_bronze`."""
            with falha_sem_retry():
                return list(ler_config().modalidades)

        @task(
            pool=pool,
            execution_timeout=timedelta(hours=1),
            map_index_template="{{ nome_modalidade }}",
        )
        def ingerir_bronze(modalidade: int) -> dict:
            """Captura a janela pendente de uma modalidade e grava página a página.

            O watermark avança na mesma transação da última página de cada bloco. Se a task cair
            no meio, a tentativa seguinte relê o bloco, e a Bronze descarta o que já foi gravado.
            """
            contexto = get_current_context()
            contexto["nome_modalidade"] = MODALIDADES[modalidade]
            with falha_sem_retry():
                return bronze.ingerir(ler_config(), modalidade, contexto["run_id"])

        @task(trigger_rule="all_done")
        def transformar_silver() -> dict:
            """Recalcula as contratações com versões novas e identifica o que mudou em cada campo.

            Roda mesmo que uma modalidade tenha falhado, para aproveitar o que as outras trouxeram.
            """
            with falha_sem_retry():
                return silver.transformar(ler_config())

        @task
        def validar_qualidade() -> dict:
            """Bloqueia a Gold se a Silver não estiver confiável."""
            with falha_sem_retry():
                return qualidade.validar(ler_config(), get_current_context()["run_id"])

        @task_group(group_id="gold", tooltip="Cada tabela é reconstruída em uma transação")
        def reconstruir_gold() -> None:
            for tabela in gold.TABELAS:

                @task(task_id=tabela)
                def reconstruir(tabela: str) -> int:
                    """Troca todo o conteúdo da tabela em uma única transação."""
                    with falha_sem_retry():
                        return gold.reconstruir(ler_config(), tabela)

                reconstruir(tabela)

        @task
        def gerar_alertas() -> int:
            """Aplica as regras de acompanhamento. Cada fato gera no máximo um alerta."""
            with falha_sem_retry():
                return alertas.gerar(ler_config())

        @task
        def notificar() -> int:
            """Envia um único resumo com os alertas ainda não notificados."""
            with falha_sem_retry():
                return alertas.notificar(ler_config())

        @task(trigger_rule="all_done")
        def consolidar_execucao() -> dict:
            """Define o resultado da execução.

            Falha se alguma modalidade não terminou com sucesso ou se as etapas seguintes não foram
            concluídas. Sem isso, uma falha parcial apareceria como sucesso.
            """
            contexto = get_current_context()
            with falha_sem_retry():
                config = ler_config()
                # `notificar` só deixa um resultado se todas as etapas anteriores deram certo.
                concluidas = contexto["ti"].xcom_pull(task_ids="notificar") is not None
                with banco.conectar(config.db_url) as conexao:
                    return controle.conferir_execucao(
                        conexao, contexto["run_id"], config.modalidades, concluidas
                    )

        modalidades = listar_modalidades()
        ingestoes = ingerir_bronze.expand(modalidade=modalidades)
        notificacao = notificar()

        preparar_banco() >> verificar_fonte() >> modalidades
        (
            ingestoes
            >> transformar_silver()
            >> validar_qualidade()
            >> reconstruir_gold()
            >> gerar_alertas()
            >> notificacao
        )
        [ingestoes, notificacao] >> consolidar_execucao()

    return dag


licitadiff_pncp = criar_dag("licitadiff_pncp", demo=False)
licitadiff_pncp_demo = criar_dag("licitadiff_pncp_demo", demo=True)
