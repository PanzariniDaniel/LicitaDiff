-- Chaves com alguma versão da Bronze ainda não processada.
SELECT DISTINCT b.numero_controle_pncp
FROM bronze.contratacao_raw b
WHERE NOT EXISTS (SELECT 1 FROM silver.contratacao_versao v WHERE v.bronze_id = b.id)
  AND NOT EXISTS (SELECT 1 FROM silver.rejeitado r WHERE r.bronze_id = b.id)
ORDER BY b.numero_controle_pncp
LIMIT %(limite)s;
