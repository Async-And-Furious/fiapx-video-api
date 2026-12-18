# ADR-0003: Mensageria e processamento assíncrono com Amazon SQS

## Status

Proposta (aguarda validação do grupo)

## Contexto

O projeto base da FIAP X processa o vídeo **dentro da requisição HTTP**: o
upload chega ao servidor, o ffmpeg roda na mesma thread e só então a resposta
volta com o `.zip`. Esse desenho não atende nenhum dos três requisitos não
funcionais da p.3 do enunciado da Fase 5:

1. **Processar mais de um vídeo ao mesmo tempo:** cada requisição prende um
   processo por minutos; o paralelismo depende do número de conexões HTTP
   abertas, não de uma decisão de capacidade.
2. **Não perder requisição em pico:** se o servidor cai ou recusa conexões, o
   vídeo enviado se perde. Não há buffer entre a chegada do pedido e o
   processamento.
3. **Notificar o usuário em caso de erro:** o erro só existe na resposta HTTP
   que, num processamento longo, normalmente já expirou.

Além disso, o API Gateway limita o payload a **10 MB**, então o vídeo não pode
atravessar a API.

A Fase 5 tem dois serviços (ver #2): `video-api` (cadastro, status, URLs de
upload e download, notificação) e `video-worker` (extração de frames e zip).
Esta ADR fecha **como os dois conversam**, com quais garantias, e onde ficam
os limites de concorrência e de retentativa.

## Decisão

### 1. Upload direto para o S3 por presigned URL

A `video-api` cria o registro do vídeo (`AGUARDANDO_UPLOAD`) e devolve uma
**presigned URL de `PUT`** para `videos/<userId>/<videoId>/<arquivo>` (#4). O
cliente envia o vídeo direto ao S3; o arquivo nunca passa pelo API Gateway nem
pelos pods. Depois do upload, o cliente chama a rota de confirmação, que
confere o objeto (`HeadObject`) e enfileira o processamento.

### 2. Broker: Amazon SQS Standard com DLQ

| Fila | Direção | Eventos | DLQ |
|---|---|---|---|
| `fiapx-hml-video-jobs` | `video-api` → `video-worker` | `VideoProcessamentoSolicitado` | `fiapx-hml-video-jobs-dlq` |
| `fiapx-hml-video-results` | `video-worker` → `video-api` | `VideoProcessamentoIniciado`¹, `VideoProcessado`, `VideoFalhou` | `fiapx-hml-video-results-dlq` |

¹ Pendência do épico #20 (ver [catálogo](../architecture/event-catalog.md)).

- **Filas Standard**, não FIFO: a ordem entre vídeos diferentes não importa, e
  a ordem dos eventos de um mesmo vídeo é resolvida pela máquina de estados
  (#4), não pela fila. Standard não limita vazão.
- **Uma fila por direção**, não uma por evento: o consumidor roteia pelo campo
  `eventType` do envelope.
- **Retenção de 14 dias** (máximo do SQS) nas filas e nas DLQs, para nada se
  perder enquanto o ambiente está desligado (`down`).
- **Criptografia SSE-SQS** e nenhuma política de acesso público (#11).

### 3. Garantia de entrega: at-least-once

O SQS Standard entrega **pelo menos uma vez**: a mesma mensagem pode chegar
duas vezes (reentrega por visibilidade expirada, pod encerrado no meio do job,
duplicata do próprio SQS). Por isso:

- a mensagem só é **apagada depois** de o efeito estar concluído (no worker:
  depois de publicar o resultado; na API: depois do `UPDATE` do status);
- todo consumidor é **idempotente** (ver seção 7).

### 4. Valores iniciais

| Parâmetro | Valor inicial | Justificativa |
|---|---|---|
| Visibility timeout da fila de jobs | **300 s** | Maior que o caso típico (vídeo de poucos minutos a 1 frame/s). Jobs mais longos são cobertos pela extensão abaixo. O worker também passa `VisibilityTimeout=300` no `ReceiveMessage`, para não depender do padrão da fila. |
| Extensão da visibilidade durante o job | a cada **60 s**, renova para **300 s** (`ChangeMessageVisibility`) | Cobre o pior caso (vídeo de 15 min, limite da #23) sem deixar o timeout da fila alto: se o pod morrer, a mensagem volta em até 5 min, não em horas. |
| Duração máxima do vídeo | **15 min** | Acima disso é erro permanente (`VIDEO_INVALIDO`), para não estourar o `ephemeral-storage` com milhares de PNGs. |
| Resolução máxima do vídeo | **1080p** (1920×1080 ou 1080×1920) | Decisão do grupo em 18/12/2026. Acima disso é erro permanente (`VIDEO_INVALIDO`), conferido com o ffprobe antes da extração: um frame 4K pesa até quatro vezes mais e o pior caso não caberia no disco do pod. |
| Timeout do ffmpeg | **10 min** | Na 1ª tentativa é erro passageiro (o timeout pode vir de CPU limitada, com 2 jobs por pod); a partir da 2ª, `TEMPO_ESGOTADO` permanente. |
| `maxReceiveCount` (redrive para a DLQ) | **5** | Pedido da #11 (≥ 5): SIGTERM, Spot e falhas passageiras contam como tentativa. |
| Visibility timeout da fila de resultados | **60 s** | O processamento na API é um `UPDATE` e, no erro, um e-mail: segundos. |
| Long polling | `WaitTimeSeconds=20` | Menos chamadas vazias e menor custo. |
| Concorrência por pod do worker | **2 jobs** (`WORKER_CONCORRENCIA=2`, uma thread *daemon* por job, limitada pelas vagas; ver seção 8) | Alinhado a `requests.cpu=1000m` e `limits.cpu=2000m`: ~1 vCPU por ffmpeg. Em 2 × `t3.medium` cabem 2 ou 3 pods (#20, #25). |
| Disco temporário por pod do worker | `emptyDir.sizeLimit` **13Gi**, `limits.ephemeral-storage` **14Gi**, request **2Gi** | Pior caso medido: PNG 1080p de ruído com ~6,24 MB, 902 frames ≈ 5,6 GB (5,2 GiB) por job, mais o vídeo (até 1 GiB, enquanto o limite de upload da #13 não é definido). Passar do `sizeLimit` despeja o pod. O pior caso de dois pods no mesmo nó (2 × `sizeLimit` = 26 GiB) não cabe no disco padrão de 20 GiB do nó do EKS: ver Riscos. |
| Prazo de desligamento do pod (`terminationGracePeriodSeconds`) | **120 s** | O worker espera os jobs por até 90 s, contados do SIGTERM, e mais 10 s depois de cancelar; o que não terminar volta à fila na hora (visibilidade 0). |
| Escala horizontal | HPA por CPU (decidido em 30/11, #20 e #25) | KEDA fora do escopo. |

Os valores são **iniciais**: o teste de carga (#33) pode ajustá-los, e a
mudança deve ser registrada nesta ADR.

### 5. Retentativas e DLQ

- **Erro passageiro** (S3 ou SQS fora, timeout de rede, falha inesperada,
  ffmpeg morto por sinal, `403` no vídeo, timeout do ffmpeg na 1ª tentativa): o
  worker **não apaga** a mensagem; ela volta à fila quando a visibilidade
  expira. Depois de 5 recepções sem sucesso, o SQS move a mensagem para a DLQ
  na tentativa da 6ª (ela não é entregue uma 6ª vez ao worker).
- **Erro permanente** (vídeo corrompido, formato não lido pelo ffmpeg, zero
  frames, vídeo longo demais ou acima de 1080p, objeto ausente com `404`): o worker publica
  `VideoFalhou` **na hora** e apaga a mensagem. Tentar de novo não adianta.
- O `403` no vídeo não é permanente: o `HeadObject` não distingue "sem
  permissão" de credencial expirada ou policy aplicada errada, e tratá-lo como
  permanente marcaria como `ERRO` todos os vídeos de uma falha passageira de IAM.
- **Mensagem na DLQ de jobs:** um **consumidor da DLQ no próprio worker**
  (recomendação do épico #20, pendente de confirmação) apaga a mensagem depois
  de publicar:
  - `VideoProcessado`, se o zip do vídeo já existe no S3 (o job terminou, mas a
    mensagem não chegou a ser apagada);
  - senão, `VideoFalhou` com `codigo=TENTATIVAS_ESGOTADAS`.

  Sem isso, o vídeo ficaria preso em `NA_FILA` ou `PROCESSANDO` e o usuário
  nunca seria avisado. Se o próprio tratamento falhar, a mensagem volta à DLQ
  com espera crescente (60 s, 120 s, ... até 12 h).
- **Mensagem na DLQ de resultados:** a API não conseguiu aplicar o resultado em
  5 tentativas (banco fora por muito tempo, por exemplo). Fica para alarme e
  reprocessamento manual (redrive do console), escopo do épico de
  Observabilidade (#26).

### 6. Notificação de erro

Ao consumir `VideoFalhou`, a `video-api`:

1. leva o vídeo a `ERRO` com `UPDATE` condicional e grava `mensagem_erro`;
2. busca o e-mail do usuário no Cognito (`AdminGetUser` pelo `sub`);
3. envia o e-mail pelo **Amazon SES**;
4. grava `notificado_em`, para não reenviar se a mensagem chegar de novo (#19).

### 7. Idempotência

**No worker** (chave: `videoId`):

- Antes de processar, o worker consulta `zips/<userId>/<videoId>.zip` no S3
  (`HeadObject`). Se existe, **não reprocessa**: lê a quantidade de frames da
  metadata `x-amz-meta-frames` e só republica `VideoProcessado`.
- **Permissões que isso exige da role do worker (#12):** `s3:GetObject` também em
  `zips/*` (o `HeadObject` é autorizado pelo `s3:GetObject`; sem ele, toda
  consulta dá `403`, o job é tratado como erro passageiro e acaba na DLQ), além
  de `s3:ListBucket` no bucket. Sem o `ListBucket`, objeto ausente também volta
  como `403`, e o worker não consegue distinguir "zip ainda não existe" (`404`).
- Se a mesma mensagem chegar duas vezes **ao mesmo tempo** (dois pods), os dois
  podem processar; o resultado é o mesmo zip, sobrescrito com conteúdo
  equivalente, e dois `VideoProcessado` iguais. Custo: CPU duplicada, raro.
  Aceito em vez de um lock distribuído, que exigiria um banco no worker.

**Na API** (chave: `videoId` + estado):

- `POST /videos/{id}/confirmar` só publica `VideoProcessamentoSolicitado` se o
  vídeo está em `AGUARDANDO_UPLOAD`. Nos outros estados, responde sem publicar
  (`409` em `ERRO` ou `CONCLUIDO`; `202` idempotente em `NA_FILA` ou
  `PROCESSANDO`). Sem essa checagem, confirmações repetidas virariam vários jobs,
  e um usuário conseguiria ocupar os workers.
- Toda transição é `UPDATE ... WHERE id = :id AND status IN (...)` (#4).
  `CONCLUIDO` e `ERRO` são finais: um segundo `VideoProcessado` ou um
  `VideoFalhou` atrasado não muda nada e a mensagem é apagada normalmente.
- O e-mail só é enviado se `notificado_em` está nulo.

### 8. Concorrência e desligamento

- O worker busca no SQS **no máximo o número de vagas livres** (até 10, o
  limite do `ReceiveMessage`), então nunca há mais de N jobs no pod.
- Cada job roda numa thread *daemon*, e não num `ThreadPoolExecutor`: o
  `concurrent.futures` espera as threads do pool no fim do interpretador, e um
  job que ignore o cancelamento (ex.: chamada bloqueante ao S3) seguraria o pod
  até o SIGKILL. Com thread *daemon*, o worker devolve a mensagem e sai
  (fiapx-video-worker#2).
- No **SIGTERM**: para de buscar, espera os jobs em andamento por até 90 s
  (contados do sinal), encerra o ffmpeg dos que não terminaram e **não apaga**
  essas mensagens: devolve cada uma à fila **na hora** (`ChangeMessageVisibility`
  com 0). Se a devolução falhar, ela volta quando a visibilidade expirar (até
  300 s).
- Escala em dois níveis: N jobs por pod (concorrência) × N pods (HPA).

### 9. Contratos

- Envelope comum e payloads versionados em
  [`docs/contracts/events/`](../contracts/events/) (JSON Schema), referenciados
  pelo [catálogo de eventos](../architecture/event-catalog.md).
- Mudança incompatível de payload incrementa `schemaVersion`; o consumidor
  rejeita para a DLQ uma versão que não conhece.
- Exceção: a `video-api` **aceita e apaga** `VideoProcessamentoIniciado` mesmo
  que não o use, enquanto a pendência do épico #20 não for decidida. Assim, o
  worker pode publicá-lo sem encher a DLQ de resultados.
- **Nenhuma chamada REST entre `video-api` e `video-worker`.** O worker não
  acessa o banco da API (#2).

## Alternativas consideradas

### Kafka (como na Fase 4)

Descartado. O Kafka da Fase 4 (ADR-0018 do `async-furious-project`) foi
escolhido para uma **saga coreografada** de eventos curtos, com ordem por
chave e replay. O problema da Fase 5 é outro: **fila de jobs longos**.

| Necessidade | SQS | Kafka |
|---|---|---|
| Job de minutos sem bloquear os outros | Visibility timeout por mensagem, extensível | O offset é por partição: um job lento segura os seguintes, ou exige commit manual fora de ordem |
| Retentativa e DLQ | Nativas (`maxReceiveCount` + redrive policy) | Implementadas na aplicação (retry topic e DLT), como na Fase 4 |
| Paralelismo | Qualquer número de consumidores | Limitado ao número de partições |
| Operação | Gerenciado, sem nó, sem volume | Broker no cluster, PVC EBS, risco de memória já vivido na Fase 4 |
| Custo com o ambiente desligado | Centavos; mensagens retidas 14 dias | O broker precisa estar no ar para reter |

O replay do Kafka não faz falta: o reprocessamento vem do redrive da DLQ.

### Processamento síncrono na requisição (projeto base)

Descartado: não atende nenhum dos três requisitos (ver Contexto).

### Amazon SNS + SQS (fan-out)

Desnecessário agora: cada evento tem um único consumidor. Pode entrar depois
sem mudar o envelope, se surgir um segundo consumidor (ex.: métricas).

### Visibility timeout alto (ex.: 30 min) sem extensão

Descartado: mais simples, mas um pod que morre deixa o vídeo parado 30 min
antes de outro pod pegá-lo, e um vídeo maior que o timeout seria processado
duas vezes ao mesmo tempo.

## Consequências positivas

- Pico de pedidos vira fila, não erro: a API só grava um registro e envia uma
  mensagem; o worker consome no ritmo que a CPU permite.
- Pod que cai no meio de um vídeo não perde o job.
- Retentativa e DLQ sem código de infraestrutura na aplicação.
- O vídeo nunca passa pela API: sem limite de 10 MB e sem custo de banda nos
  pods da API.

## Consequências negativas

- At-least-once exige idempotência nos dois serviços (seção 7).
- Status do vídeo é **eventualmente consistente**: entre o fim do processamento
  e o consumo do resultado pela API há alguns segundos.
- O cliente faz duas chamadas e um upload (solicitar, enviar ao S3, confirmar),
  em vez de um único `POST`.
- Dependência de serviço gerenciado da AWS (sem equivalente local idêntico; os
  testes de integração usam LocalStack ou moto).

## Riscos

- **Consumidor da DLQ não confirmado pelo grupo** (pendência do #20). Se for
  recusado, um vídeo com erro passageiro persistente fica preso até o
  reprocessamento manual, e o requisito de notificação fica incompleto.
- **Capacidade do cluster:** o HPA cria pods, mas sem autoscaler de nós; em
  2 × `t3.medium` o teto é de 2 ou 3 workers (#25).
- **Disco dos nós:** o request de `ephemeral-storage` (2Gi) é o caso comum, e
  o limit (14Gi) é o pior caso. Dois workers no pior caso no mesmo nó usam
  2 × `sizeLimit` = 26 GiB, mais que o disco padrão de 20 GiB do nó do EKS; o kubelet
  então despeja pods por *DiskPressure* (as mensagens voltam à fila). Mitigação:
  disco do nó maior no node group (#9) ou limite de upload menor (#13).
- **SES em sandbox:** só entrega para endereços verificados (#11).

## Atendimento aos requisitos da p.3

| Requisito | Onde é atendido |
|---|---|
| Processar mais de um vídeo ao mesmo tempo | Seção 8: N jobs por pod (threads limitadas pelas vagas) × N pods pelo HPA. Diagrama: [processing-flow.md §Caminho feliz](../architecture/processing-flow.md#caminho-feliz), passo do worker. |
| Em pico, não perder requisição | Seções 1 a 3: upload direto ao S3, fila SQS com retenção de 14 dias, at-least-once e apagar só depois do efeito. Diagrama: [processing-flow.md §Pico](../architecture/processing-flow.md#pico-e-queda-de-pod). |
| Notificar o usuário em caso de erro | Seções 5 e 6: erro permanente ou DLQ → `VideoFalhou` → `ERRO` → e-mail SES. Diagrama: [processing-flow.md §Caminho de erro](../architecture/processing-flow.md#caminho-de-erro). |

## Referências

- Hackathon Fase 5, p.3
- Issues #2 (stack), #4 (persistência e chaves do S3), #11 (filas), #19
  (notificação), #20 (épico do worker), #24 (resiliência)
- `async-furious-project`: ADR-0018 (Kafka da Fase 4)
- [Amazon SQS: visibility timeout](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-visibility-timeout.html)
- [Amazon SQS: dead-letter queues](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html)
- [Amazon S3: presigned URLs](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html)
