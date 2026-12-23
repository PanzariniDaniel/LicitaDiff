# API de consulta do PNCP: o que foi observado

Medições de 22/12/2026, entre 21h30 e 21h40 (Brasília), com chamadas espaçadas em 3 a 4 segundos.
A API estava no ar. Janela usada: 15/12/2026 a 22/12/2026, a mesma da carga inicial (`hoje - 7` até `hoje`).

## Pontos que a especificação pedia para confirmar

| Ponto | Resultado |
|---|---|
| `dataAtualizacaoGlobal` no retorno | **Confirmado.** Está na OpenAPI e veio preenchido nos 528 registros examinados |
| Filtro `uf` em `/atualizacao` | **Confirmado.** Está na OpenAPI e só vieram registros da UF pedida |
| Filtro por data | Usa `dataAtualizacaoGlobal`. `dataFinal` inclui o dia inteiro, até o de hoje |
| Ordenação | Em `/atualizacao`, crescente por `dataAtualizacaoGlobal` em todas as 9 páginas examinadas. Não é documentada, então o pipeline não depende dela |
| Nome da razão social | Veio `razaoSocial`. O pipeline aceita também `razaosocial` |

Os planos B (usar `dataAtualizacao`, filtrar a UF no cliente) não foram necessários.

## Volume e latência

`tamanhoPagina=50`. A latência é a da página 1.

| UF | Modalidade | Registros | Páginas | Latência |
|---|---|---:|---:|---:|
| SP | 4 Concorrência Eletrônica | 519 | 11 | 4,8 s |
| SP | 6 Pregão Eletrônico | 5.042 | 101 | 0,8 s |
| SP | 8 Dispensa | 5.810 | 117 | 4,9 s |
| SP | 9 Inexigibilidade | 825 | 17 | 3,0 s |
| **SP** | **total** | **12.196** | **246** | **média 3,4 s** |
| ES | 4 Concorrência Eletrônica | 59 | 2 | 5,9 s |
| ES | 6 Pregão Eletrônico | 578 | 12 | 5,7 s |
| ES | 8 Dispensa | 406 | 9 | 6,4 s |
| ES | 9 Inexigibilidade | 258 | 6 | 4,4 s |
| **ES** | **total** | **1.301** | **29** | **média 5,6 s** |

Tempo estimado = páginas × (latência média + 3 s): SP cerca de 26 min; ES cerca de 4 min.
Em ES, as páginas 7 e 12 do pregão levaram 4,9 s e 6,7 s, coerentes com a página 1.

## Respostas fora do caminho feliz

| Situação | Resposta observada |
|---|---|
| Sem resultados, ou página além da última | 204 com corpo vazio |
| `tamanhoPagina` 5 ou 51 | 400 com JSON |
| Data fora de `yyyyMMdd`, ou inicial maior que a final | 422 com JSON |

**Não observados nesta sondagem:** 429, 500 e páginas de 12 a 20 segundos. São tratados com base no
relato da especificação e exercitados pelo simulador.

## Histórico do próprio PNCP

O portal expõe `/api/pncp/v1/orgaos/{cnpj}/compras/{ano}/{sequencial}/historico`, consultado uma vez em
22/12/2026. Cada evento traz tipo (inclusão, retificação), categoria (contratação, item, documento,
resultado), data, usuário e, às vezes, justificativa. Não traz o campo alterado nem o valor anterior.
O pipeline não usa esse endpoint: ele exigiria uma chamada por contratação.

## Características dos dados

- As datas vêm sem fuso (`2026-12-15T02:04:56`). São interpretadas como `America/Sao_Paulo`.
- `dataAtualizacaoGlobal` difere de `dataAtualizacao` na maioria dos registros: muda também quando
  itens ou resultados são atualizados. Muitas versões, portanto, não têm mudança nos campos monitorados.
- Abertura e encerramento de propostas vieram nulos em 180 dos 528 registros. Nulo é válido.
- `valorTotalHomologado` nulo em 260, e `valorTotalEstimado` igual a zero em 25: "não informado".
- O homologado pode ser parcial (exemplo visto: estimado 41.164,50 e homologado 5.118,00). A diferença
  entre os dois não deve ser lida automaticamente como economia.
