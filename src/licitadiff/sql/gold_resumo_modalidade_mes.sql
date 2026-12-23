-- Mês de publicação, no horário de Brasília (fuso da conexão).
INSERT INTO gold.resumo_modalidade_mes
    (mes, modalidade_id, modalidade_nome, quantidade, valor_estimado,
     participacao_quantidade_pct, participacao_valor_pct)
WITH por_modalidade AS (
    SELECT date_trunc('month', data_publicacao)::date AS mes,
           modalidade_id,
           max(modalidade_nome) AS modalidade_nome,
           count(*) AS quantidade,
           coalesce(sum(valor_estimado), 0) AS valor_estimado
    FROM silver.contratacao
    GROUP BY 1, 2
)
SELECT mes, modalidade_id, modalidade_nome, quantidade, valor_estimado,
       round(100 * quantidade / sum(quantidade) OVER (PARTITION BY mes), 2),
       round(100 * valor_estimado / nullif(sum(valor_estimado) OVER (PARTITION BY mes), 0), 2)
FROM por_modalidade;
