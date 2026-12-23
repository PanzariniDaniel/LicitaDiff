-- UF dos dados já carregados. Sem linhas quando a Bronze está vazia.
SELECT payload #>> '{unidadeOrgao,ufSigla}'
FROM bronze.contratacao_raw
WHERE payload #>> '{unidadeOrgao,ufSigla}' IS NOT NULL
ORDER BY id
LIMIT 1;
