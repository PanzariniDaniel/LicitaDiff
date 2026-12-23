-- Divulgadas (situação 1) que encerram na data de referência ou depois dela.
INSERT INTO gold.prazos_abertos
    (numero_controle_pncp, orgao_cnpj, orgao_razao_social, modalidade_id, modalidade_nome,
     objeto, valor_estimado, data_encerramento, dias_restantes, data_referencia)
SELECT numero_controle_pncp, orgao_cnpj, orgao_razao_social, modalidade_id, modalidade_nome,
       objeto, valor_estimado, data_encerramento,
       data_encerramento::date - %(data_referencia)s::date,
       %(data_referencia)s
FROM silver.contratacao
WHERE situacao_id = 1
  AND data_encerramento::date >= %(data_referencia)s::date;
