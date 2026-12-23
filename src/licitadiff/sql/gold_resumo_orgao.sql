INSERT INTO gold.resumo_orgao
    (orgao_cnpj, orgao_razao_social, quantidade, valor_estimado, valor_homologado, mudancas)
SELECT c.orgao_cnpj,
       -- O nome pode variar entre registros: vale o mais recente.
       (array_agg(c.orgao_razao_social ORDER BY c.data_atualizacao DESC, c.bronze_id DESC))[1],
       count(*),
       coalesce(sum(c.valor_estimado), 0),
       coalesce(sum(c.valor_homologado), 0),
       coalesce(sum(m.quantidade), 0)
FROM silver.contratacao c
LEFT JOIN (
    SELECT numero_controle_pncp, count(*) AS quantidade
    FROM silver.mudanca GROUP BY numero_controle_pncp
) m USING (numero_controle_pncp)
GROUP BY c.orgao_cnpj;
