"""Importação e estrutura das DAGs, callbacks e regras de organização do código."""

import ast
import types
from datetime import timedelta
from pathlib import Path

import licitadiff
import pytest
from airflow.dag_processing.dagbag import DagBag

from licitadiff.callbacks import criar_callback

DAGS = ("licitadiff_pncp", "licitadiff_pncp_demo")
GOLD = {
    "gold.resumo_orgao",
    "gold.resumo_modalidade_mes",
    "gold.economia_homologacao",
    "gold.prazos_abertos",
}
# Dependências diretas esperadas, conforme a especificação.
ANTERIORES = {
    "preparar_banco": set(),
    "verificar_fonte": {"preparar_banco"},
    "listar_modalidades": {"verificar_fonte"},
    "ingerir_bronze": {"listar_modalidades"},
    "transformar_silver": {"ingerir_bronze"},
    "validar_qualidade": {"transformar_silver"},
    **{tabela: {"validar_qualidade"} for tabela in GOLD},
    "gerar_alertas": GOLD,
    "notificar": {"gerar_alertas"},
    "consolidar_execucao": {"ingerir_bronze", "notificar"},
}


@pytest.fixture(scope="module")
def dagbag():
    return DagBag("/opt/airflow/dags")


def test_dags_importam_sem_erro(dagbag):
    assert dagbag.import_errors == {}
    assert set(dagbag.dags) == set(DAGS)


@pytest.mark.parametrize("dag_id", DAGS)
def test_estrutura(dagbag, dag_id):
    dag = dagbag.dags[dag_id]
    assert {t.task_id: t.upstream_task_ids for t in dag.tasks} == ANTERIORES
    assert dag.catchup is False and dag.max_active_runs == 1
    assert dag.doc_md

    regras = {t.task_id: t.trigger_rule.value for t in dag.tasks if t.trigger_rule != "all_success"}
    assert regras == {"transformar_silver": "all_done", "consolidar_execucao": "all_done"}


@pytest.mark.parametrize(
    ("dag_id", "retries", "pool"),
    [("licitadiff_pncp", 3, "pncp_api"), ("licitadiff_pncp_demo", 1, "simulador")],
)
def test_politicas_de_execucao(dagbag, dag_id, retries, pool):
    for tarefa in dagbag.dags[dag_id].tasks:
        assert tarefa.retries == retries
        assert tarefa.execution_timeout is not None
        assert tarefa.retry_exponential_backoff
        assert tarefa.on_retry_callback and tarefa.on_failure_callback
        esperado = pool if tarefa.task_id in ("verificar_fonte", "ingerir_bronze") else "default_pool"
        assert tarefa.pool == esperado


def test_agendamento(dagbag):
    real, demo = (dagbag.dags[dag_id] for dag_id in DAGS)
    assert real.timetable.expression == "17 */6 * * *"
    # Com start_date, ou com a margem padrão de run_immediately, o Airflow poderia executar o último
    # horário perdido assim que o projeto subisse.
    assert real.start_date is None
    assert real.timetable.run_immediately == timedelta(0)
    assert demo.schedule is None


def contexto(erro=None):
    ti = types.SimpleNamespace(
        dag_id="d", run_id="r", task_id="t", map_index=2, try_number=1
    )
    return {"ti": ti, "exception": erro}


def test_callback_grava_o_evento(config, conexao, monkeypatch):
    monkeypatch.setenv("DB_DE_TESTE", config.db_url)
    criar_callback("retry", "DB_DE_TESTE")(contexto(ValueError("quebrou")))
    assert conexao.execute(
        "SELECT tipo, dag_id, run_id, task_id, map_index, tentativa, erro FROM controle.evento_task"
    ).fetchall() == [("retry", "d", "r", "t", 2, 1, "ValueError: quebrou")]


def test_falha_no_callback_nao_esconde_o_erro_original(monkeypatch, caplog):
    monkeypatch.setenv("DB_DE_TESTE", "postgresql://ninguem@127.0.0.1:1/nada")
    criar_callback("falha", "DB_DE_TESTE")(contexto(ValueError("original")))
    assert "Não foi possível registrar o evento de falha" in caplog.text


def test_pacote_nao_importa_airflow_fora_dos_callbacks():
    for arquivo in Path(licitadiff.__file__).parent.rglob("*.py"):
        if arquivo.name == "callbacks.py":
            continue
        for no in ast.walk(ast.parse(arquivo.read_text(encoding="utf-8"))):
            modulos = []
            if isinstance(no, ast.Import):
                modulos = [alias.name for alias in no.names]
            elif isinstance(no, ast.ImportFrom):
                modulos = [no.module or ""]
            assert not any(m.split(".")[0] == "airflow" for m in modulos), arquivo.name
