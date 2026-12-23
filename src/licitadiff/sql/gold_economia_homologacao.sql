-- Zero ou nulo significa "não informado", então só entram registros com os dois valores.
INSERT INTO gold.economia_homologacao
    (numero_controle_pncp, orgao_cnpj, orgao_razao_social, modalidade_id,
     valor_estimado, valor_homologado, diferenca, diferenca_pct)
SELECT numero_controle_pncp, orgao_cnpj, orgao_razao_social, modalidade_id,
       valor_estimado, valor_homologado,
       valor_estimado - valor_homologado,
       round(100 * (valor_estimado - valor_homologado) / valor_estimado, 2)
FROM silver.contratacao
WHERE valor_estimado > 0 AND valor_homologado > 0;
