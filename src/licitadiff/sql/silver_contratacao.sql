-- Estado atual: a versão mais recente de cada chave informada.
INSERT INTO silver.contratacao
SELECT DISTINCT ON (numero_controle_pncp) *
FROM silver.contratacao_versao
WHERE numero_controle_pncp = ANY(%(chaves)s)
ORDER BY numero_controle_pncp, data_atualizacao DESC, bronze_id DESC;
