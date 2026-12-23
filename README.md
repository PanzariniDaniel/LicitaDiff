# LicitaDiff

**O que mudou nas licitações públicas, quando mudou e qual era o valor anterior.**

Projeto final da disciplina de Orquestração de Workflows (pós-graduação em Engenharia de IA e MLOps).
Combina os temas CDC (4.1) e arquitetura Medalhão (4.2).

## Problema

Licitações publicadas no Portal Nacional de Contratações Públicas (PNCP) mudam depois da publicação:
prazos são prorrogados, valores são corrigidos, processos são suspensos, revogados ou anulados.
Uma consulta comum mostra o estado atual. O histórico do portal registra que houve uma retificação e
quando, mas não qual campo mudou nem qual era o valor anterior. Gestores, fornecedores e órgãos de
controle precisam acompanhar isso manualmente.

## O que o pipeline entrega

- Captura incremental das contratações novas ou alteradas de uma UF (padrão: Espírito Santo).
- Todas as versões observadas, guardadas como vieram da API.
- Histórico campo a campo: situação, valor estimado, valor homologado, abertura e encerramento das
  propostas, objeto e modalidade.
- Indicadores por órgão e por modalidade e mês, diferença entre estimado e homologado e prazos em aberto.
- Alertas sem duplicidade, com um resumo por execução no log ou em um webhook.
- Um dashboard somente leitura.

Os alertas são sinais para acompanhamento. Uma mudança em uma contratação é parte normal do processo
e não indica irregularidade.

## Arquitetura

```mermaid
flowchart LR
    api[API do PNCP] --> bronze
    sim[Simulador<br/>dados sintéticos] --> bronze
    subgraph pg[PostgreSQL 16]
        bronze[(Bronze<br/>versões brutas)] --> silver[(Silver<br/>versões tipadas<br/>e mudanças)]
        silver --> gold[(Gold<br/>indicadores<br/>e alertas)]
        controle[(Controle<br/>watermark e execuções)]
    end
    bronze -.-> controle
    gold --> notifica[Log ou webhook]
    gold --> dash[Dashboard Streamlit]
    silver --> dash
    controle --> dash
    airflow[[Airflow 3]] -. orquestra .-> pg
```

Uma fábrica em [`dags/licitadiff_pncp.py`](dags/licitadiff_pncp.py) gera duas DAGs com o mesmo código:

| DAG | Fonte | Banco | Disparo |
|---|---|---|---|
| `licitadiff_pncp` | API real | `licitadiff` | A cada 6 horas, no minuto 17 |
| `licitadiff_pncp_demo` | Simulador | `licitadiff_demo` | Manual, com o parâmetro `cenario` |

```mermaid
flowchart LR
    a[preparar_banco] --> b[verificar_fonte] --> c[listar_modalidades]
    c --> d["ingerir_bronze<br/>(uma por modalidade)"]
    d --> e[transformar_silver] --> f[validar_qualidade] --> g["gold<br/>(4 tabelas)"]
    g --> h[gerar_alertas] --> i[notificar] --> j[consolidar_execucao]
    d --> j
```

## Como rodar

### Pré-requisitos

- Docker com Compose v2 (testado com Docker 29.6 e Compose 5.3).
- Cerca de 4 GB de memória para o Docker e 6 GB de disco. Em repouso, os serviços usam cerca de 1,2 GB.
- Portas 8080 e 8501 livres. Internet, para baixar as imagens e consultar o PNCP.

Não é preciso criar `.env` nem instalar Python.

### Subir

```bash
docker compose up -d --build
```

A primeira vez baixa as imagens e instala as dependências. Quando `docker compose ps` mostrar os
serviços como `healthy`:

- Airflow: http://localhost:8080 (sem senha, apenas local)
- Dashboard: http://localhost:8501

Subir o projeto **não** dispara a carga real: a primeira execução é manual ou no próximo horário agendado.

### Roteiro da demonstração

Pela interface do Airflow (botão de disparo da DAG, escolhendo o `cenario`) ou pelos comandos abaixo.
Espere cada execução terminar antes de disparar a próxima.

**1. Carga inicial sintética** (120 contratações, cerca de 15 s):

```bash
docker compose exec airflow-scheduler airflow dags trigger licitadiff_pncp_demo --conf '{"cenario": "dia_1"}'
```

**2. Dia seguinte** (10 novas, 15 alteradas, 1 registro inválido e os quatro tipos de alerta):

```bash
docker compose exec airflow-scheduler airflow dags trigger licitadiff_pncp_demo --conf '{"cenario": "dia_2"}'
```

Abra o dashboard, escolha o banco de demonstração e veja a linha do tempo das mudanças.

**3. Repetir o `dia_2`:** as contagens não mudam e nenhum alerta se repete.

**4. Fonte instável e fora do ar:**

| `cenario` | Resultado esperado |
|---|---|
| `instavel` | Recebe 429 e 500 no caminho, repete as chamadas e termina com sucesso |
| `fora_do_ar` | **Falha, de propósito** (cerca de 50 s). O watermark não avança e o dashboard avisa |

**5. Dados reais do PNCP** (alguns minutos, há pelo menos 3 s entre chamadas):

```bash
docker compose exec airflow-scheduler airflow dags trigger licitadiff_pncp
```

O andamento, página a página, aparece no log de `ingerir_bronze`.

### Contagens esperadas na demonstração

| Depois de | Contratações | Versões | Mudanças | Rejeitados | Alertas |
|---|---:|---:|---:|---:|---:|
| `dia_1` (uma ou duas vezes) | 120 | 120 | 0 | 0 | 2 |
| `dia_2` (uma ou duas vezes) | 130 | 146 | 16 | 1 | 16 |

### Tempo e volume observados com dados reais

Em 22/12/2026, ES, modalidades 4, 6, 8 e 9, janela de 7 dias:

| Execução | Páginas | Registros lidos | Versões novas | Duração |
|---|---:|---:|---:|---:|
| Carga inicial | 29 | 1.301 | 1.301 | 3 min 18 s |
| Incremental, logo em seguida | 11 | 460 | 0 | 2 min 28 s |
| Incremental, 40 minutos depois | 11 | 460 | 0 | 1 min 1 s |

Os tempos dependem da latência da API: outra carga inicial, no mesmo dia e com o mesmo volume, levou
7 min 27 s. Nas execuções incrementais nada havia mudado no PNCP, e nenhuma versão foi criada.

### Testes

```bash
make test     # ou: docker compose run --rm testes
```

```bash
make smoke    # os quatro cenários pelo Airflow, cerca de 3 min; apaga o licitadiff_demo
```

Para parar, sem perder os dados: `docker compose down`. Para apagar tudo, inclusive os dados:
`docker compose down -v`.

### Configuração

Tudo por variável de ambiente, com padrões no [`docker-compose.yml`](docker-compose.yml). Para mudar,
copie [`.env.example`](.env.example) para `.env` e rode `docker compose up -d`. As principais são
`PNCP_UF`, `PNCP_MODALIDADES`, `ALERTA_VARIACAO_VALOR_PCT`, `ALERTA_PRAZO_DIAS` e `ALERTA_WEBHOOK_URL`.

## Ferramentas e justificativas

| Ferramenta | Por que |
|---|---|
| Apache Airflow 3 | Pipeline em lote, periódico e com dependências fixas. Histórico, pools e mapeamento de tasks são centrais aqui |
| `LocalExecutor` | Uma máquina e pouco paralelismo, limitado de propósito pela API. Celery e Redis não trariam ganho |
| PostgreSQL 16 | `jsonb`, chaves únicas, transações e funções de janela resolvem idempotência e detecção de mudanças |
| SQL puro, sem ORM nem pandas | As regras da Silver e da Gold ficam visíveis e testáveis |
| `httpx` e `tenacity` | Timeout, backoff com jitter e respeito a `Retry-After` |
| `pydantic` | Valida e tipa cada registro; o inválido vai para `silver.rejeitado` sem derrubar o lote |
| FastAPI (simulador) | A demonstração não depende da API estar no ar nem de esperar mudanças reais |
| Streamlit | Uma página de leitura com pouco código |
| Docker Compose | Um comando sobe tudo, igual em qualquer máquina |

## Requisitos mínimos e onde estão

| Requisito | Como é atendido | Onde |
|---|---|---|
| Orquestrador | Airflow 3, duas DAGs de uma fábrica | [`dags/licitadiff_pncp.py`](dags/licitadiff_pncp.py) |
| Dockerizado | `docker compose up` em um clone limpo | [`docker-compose.yml`](docker-compose.yml), [`airflow/Dockerfile`](airflow/Dockerfile) |
| Agendamento | Cron `17 */6 * * *` na DAG principal | [`dags/licitadiff_pncp.py`](dags/licitadiff_pncp.py) (`A_CADA_6_HORAS`) |
| Resiliência | Retry HTTP e de task, callbacks e isolamento por modalidade | [`pncp/cliente.py`](src/licitadiff/pncp/cliente.py), [`callbacks.py`](src/licitadiff/callbacks.py), [`dags/`](dags/licitadiff_pncp.py) |
| Idempotência | Hash na Bronze, recomputação por chave, Gold transacional e chave única nos alertas | [`bronze.py`](src/licitadiff/bronze.py), [`silver.py`](src/licitadiff/silver.py), [`gold.py`](src/licitadiff/gold.py), [`sql/alertas.sql`](src/licitadiff/sql/alertas.sql) |
| Modularidade | Lógica no pacote, DAGs só encadeiam | [`src/licitadiff/`](src/licitadiff/) |
| Persistência | PostgreSQL com schemas `controle`, `bronze`, `silver` e `gold` | [`sql/esquema.sql`](src/licitadiff/sql/esquema.sql) |
| Observabilidade | Interface do Airflow, logs e tabelas de controle | [`controle.py`](src/licitadiff/controle.py), [`callbacks.py`](src/licitadiff/callbacks.py), [`dashboard/`](dashboard/app.py) |
| Documentação | Este README e os documentos em `docs/` | [`docs/`](docs/) |

## Decisões técnicas

Detalhes, com a alternativa descartada e a consequência de cada uma, em [`docs/DECISOES.md`](docs/DECISOES.md).

- **Watermark próprio, não `data_interval`:** qualquer execução retoma do ponto certo, e uma falha não deixa buraco.
- **Sobreposição mais hash:** a API filtra por dia, então o último dia é relido; a repetição não vira versão.
- **Watermark só avança com o bloco completo,** na mesma transação da última página.
- **Silver recomputada por chave:** o resultado não depende da ordem de chegada e pode ser reconstruído da Bronze.
- **Falha parcial processa o restante, mas termina como falha:** os dados avançam e o problema aparece.
- **Simulador ao lado da API real:** a mesma DAG roda nas duas fontes.
- **UF escolhida pelo volume:** São Paulo levaria cerca de 26 min na carga inicial; Espírito Santo, cerca de 4.

O contrato observado da API está em [`docs/API_PNCP.md`](docs/API_PNCP.md).

## Solução de problemas

| Sintoma | O que fazer |
|---|---|
| Porta 8080 ou 8501 ocupada | Defina `AIRFLOW_PORT` ou `DASHBOARD_PORT` no `.env` e suba de novo |
| DAGs não aparecem logo após subir | Espere o `airflow-dag-processor` ficar `healthy` e atualize a página |
| Serviços reiniciando | Aumente a memória do Docker; veja `docker compose logs` |
| `ingerir_bronze` falha com 429 ou 500 | A API é compartilhada. Espere e dispare de novo, ou aumente `PNCP_INTERVALO_SEGUNDOS` |
| `/atualizacao` fora do ar por muito tempo | `PNCP_ENDPOINT=publicacao` captura publicações novas, sem avançar o watermark |
| "PNCP_UF=..., mas o banco já tem dados de ..." | Volte à UF anterior ou limpe os bancos (abaixo) |
| Mudei uma senha no `.env` e nada conecta | Senhas só valem na criação do volume: `docker compose down -v` |

**Reconstruir a Silver a partir da Bronze.** Esvazie as quatro tabelas e dispare a DAG do banco
correspondente. O resultado é idêntico, e nenhum alerta se repete:

```bash
docker compose exec postgres psql -U postgres -d licitadiff_demo -c "TRUNCATE silver.mudanca, silver.contratacao, silver.contratacao_versao, silver.rejeitado"
```

**Trocar de UF.** Um banco guarda uma única UF. Defina a nova `PNCP_UF` no `.env`, **apague os dados
já carregados** (não há como desfazer) e rode `docker compose up -d`:

```bash
docker compose exec postgres psql -U postgres -d licitadiff -c "DROP SCHEMA IF EXISTS controle, bronze, silver, gold CASCADE"
```

```bash
docker compose exec postgres psql -U postgres -d licitadiff_demo -c "DROP SCHEMA IF EXISTS controle, bronze, silver, gold CASCADE"
```

## Limitações e próximos passos

- Cobre contratações. Contratos, atas e itens ficam de fora.
- Só vê mudanças a partir da primeira captura, e apenas o estado entre uma captura e outra: duas
  alterações no mesmo intervalo aparecem como uma.
- Com dados reais, a detecção de mudanças ainda não foi observada: nada mudou entre as capturas feitas.
  Ela é verificada pelos testes e pelo simulador.
- A API ordena pela data de atualização. Um registro alterado durante a paginação pode escapar; a
  sobreposição reduz, mas não elimina, essa chance.
- A Gold é bloqueada se 5% ou mais do lote for rejeitado, a partir de dois registros. Os alertas daquela
  execução ficam para a seguinte.
- A diferença entre estimado e homologado não equivale a economia: o homologado pode ser parcial.
- O webhook foi testado com um substituto, e o tratamento de 429 e 500, com o simulador e os testes.
- Sem autenticação: as portas são publicadas só em `127.0.0.1`.

Próximos passos: acompanhar os contratos originados das contratações e, com histórico suficiente,
prever atrasos e prorrogações.

## Vídeo

[Assistir ao vídeo no Google Drive](https://drive.google.com/file/d/1IHW6-2LqDogjIH-RGaylJZtbNyeLAU_3/view?usp=sharing)

Acesso: o vídeo deve ser aberto pelo link, sem pedir permissão. Se o repositório for privado, o acesso
é liberado ao usuário `reinaldocm-prof`.
