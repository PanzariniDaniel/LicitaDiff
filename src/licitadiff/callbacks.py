"""Callbacks do Airflow: registram retries e falhas em controle.evento_task."""

import logging
import os
from collections.abc import Callable
from typing import Any

from licitadiff.banco import conectar

log = logging.getLogger(__name__)


def criar_callback(tipo: str, variavel_db: str) -> Callable[[dict[str, Any]], None]:
    """Cria um callback do tipo `retry` ou `falha` para o banco da variável de ambiente."""

    def registrar(contexto: dict[str, Any]) -> None:
        # Qualquer problema aqui vai só para o log, para não esconder o erro original da task.
        try:
            ti = contexto["ti"]
            erro = contexto.get("exception")
            with conectar(os.environ[variavel_db]) as conexao:
                conexao.execute(
                    """
                    INSERT INTO controle.evento_task
                        (tipo, dag_id, run_id, task_id, map_index, tentativa, erro)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        tipo,
                        ti.dag_id,
                        ti.run_id,
                        ti.task_id,
                        ti.map_index if ti.map_index is not None else -1,
                        ti.try_number,
                        f"{type(erro).__name__}: {erro}"[:1000] if erro else None,
                    ),
                )
        except Exception:
            log.exception("Não foi possível registrar o evento de %s.", tipo)

    return registrar
