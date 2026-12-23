# Roteiro do pitch (7 a 8 minutos)

## Antes de gravar

1. Subir o projeto e esperar os serviços ficarem `healthy`: `docker compose up -d`.
2. Ter a carga real já feita (`licitadiff_pncp`, alguns minutos).
3. Zerar a demonstração, para o `dia_1` começar do nada (apaga só dados sintéticos):

```bash
docker compose exec postgres psql -U postgres -d licitadiff_demo -c "DROP SCHEMA IF EXISTS controle, bronze, silver, gold CASCADE"
```

4. Abas abertas: Airflow (http://localhost:8080), dashboard (http://localhost:8501), o README
   (diagrama) e um terminal na pasta do projeto, com fonte grande.

## Blocos

| Tempo | Bloco | Na tela |
|---|---|---|
| 0:00 a 1:00 | Problema | Título do README ou uma contratação no portal do PNCP |
| 1:00 a 2:30 | Arquitetura | Diagramas do README e grafo da DAG |
| 2:30 a 6:00 | Demonstração | Airflow, dashboard e terminal |
| 6:00 a 7:30 | Decisões | `docs/DECISOES.md` |
| 7:30 a 8:00 | Encerramento | Dashboard |

### 1. Problema (1 min)

> "Uma licitação publicada no PNCP muda depois: o prazo é prorrogado, o valor é corrigido, o processo
> é suspenso. O portal mostra como ela está hoje e registra que houve uma retificação, mas não qual
> campo mudou nem qual era o valor anterior. O LicitaDiff guarda cada versão e responde isso."

### 2. Arquitetura (1,5 min)

> "A API do PNCP, ou um simulador, alimenta três camadas no PostgreSQL. A Bronze guarda tudo como
> veio e nunca é alterada. A Silver tipa e compara as versões. A Gold calcula indicadores e alertas."

Abrir o grafo de `licitadiff_pncp` no Airflow.

> "Uma task por modalidade: se uma falhar, as outras seguem. O pool de um slot garante uma chamada
> por vez, porque a API é pública e compartilhada."

### 3. Demonstração (3,5 min)

**Carga inicial** (cerca de 15 s):

```bash
docker compose exec airflow-scheduler airflow dags trigger licitadiff_pncp_demo --conf '{"cenario": "dia_1"}'
```

No dashboard, banco de demonstração: 120 contratações, nenhuma mudança.

> "Esses dados são sintéticos, e o dashboard avisa."

**Dia seguinte:**

```bash
docker compose exec airflow-scheduler airflow dags trigger licitadiff_pncp_demo --conf '{"cenario": "dia_2"}'
```

Mostrar 130 contratações, 16 mudanças e 16 alertas. Na linha do tempo, filtrar o campo
"Valor estimado" e ler um valor anterior e um novo.

> "Havia um registro inválido no lote. Ele foi para a tabela de rejeitados e o resto seguiu."

**Reexecução:** disparar `dia_2` de novo. As contagens não mudam.

> "Rodar duas vezes não duplica nada: hash na Bronze e chave única nos alertas."

**Falha:**

```bash
docker compose exec airflow-scheduler airflow dags trigger licitadiff_pncp_demo --conf '{"cenario": "fora_do_ar"}'
```

Enquanto roda (cerca de 50 s), passar aos dados reais. Voltar e mostrar a execução vermelha, o log com
as tentativas e, no dashboard, o aviso da falha com o watermark inalterado.

> "A falha é o esperado. O watermark não avançou, então a próxima execução cobre o período."

**Dados reais:** banco `licitadiff` no dashboard: watermarks, volume por modalidade e prazos em aberto.

> "Na primeira carga real foram 1.301 contratações do Espírito Santo em 3 minutos. A segunda leu 460
> registros e não criou nenhuma versão, porque nada tinha mudado."

Se houver mudanças reais acumuladas pelas execuções agendadas, mostrar uma na linha do tempo. Se não
houver, dizer isso.

### 4. Decisões (1,5 min)

> "Três escolhas sustentam o resultado. Um: o watermark é meu, por modalidade, e só avança com o bloco
> completo. Dois: a Silver é recalculada por chave, então a ordem de chegada não importa. Três: uma
> falha parcial processa o resto, mas a execução termina vermelha."

### 5. Encerramento (30 s)

> "O próximo passo é acompanhar os contratos e, com histórico, prever prorrogações. Alertas aqui são
> sinais de acompanhamento: mudar faz parte do processo."

## Perguntas prováveis

**1. O que acontece se a task cair no meio da paginação?**
O watermark só avança na transação da última página do bloco (`bronze._gravar`). No retry, o bloco é
relido e o `ON CONFLICT DO NOTHING` sobre `(numero_controle_pncp, payload_hash)` descarta o que já
estava gravado.

**2. Por que não usar `data_interval` do Airflow?**
A janela vem de `controle.watermark`. Com `data_interval`, uma execução com falha deixaria um período
que a seguinte não cobriria, e um disparo manual teria um intervalo sem sentido.

**3. E se a mesma contratação voltar ao valor antigo (A, B, A)?**
São três versões, porque a data de atualização entra no hash (`test_a_b_a_gera_tres_versoes`, em
`tests/test_bronze.py`), e duas mudanças: a situação que vai e volta em `test_mudancas_campo_a_campo`,
em `tests/test_silver.py`.

**4. E se as versões chegarem fora de ordem?**
`silver.recalcular` apaga a Silver daquela chave e a recria de todas as versões da Bronze, ordenadas
por `(data_atualizacao, bronze_id)`, com `LAG` em `sql/silver_mudanca.sql`. Os testes conferem que as
seis ordens de três versões dão o mesmo resultado.

**5. Como um alerta não se repete?**
Cada um tem uma `chave_dedupe` única em `gold.alerta`, formada pelo tipo e pela versão que causou a
mudança (no prazo, pela contratação e data de encerramento). Reconstruir tudo gera as mesmas chaves.

**6. Como a falha de uma modalidade é tratada?**
`ingerir_bronze` é mapeada por modalidade. `transformar_silver` usa `all_done`, e
`consolidar_execucao` lê `controle.execucao_ingestao` e falha se alguma não terminou com sucesso.

**7. Quais erros são repetidos e quais não?**
429, 5xx, timeout e erro de rede são repetidos pelo `tenacity`, com backoff, jitter e `Retry-After`,
e depois pelo retry da task. Outros status, como 400 e 422, viram `ErroDefinitivo`, que a DAG converte
em `AirflowFailException`. A qualidade reprovada também não é repetida.

**Se perguntarem: "o PNCP já não tem um histórico?"**
Tem. Ele registra o tipo do evento, a data e, às vezes, uma justificativa, mas não o campo alterado nem
o valor anterior. Também é consultado uma contratação por vez, sem alertas.

**8. Isso escala para o país todo?**
Do jeito atual, não sem ajustes. São Paulo sozinho tem 246 páginas em 7 dias, cerca de 26 minutos com o
intervalo de 3 s, que é o que limita. O banco guarda uma UF. Para o país, seria preciso aceitar várias
UFs, particionar a Bronze e respeitar o mesmo limite de chamadas, o que alonga a carga.
