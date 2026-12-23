-- Uma linha por verificação, com o número de registros que a violam.
SELECT 'chave nula em silver.contratacao' AS verificacao, count(*) AS violacoes
FROM silver.contratacao WHERE numero_controle_pncp IS NULL
UNION ALL
SELECT 'chave duplicada em silver.contratacao', count(*)
FROM (SELECT 1 FROM silver.contratacao GROUP BY numero_controle_pncp HAVING count(*) > 1) d
UNION ALL
SELECT 'valor negativo em silver.contratacao', count(*)
FROM silver.contratacao WHERE valor_estimado < 0 OR valor_homologado < 0
UNION ALL
SELECT 'UF diferente da configurada (' || %(uf)s || ')', count(*)
FROM silver.contratacao WHERE uf IS DISTINCT FROM %(uf)s;
