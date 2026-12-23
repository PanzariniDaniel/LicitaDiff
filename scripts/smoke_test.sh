#!/usr/bin/env bash
# Executa os quatro cenários do simulador pelo Airflow e confere o resultado no banco.
# Só depende do Docker. Apaga e recria o conteúdo de licitadiff_demo (dados sintéticos);
# o banco licitadiff, com os dados reais, não é tocado.
set -euo pipefail
cd "$(dirname "$0")/.."

DAG=licitadiff_pncp_demo
LIMITE_SEGUNDOS=${SMOKE_LIMITE_SEGUNDOS:-300}
falhas=0

consultar() { # banco, consulta
    docker compose exec -T postgres psql -U postgres -d "$1" -v ON_ERROR_STOP=1 -Atc "$2" </dev/null
}

conferir() { # descrição, esperado, obtido
    if [ "$2" = "$3" ]; then
        echo "   ok     $1: $3"
    else
        echo "   FALHA  $1: esperado [$2], obtido [$3]"
        falhas=$((falhas + 1))
    fi
}

limpar_demo() {
    local ativas
    ativas=$(consultar airflow "SELECT count(*) FROM dag_run WHERE dag_id = '$DAG' AND state IN ('queued', 'running')")
    if [ "$ativas" != "0" ]; then
        echo "Há uma execução de $DAG em andamento. Espere terminar e tente de novo." >&2
        exit 1
    fi
    echo "-- limpando licitadiff_demo"
    consultar licitadiff_demo \
        "SET client_min_messages = warning; DROP SCHEMA IF EXISTS controle, bronze, silver, gold CASCADE" >/dev/null
}

executar() { # cenário, estado esperado
    local cenario=$1 esperado=$2 inicio=$SECONDS estado=""
    RUN_ID="smoke_${cenario}_$(date +%Y%m%dT%H%M%S)"
    echo "-- $cenario ($RUN_ID)"
    docker compose exec -T airflow-scheduler \
        airflow dags trigger "$DAG" --run-id "$RUN_ID" --conf "{\"cenario\": \"$cenario\"}" \
        </dev/null >/dev/null 2>&1
    while [ "$estado" != "success" ] && [ "$estado" != "failed" ]; do
        if [ $((SECONDS - inicio)) -gt "$LIMITE_SEGUNDOS" ]; then
            echo "   FALHA  $cenario não terminou em $LIMITE_SEGUNDOS s (estado: ${estado:-desconhecido})"
            exit 1
        fi
        sleep 1
        estado=$(consultar airflow "SELECT state FROM dag_run WHERE dag_id = '$DAG' AND run_id = '$RUN_ID'")
    done
    DURACAO=$((SECONDS - inicio))
    conferir "estado da execução em ${DURACAO} s" "$esperado" "$estado"
}

# contratações | versões na Bronze | mudanças | contratações alteradas | rejeitados | alertas | pendentes
contagens() {
    consultar licitadiff_demo "
        SELECT (SELECT count(*) FROM silver.contratacao),
               (SELECT count(*) FROM bronze.contratacao_raw),
               (SELECT count(*) FROM silver.mudanca),
               (SELECT count(DISTINCT numero_controle_pncp) FROM silver.mudanca),
               (SELECT count(*) FROM silver.rejeitado),
               (SELECT count(*) FROM gold.alerta),
               (SELECT count(*) FROM gold.alerta WHERE notificado_em IS NULL)"
}
alertas_por_tipo() {
    consultar licitadiff_demo \
        "SELECT string_agg(tipo || '=' || n, ' ' ORDER BY tipo) FROM (SELECT tipo, count(*) n FROM gold.alerta GROUP BY tipo) t"
}
watermarks() {
    consultar licitadiff_demo \
        "SELECT string_agg(modalidade_id || '=' || data_coberta, ' ' ORDER BY modalidade_id) FROM controle.watermark"
}
eventos() { # tipo
    consultar licitadiff_demo \
        "SELECT count(*) FROM controle.evento_task WHERE run_id = '$RUN_ID' AND tipo = '$1'"
}

DIA_1="120|120|0|0|0|2|0"
DIA_2="130|146|16|15|1|16|0"
CAMPOS="contratações|versões|mudanças|alteradas|rejeitados|alertas|pendentes"

# --no-recreate: o teste não pode reiniciar serviços e interromper uma carga real em andamento.
docker compose up -d --no-recreate --wait --wait-timeout 300 postgres simulador airflow-apiserver airflow-scheduler airflow-dag-processor >/dev/null 2>&1 \
    || { echo "Os serviços não ficaram saudáveis. Veja: docker compose ps" >&2; exit 1; }

limpar_demo
executar dia_1 success
conferir "$CAMPOS" "$DIA_1" "$(contagens)"

executar dia_1 success
conferir "$CAMPOS (sem alteração)" "$DIA_1" "$(contagens)"

executar dia_2 success
conferir "$CAMPOS" "$DIA_2" "$(contagens)"
conferir "alertas por tipo" "encerramento=5 prazo=3 situacao=5 valor=3" "$(alertas_por_tipo)"

executar dia_2 success
conferir "$CAMPOS (sem alteração)" "$DIA_2" "$(contagens)"

antes=$(watermarks)
executar fora_do_ar failed
conferir "watermark inalterado" "$antes" "$(watermarks)"
conferir "$CAMPOS (sem alteração)" "$DIA_2" "$(contagens)"
conferir "terminou em até 120 s" "sim" "$([ "$DURACAO" -le 120 ] && echo sim || echo "não, $DURACAO s")"
conferir "retry e falha registrados pelos callbacks" "sim" \
    "$([ "$(eventos retry)" -ge 1 ] && [ "$(eventos falha)" -ge 1 ] && echo sim || echo não)"

limpar_demo
executar dia_1 success
executar instavel success
conferir "$CAMPOS" "$DIA_2" "$(contagens)"

echo
if [ "$falhas" -eq 0 ]; then
    echo "Smoke test aprovado em $SECONDS s."
else
    echo "Smoke test reprovado: $falhas verificação(ões) com falha." >&2
    exit 1
fi
