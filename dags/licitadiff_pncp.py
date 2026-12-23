"""DAGs do LicitaDiff."""

from airflow.sdk import dag, task


@dag(dag_id="licitadiff_pncp", schedule=None, catchup=False, tags=["licitadiff"])
def licitadiff_pncp():
    @task
    def vazia() -> None:
        """Substituída na Fase 6."""

    vazia()


licitadiff_pncp()
