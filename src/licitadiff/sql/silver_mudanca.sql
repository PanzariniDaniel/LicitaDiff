-- Compara cada versão com a anterior, campo a campo, para as chaves informadas.
-- Situação e modalidade são comparadas pelo código e exibidas pelo nome.
INSERT INTO silver.mudanca
    (bronze_id, campo, numero_controle_pncp, valor_anterior, valor_novo, alterado_em, observado_em)
WITH campos AS (
    SELECT v.bronze_id, v.numero_controle_pncp, v.data_atualizacao, v.observada_em,
           c.campo, c.comparado, c.exibido
    FROM silver.contratacao_versao v
    CROSS JOIN LATERAL (VALUES
        ('situacao',          v.situacao_id::text,   coalesce(v.situacao_nome, v.situacao_id::text)),
        ('modalidade',        v.modalidade_id::text, coalesce(v.modalidade_nome, v.modalidade_id::text)),
        ('objeto',            v.objeto,                 v.objeto),
        ('valor_estimado',    v.valor_estimado::text,   v.valor_estimado::text),
        ('valor_homologado',  v.valor_homologado::text, v.valor_homologado::text),
        ('data_abertura',     v.data_abertura::text,
            to_char(v.data_abertura, 'YYYY-MM-DD"T"HH24:MI:SSTZH:TZM')),
        ('data_encerramento', v.data_encerramento::text,
            to_char(v.data_encerramento, 'YYYY-MM-DD"T"HH24:MI:SSTZH:TZM'))
    ) AS c (campo, comparado, exibido)
    WHERE v.numero_controle_pncp = ANY(%(chaves)s)
),
com_anterior AS (
    SELECT *,
           lag(comparado) OVER ordem AS comparado_anterior,
           lag(exibido)   OVER ordem AS exibido_anterior,
           row_number()   OVER ordem AS posicao
    FROM campos
    WINDOW ordem AS (PARTITION BY numero_controle_pncp, campo ORDER BY data_atualizacao, bronze_id)
)
SELECT bronze_id, campo, numero_controle_pncp, exibido_anterior, exibido, data_atualizacao, observada_em
FROM com_anterior
WHERE posicao > 1
  AND comparado IS DISTINCT FROM comparado_anterior;
