-- Estrutura do banco. Pode ser executado várias vezes sem efeito colateral.

CREATE SCHEMA IF NOT EXISTS controle;
CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;

-- ---------------------------------------------------------------- controle

-- Última data completamente coberta em cada modalidade.
CREATE TABLE IF NOT EXISTS controle.watermark (
    modalidade_id integer PRIMARY KEY,
    data_coberta  date        NOT NULL,
    atualizado_em timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS controle.execucao_ingestao (
    run_id        text        NOT NULL,
    modalidade_id integer     NOT NULL,
    janela_inicio date        NOT NULL,
    janela_fim    date        NOT NULL,
    status        text        NOT NULL CHECK (status IN ('em_andamento', 'sucesso', 'falha')),
    paginas       integer     NOT NULL DEFAULT 0,
    lidos         integer     NOT NULL DEFAULT 0,
    novos         integer     NOT NULL DEFAULT 0,
    erro          text,
    iniciado_em   timestamptz NOT NULL DEFAULT now(),
    finalizado_em timestamptz,
    PRIMARY KEY (run_id, modalidade_id)
);

-- Gravada pelos callbacks de retry e de falha das tasks.
CREATE TABLE IF NOT EXISTS controle.evento_task (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tipo         text        NOT NULL CHECK (tipo IN ('retry', 'falha')),
    dag_id       text        NOT NULL,
    run_id       text        NOT NULL,
    task_id      text        NOT NULL,
    map_index    integer     NOT NULL,
    tentativa    integer     NOT NULL,
    erro         text,
    ocorrido_em  timestamptz NOT NULL DEFAULT now()
);

-- ------------------------------------------------------------------ bronze

-- Todas as versões observadas, como vieram da API. Append-only.
CREATE TABLE IF NOT EXISTS bronze.contratacao_raw (
    id                   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    numero_controle_pncp text        NOT NULL,
    payload              jsonb       NOT NULL,
    payload_hash         text        NOT NULL,
    modalidade_id        integer     NOT NULL,
    run_id               text        NOT NULL,
    ingerido_em          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (numero_controle_pncp, payload_hash)
);
CREATE INDEX IF NOT EXISTS contratacao_raw_run_id ON bronze.contratacao_raw (run_id);

-- ------------------------------------------------------------------ silver

-- Uma linha tipada por versão válida da Bronze.
CREATE TABLE IF NOT EXISTS silver.contratacao_versao (
    bronze_id            bigint PRIMARY KEY REFERENCES bronze.contratacao_raw (id),
    numero_controle_pncp text        NOT NULL,
    ano_compra           integer,
    sequencial_compra    integer,
    numero_compra        text,
    processo             text,
    modalidade_id        integer     NOT NULL,
    modalidade_nome      text,
    situacao_id          integer     NOT NULL,
    situacao_nome        text,
    objeto               text        NOT NULL,
    srp                  boolean,
    valor_estimado       numeric(18, 2),
    valor_homologado     numeric(18, 2),
    data_abertura        timestamptz,
    data_encerramento    timestamptz,
    data_publicacao      timestamptz NOT NULL,
    data_atualizacao     timestamptz NOT NULL,
    orgao_cnpj           text        NOT NULL,
    orgao_razao_social   text,
    orgao_esfera         text,
    orgao_poder          text,
    unidade_nome         text,
    municipio_nome       text,
    municipio_ibge       text,
    uf                   text,
    link_sistema_origem  text,
    observada_em         timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS contratacao_versao_ordem
    ON silver.contratacao_versao (numero_controle_pncp, data_atualizacao, bronze_id);

-- Estado atual: a última versão de cada contratação.
CREATE TABLE IF NOT EXISTS silver.contratacao (
    LIKE silver.contratacao_versao,
    PRIMARY KEY (numero_controle_pncp)
);

-- Uma linha por campo alterado entre duas versões consecutivas.
CREATE TABLE IF NOT EXISTS silver.mudanca (
    bronze_id            bigint      NOT NULL REFERENCES bronze.contratacao_raw (id),
    campo                text        NOT NULL,
    numero_controle_pncp text        NOT NULL,
    valor_anterior       text,
    valor_novo           text,
    alterado_em          timestamptz NOT NULL,
    observado_em         timestamptz NOT NULL,
    PRIMARY KEY (bronze_id, campo)
);
CREATE INDEX IF NOT EXISTS mudanca_contratacao ON silver.mudanca (numero_controle_pncp);

-- Versões que não passaram na validação, com o motivo.
CREATE TABLE IF NOT EXISTS silver.rejeitado (
    bronze_id            bigint PRIMARY KEY REFERENCES bronze.contratacao_raw (id),
    numero_controle_pncp text        NOT NULL,
    motivo               text        NOT NULL,
    observado_em         timestamptz NOT NULL
);

-- -------------------------------------------------------------------- gold

CREATE TABLE IF NOT EXISTS gold.resumo_orgao (
    orgao_cnpj         text PRIMARY KEY,
    orgao_razao_social text,
    quantidade         integer        NOT NULL,
    valor_estimado     numeric(20, 2) NOT NULL,
    valor_homologado   numeric(20, 2) NOT NULL,
    mudancas           integer        NOT NULL
);

CREATE TABLE IF NOT EXISTS gold.resumo_modalidade_mes (
    mes                         date           NOT NULL,
    modalidade_id               integer        NOT NULL,
    modalidade_nome             text,
    quantidade                  integer        NOT NULL,
    valor_estimado              numeric(20, 2) NOT NULL,
    participacao_quantidade_pct numeric(5, 2)  NOT NULL,
    participacao_valor_pct      numeric(5, 2),
    PRIMARY KEY (mes, modalidade_id)
);

-- O homologado pode ser parcial: a diferença não equivale automaticamente a economia.
CREATE TABLE IF NOT EXISTS gold.economia_homologacao (
    numero_controle_pncp text PRIMARY KEY,
    orgao_cnpj           text           NOT NULL,
    orgao_razao_social   text,
    modalidade_id        integer        NOT NULL,
    valor_estimado       numeric(18, 2) NOT NULL,
    valor_homologado     numeric(18, 2) NOT NULL,
    diferenca            numeric(18, 2) NOT NULL,
    diferenca_pct        numeric        NOT NULL
);

CREATE TABLE IF NOT EXISTS gold.prazos_abertos (
    numero_controle_pncp text PRIMARY KEY,
    orgao_cnpj           text        NOT NULL,
    orgao_razao_social   text,
    modalidade_id        integer     NOT NULL,
    modalidade_nome      text,
    objeto               text        NOT NULL,
    valor_estimado       numeric(18, 2),
    data_encerramento    timestamptz NOT NULL,
    dias_restantes       integer     NOT NULL,
    data_referencia      date        NOT NULL
);

CREATE TABLE IF NOT EXISTS gold.alerta (
    id                   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    chave_dedupe         text        NOT NULL UNIQUE,
    tipo                 text        NOT NULL,
    numero_controle_pncp text        NOT NULL,
    mensagem             text        NOT NULL,
    criado_em            timestamptz NOT NULL DEFAULT now(),
    notificado_em        timestamptz
);
