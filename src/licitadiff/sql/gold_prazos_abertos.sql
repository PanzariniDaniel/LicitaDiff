-- Divulgadas (situação 1) que ainda não encerraram no instante de referência.
INSERT INTO gold.prazos_abertos
    (numero_controle_pncp, orgao_cnpj, orgao_razao_social, modalidade_id, modalidade_nome,
     objeto, valor_estimado, data_encerramento, dias_restantes, data_referencia)
SELECT numero_controle_pncp, orgao_cnpj, orgao_razao_social, modalidade_id, modalidade_nome,
       objeto, valor_estimado, data_encerramento,
       data_encerramento::date - %(instante_referencia)s::date,
       %(instante_referencia)s::date
FROM silver.contratacao
WHERE situacao_id = 1
  AND data_encerramento >= %(instante_referencia)s;
