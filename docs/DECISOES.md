# Decisões técnicas

Cada decisão traz contexto, escolha, alternativa descartada e consequência.
A parte 1 reúne as decisões de arquitetura; a parte 2, os pontos resolvidos na revisão da especificação.

## Parte 1: arquitetura

### D01. UF monitorada: Espírito Santo

- **Contexto:** a carga inicial precisa caber em 20 minutos. Medição de 22/12/2026: SP tem 246 páginas
  e latência média de 3,4 s; ES tem 29 páginas e 5,6 s. Com 3 s entre chamadas, SP levaria cerca de
  26 min e ES cerca de 4 min.
- **Escolha:** `PNCP_UF=ES`, com `CARGA_INICIAL_DIAS=7`.
- **Alternativa descartada:** SP com janela menor. Perderia histórico logo na primeira carga.
- **Consequência:** a UF é configurável, mas trocá-la exige limpar o banco (ver D13).

### D02. Apache Airflow, e não Prefect

- **Contexto:** o pipeline é em lote, periódico e tem dependências fixas entre camadas.
- **Escolha:** Airflow 3. Histórico de execuções, pools e mapeamento de tasks são centrais aqui: o pool
  limita a pressão sobre a API e o mapeamento isola cada modalidade. O autor também já trabalha em uma
  empresa com projetos em Airflow.
- **Alternativa descartada:** Prefect, mais leve para subir, mas cujo ponto forte (fluxos dinâmicos em
  Python) não é necessário neste caso.
- **Consequência:** mais serviços no compose e mais memória, em troca de uma operação mais visível.

### D03. Watermark próprio, e não `data_interval`

- **Contexto:** no Airflow 3, o cron não garante um intervalo de dados útil, e uma execução que falha
  deixaria um buraco que a seguinte não cobriria.
- **Escolha:** tabela `controle.watermark`, por modalidade.
- **Alternativa descartada:** derivar a janela de `data_interval_start` e `data_interval_end`.
- **Consequência:** qualquer execução, manual ou agendada, retoma do ponto certo. Em troca, reprocessar
  um período antigo exige recuar o watermark.

### D04. Watermark com sobreposição, mais hash

- **Contexto:** a API filtra por dia, não por instante. O último dia lido está quase sempre incompleto.
- **Escolha:** reler `SOBREPOSICAO_DIAS` e descartar repetições por `UNIQUE (numero_controle_pncp, payload_hash)`.
- **Alternativa descartada:** guardar o último instante visto e filtrar no cliente. Perderia registros
  com o mesmo instante e dependeria da ordenação, que não é documentada.
- **Consequência:** algumas páginas são lidas de novo a cada execução, sem criar linhas.

### D05. Recomputação por chave na Silver, e não upsert simples

- **Contexto:** versões podem chegar fora de ordem, e o histórico de mudanças depende da ordem.
- **Escolha:** para cada chave com versão nova, apagar e recriar tudo a partir da Bronze, na mesma transação.
- **Alternativa descartada:** comparar a versão nova só com o estado atual. É mais barato, mas uma versão
  atrasada geraria uma mudança errada, sem correção posterior.
- **Consequência:** o resultado independe da ordem de chegada, e a Silver é descartável.

### D06. PostgreSQL, e não data lake

- **Contexto:** são milhares de registros por semana, em uma única máquina.
- **Escolha:** PostgreSQL 16 para as três camadas. `jsonb`, chaves únicas, transações e funções de janela
  resolvem idempotência e detecção de mudanças sem outra ferramenta.
- **Alternativa descartada:** Parquet com MinIO e um motor de consulta.
- **Consequência:** menos serviços. Se o volume crescer para todo o país, a Bronze é a primeira a migrar.

### D07. `LocalExecutor`, e não Celery

- **Contexto:** uma máquina e baixo paralelismo, limitado de propósito pela API.
- **Escolha:** `LocalExecutor`.
- **Alternativa descartada:** Celery com Redis, que acrescentaria três serviços sem ganho.
- **Consequência:** não escala para várias máquinas, o que não é necessário aqui.

### D08. Simulador ao lado da API real

- **Contexto:** a API pode estar fora do ar na avaliação, e mudanças reais só aparecem com o tempo.
- **Escolha:** um serviço com o mesmo contrato e cenários determinísticos, em um banco separado.
- **Alternativa descartada:** respostas gravadas da API real. Não exercitariam falhas nem mudanças sob controle.
- **Consequência:** a mesma DAG roda nas duas fontes; só muda a configuração.

### D09. Falha parcial processa o restante, mas termina como falha

- **Contexto:** uma modalidade com erro não deve atrasar as demais, mas também não pode passar despercebida.
- **Escolha:** `transformar_silver` roda com `all_done`, e `consolidar_execucao` falha se algo não terminou bem.
- **Alternativa descartada:** parar tudo na primeira falha, ou terminar como sucesso com aviso no log.
- **Consequência:** os dados ficam atualizados e a execução aparece em vermelho.

## Parte 2: revisão da especificação

### D10. Lote da regra de 5% de rejeitados

- **Contexto:** a especificação não define "lote".
- **Escolha:** as versões gravadas na Bronze pela execução atual (`run_id`). Sem versões novas, a proporção é zero.
- **Alternativa descartada:** contar em memória o que a task transformou, número que mudaria em um retry.
- **Exceção:** a regra exige ao menos dois rejeitados. Só com o percentual, um registro ruim em um lote
  com até 20 versões, comum nas execuções incrementais, bloquearia a Gold, contra a regra de que "um
  registro ruim não derruba o lote". A revisão independente reproduziu isso.
- **Consequência:** quando a Gold é bloqueada, a execução seguinte a libera, porque rejeitados nunca chegam à Gold.

### D11. O que é rejeitado e o que bloqueia

- **Contexto:** valor negativo aparece como regra de bloqueio, mas "um registro ruim não derruba o lote".
- **Escolha:** defeito de um registro (chave ausente, data ou valor inválido, valor negativo) vai para
  `silver.rejeitado`. A verificação de qualidade repete as regras como segunda barreira e bloqueia a Gold se algo escapar.
- **Alternativa descartada:** deixar o valor negativo entrar na Silver, o que travaria a Gold para sempre.
- **Consequência:** UF divergente não é rejeitada e bloqueia, porque indica filtro ou configuração errada.

### D12. Registro sem `numeroControlePNCP`

- **Contexto:** a Bronze precisa guardá-lo, mas `NULL` não conflita em chave única e duplicaria a cada leitura.
- **Escolha:** gravar a chave como `(ausente)`; a Silver o rejeita.
- **Alternativa descartada:** descartar na ingestão, sem rastro.
- **Consequência:** a idempotência vale também para registros inválidos.

### D13. Troca de UF

- **Contexto:** o pipeline deve recusar uma UF diferente da já carregada.
- **Escolha:** `preparar_banco` compara `PNCP_UF` com a UF do primeiro registro da Bronze.
- **Alternativa descartada:** guardar a UF em uma tabela de parâmetros, mais um estado a manter coerente.
- **Consequência:** com o banco vazio, a troca é livre. Vale também para o banco de demonstração.

### D14. Um pool por fonte

- **Contexto:** com um único pool de 1 slot, a demonstração esperaria a carga real terminar.
- **Escolha:** `pncp_api` para a API real e `simulador` para a demonstração, ambos com 1 slot.
- **Alternativa descartada:** pool único.
- **Consequência:** as duas DAGs podem rodar juntas sem aumentar a pressão sobre a API.

### D15. Endpoint de contingência

- **Contexto:** `/publicacao` não devolve alterações de contratações antigas.
- **Escolha:** `PNCP_ENDPOINT=publicacao` é uma opção manual e não avança o watermark.
- **Alternativa descartada:** troca automática, que avançaria o watermark e perderia mudanças em silêncio.
- **Consequência:** ao voltar para `atualizacao`, o período da contingência é relido por completo.

### D16. Deslocamento de páginas durante a leitura

- **Contexto:** a API ordena pela data de atualização. Um registro alterado no meio da paginação vai para
  o fim, e os demais recuam uma posição; um deles pode escapar entre duas páginas.
- **Escolha:** aceitar e mitigar. Cada dia recente é relido por várias execuções, graças à sobreposição.
  Um 204 antes da última página anunciada é tratado como erro, para não avançar o watermark com dados faltando.
- **Alternativa descartada:** ler as páginas de trás para frente, o que dependeria de uma ordenação não documentada.
- **Consequência:** resta uma chance pequena de perda nos dias mais antigos da carga inicial.

### D17. Data de referência da demonstração

- **Contexto:** o cenário define a data usada no lugar de "hoje".
- **Escolha:** datas fixas em `config.py` e no simulador, com um teste que garante que são iguais.
- **Alternativa descartada:** datas relativas ao dia atual, que tornariam os resultados não reproduzíveis.
- **Consequência:** as contagens da demonstração são sempre as mesmas.

### D18. Regras de alerta em casos de borda

- **Contexto:** valores e datas podem ser nulos ou zero.
- **Escolha:** a variação de valor só é avaliada com os dois valores maiores que zero; o encerramento só
  gera alerta se já havia uma data anterior. Prazos contam dias de calendário, mas só estão abertos se o
  encerramento ainda não passou: a referência é o instante da execução ou, na demonstração, o início do dia.
- **Alternativa descartada:** tratar a primeira informação de um campo como alteração. Para os prazos,
  comparar só o dia, como na primeira versão: 16 dos 25 alertas da primeira carga real eram de prazos
  que já tinham encerrado naquele dia.
- **Consequência:** o preenchimento de um campo aparece na linha do tempo, sem gerar alerta.

### D19. Notificação "pelo menos uma vez"

- **Contexto:** não há transação entre o webhook e o banco.
- **Escolha:** enviar e só depois gravar `notificado_em`.
- **Alternativa descartada:** marcar antes, o que perderia o aviso se o envio falhasse.
- **Consequência:** uma queda entre os dois passos pode repetir o resumo, mas nunca omiti-lo.

### D20. Testes na mesma imagem do Airflow

- **Contexto:** os testes de importação precisam do Airflow, e os de integração, do PostgreSQL.
- **Escolha:** `pytest` na imagem do projeto e um banco temporário `licitadiff_teste`, criado e removido pelos testes.
- **Alternativa descartada:** ambiente Python local, que exigiria instalação na máquina do avaliador.
- **Consequência:** `make test` só depende do Docker.

### D21. Subir o projeto não dispara a carga real

- **Contexto:** com `catchup=False` e `start_date`, o Airflow 3 executa o último horário perdido assim que
  vê a DAG. Um clone novo chamaria a API antes da demonstração. Isso foi observado durante a Fase 6.
- **Escolha:** DAG sem `start_date` e `CronTriggerTimetable` com `run_immediately=timedelta(0)`. O valor
  `False` não basta: na versão 3.3.2 ele ainda aceita um horário perdido há menos de 36 minutos (10% do intervalo).
- **Alternativa descartada:** criar a DAG pausada, o que exigiria um passo manual para o agendamento funcionar.
- **Consequência:** a primeira execução é manual ou no próximo horário. Depois dela, se o projeto ficar
  desligado, o Airflow recupera o último horário perdido ao religar, e o watermark cobre o período inteiro.

### D22. Um único serviço constrói a imagem do Airflow

- **Contexto:** com `build` em todos os serviços do Airflow, cada um exportava a mesma tag com um ID diferente.
  O `docker compose up` seguinte via uma imagem nova, recriava os contêineres e interrompia tasks em andamento.
- **Escolha:** só `airflow-init` tem `build`; os demais usam a imagem pronta, com `pull_policy: never`.
- **Alternativa descartada:** publicar a imagem em um registro, o que exigiria uma conta externa.
- **Consequência:** repetir `docker compose up -d` não reinicia nada, e o smoke test usa também `--no-recreate`.
  Com `--build`, o Docker gera um ID novo mesmo sem mudanças e recria os contêineres. Uma task interrompida
  assim é retomada pelo retry, sem perda nem duplicação, o que foi observado durante a carga real.

### D23. Tabela de requisitos do README

- **Contexto:** a especificação pede uma tabela com "seis requisitos mínimos", mas lista nove.
- **Escolha:** listar os nove.
- **Alternativa descartada:** escolher seis por conta própria, com o risco de omitir o que o avaliador procura.
- **Consequência:** a tabela é um pouco maior e cobre qualquer recorte de seis.

### D24. Intervalo entre chamadas de tasks diferentes

- **Contexto:** cada task cria um cliente HTTP e não sabe quando a anterior fez a última chamada. O pool
  impede chamadas simultâneas, mas entre uma modalidade e a seguinte passavam de 0,3 a 1,2 s, e não 3 s.
- **Escolha:** o cliente conta o intervalo desde a própria criação, então a primeira chamada também espera.
- **Alternativa descartada:** guardar no banco o horário da última chamada, um estado a mais para poucos segundos.
- **Consequência:** cerca de 15 s a mais por execução real.

### D25. Aviso de falha no dashboard

- **Contexto:** se `verificar_fonte` falha, nenhuma captura é registrada, e a tela repetia o "sucesso" anterior.
- **Escolha:** mostrar a primeira falha da última execução em `controle.evento_task`, até que outra comece a capturar.
- **Alternativa descartada:** ler o estado no banco do Airflow, o que acoplaria o dashboard ao orquestrador.
- **Consequência:** uma falha sem callback, como a morte do processo da task, só aparece no Airflow.
