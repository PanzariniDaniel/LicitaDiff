-- Regras de alerta. A chave de deduplicação garante que cada fato gere um único alerta,
-- mesmo que a Silver seja reconstruída ou a execução seja repetida.
INSERT INTO gold.alerta (chave_dedupe, tipo, numero_controle_pncp, mensagem)
WITH candidatos AS (
    -- Situação passou a suspensa, revogada ou anulada.
    SELECT 'situacao:' || m.bronze_id AS chave_dedupe,
           'situacao' AS tipo,
           m.numero_controle_pncp,
           format('Situação mudou de "%%s" para "%%s".', m.valor_anterior, m.valor_novo) AS mensagem
    FROM silver.mudanca m
    JOIN silver.contratacao_versao v USING (bronze_id)
    WHERE m.campo = 'situacao' AND v.situacao_id IN (2, 3, 4)

    UNION ALL
    -- Encerramento alterado. Preencher uma data que não existia não é alteração.
    SELECT 'encerramento:' || m.bronze_id,
           'encerramento',
           m.numero_controle_pncp,
           format('Encerramento das propostas mudou de %%s para %%s.',
                  to_char(m.valor_anterior::timestamptz, 'DD/MM/YYYY HH24:MI'),
                  coalesce(to_char(m.valor_novo::timestamptz, 'DD/MM/YYYY HH24:MI'), 'não informado'))
    FROM silver.mudanca m
    WHERE m.campo = 'data_encerramento' AND m.valor_anterior IS NOT NULL

    UNION ALL
    -- Valor estimado variou além do limite, para mais ou para menos.
    SELECT 'valor:' || bronze_id,
           'valor',
           numero_controle_pncp,
           format('Valor estimado mudou de R$ %%s para R$ %%s (%%s%%%%).',
                  translate(to_char(anterior, 'FM999,999,999,999,999,990.00'), ',.', '.,'),
                  translate(to_char(novo, 'FM999,999,999,999,999,990.00'), ',.', '.,'),
                  translate(to_char(100 * (novo - anterior) / anterior, 'FMSG999999999990.0'), '.', ','))
    FROM (
        SELECT bronze_id, numero_controle_pncp,
               valor_anterior::numeric AS anterior, valor_novo::numeric AS novo
        FROM silver.mudanca WHERE campo = 'valor_estimado'
    ) v
    WHERE anterior > 0 AND novo > 0
      AND abs(novo - anterior) * 100 > %(variacao_pct)s::numeric * anterior

    UNION ALL
    -- Prazo encerra em até N dias. Uma nova data de encerramento gera um novo alerta.
    SELECT 'prazo:' || numero_controle_pncp || ':' || to_char(data_encerramento, 'YYYY-MM-DD"T"HH24:MI:SS'),
           'prazo',
           numero_controle_pncp,
           format('Prazo das propostas encerra em %%s.',
                  to_char(data_encerramento, 'DD/MM/YYYY HH24:MI'))
    FROM gold.prazos_abertos
    WHERE dias_restantes <= %(prazo_dias)s
)
SELECT chave_dedupe, tipo, numero_controle_pncp, mensagem
FROM candidatos
ORDER BY tipo, chave_dedupe
ON CONFLICT (chave_dedupe) DO NOTHING;
