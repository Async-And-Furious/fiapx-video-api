# Catálogo de Eventos (Fase 5)

> Contratos dos eventos trocados entre `video-api` e `video-worker`. Decisões
> de broker e garantias na
> [ADR-0003](../adr/0003-mensageria-e-processamento-assincrono.md); fluxo em
> [processing-flow.md](./processing-flow.md). Os JSON Schemas versionados
> ficam em [`docs/contracts/events/`](../contracts/events/).

## Eventos

| Evento | Fila | Produtor | Consumidor | Quando |
|---|---|---|---|---|
| `VideoProcessamentoSolicitado` | `fiapx-hml-video-jobs` | `video-api` | `video-worker` | Upload confirmado (`POST /videos/{id}/confirmar`) |
| `VideoProcessamentoIniciado` ¹ | `fiapx-hml-video-results` | `video-worker` | `video-api` | O worker aceitou o job (vaga no pool) |
| `VideoProcessado` | `fiapx-hml-video-results` | `video-worker` (processamento ou consumidor da DLQ ²) | `video-api` | Zip gravado no S3, ou já existia (replay idempotente, inclusive pela DLQ) |
| `VideoFalhou` | `fiapx-hml-video-results` | `video-worker` (processamento ou consumidor da DLQ ²) | `video-api` | Erro permanente, ou mensagem na DLQ de jobs sem zip no S3 |

¹ **Proposto, pendente de validação do grupo** (épicos #13 e #20). Permite o
status `PROCESSANDO`. A publicação é *best effort*: se falhar, o worker loga e
segue; o fluxo funciona sem ele, porque `CONCLUIDO` e `ERRO` são aceitos a
partir de `NA_FILA`.

² **Consumidor da DLQ pendente de validação do grupo** (épico #20). O worker já
nasce com ele ligado (`CONSUMIR_DLQ=true`), porque sem ele um vídeo que esgota
as tentativas fica preso em `NA_FILA` ou `PROCESSANDO`. Se o grupo recusar, a
flag é desligada no ConfigMap do worker, e o tratamento passa a ser alarme e
reprocessamento manual.

**Regra para a `video-api` enquanto a pendência não é decidida:** aceitar
`VideoProcessamentoIniciado` e apagar a mensagem (usando-o para `PROCESSANDO`,
ou só descartando). Ele **não** cai na regra de `eventType` desconhecido abaixo.
O worker **não** o publica por padrão (`PUBLICAR_PROCESSAMENTO_INICIADO=false`):
a flag só é ligada no ConfigMap do worker se o grupo aceitar o evento e a
`video-api` (#18) passar a tratá-lo.

O consumidor **roteia pelo `eventType`**. `eventType` desconhecido ou
`schemaVersion` não suportada: a mensagem não é apagada e acaba na DLQ da fila,
para análise.

## Envelope comum

Todos os eventos usam o mesmo envelope, serializado como JSON no corpo da
mensagem SQS. Schema: [`envelope.v1.schema.json`](../contracts/events/envelope.v1.schema.json).

| Campo | Tipo | Descrição |
|---|---|---|
| `eventId` | string (UUID v4) | Identificador único desta instância do evento. Republicações (replay idempotente) geram um `eventId` novo. |
| `eventType` | string | Nome do evento, um dos da tabela acima. |
| `schemaVersion` | integer ≥ 1 | Versão do schema do `payload` deste `eventType`. Incrementa só em mudança incompatível. |
| `videoId` | string (UUID) | Id do vídeo. Chave de idempotência dos dois serviços. |
| `userId` | string | `sub` do usuário no Cognito. |
| `occurredAt` | string (ISO-8601, UTC) | Instante em que o evento ocorreu no produtor. |
| `payload` | object | Dados específicos do evento. |

Atributos de mensagem SQS (`MessageAttributes`) repetem, para filtro e
diagnóstico sem abrir o corpo, `eventType` (`DataType: String`) e
`schemaVersion` (`DataType: Number`). O
corpo é a fonte da verdade.

## Payloads

### `VideoProcessamentoSolicitado` (v1)

Schema: [`video-processamento-solicitado.v1.schema.json`](../contracts/events/video-processamento-solicitado.v1.schema.json)

| Campo | Tipo | Descrição |
|---|---|---|
| `chaveVideo` | string | Chave do vídeo no S3: `videos/<userId>/<videoId>/<arquivo>` (#4). |

```json
{
  "eventId": "6f1c2a5e-6a7b-4d2e-9a43-1b2c3d4e5f60",
  "eventType": "VideoProcessamentoSolicitado",
  "schemaVersion": 1,
  "videoId": "0b7a3c1e-2f4d-4a5b-8c6d-7e8f9a0b1c2d",
  "userId": "a4f8e2c1-1111-2222-3333-444455556666",
  "occurredAt": "2026-12-03T14:32:07.481Z",
  "payload": {
    "chaveVideo": "videos/a4f8e2c1-1111-2222-3333-444455556666/0b7a3c1e-2f4d-4a5b-8c6d-7e8f9a0b1c2d/video.mp4"
  }
}
```

O nome do arquivo na chave vem do usuário; o worker **nunca** o usa como
caminho local (#23).

### `VideoProcessamentoIniciado` (v1, proposto)

Schema: [`video-processamento-iniciado.v1.schema.json`](../contracts/events/video-processamento-iniciado.v1.schema.json)

| Campo | Tipo | Descrição |
|---|---|---|
| `tentativa` | integer ≥ 1 | `ApproximateReceiveCount` da mensagem de job. |

```json
{
  "eventId": "9d0e1f2a-3b4c-4d5e-8f60-718293a4b5c6",
  "eventType": "VideoProcessamentoIniciado",
  "schemaVersion": 1,
  "videoId": "0b7a3c1e-2f4d-4a5b-8c6d-7e8f9a0b1c2d",
  "userId": "a4f8e2c1-1111-2222-3333-444455556666",
  "occurredAt": "2026-12-03T14:32:09.002Z",
  "payload": { "tentativa": 1 }
}
```

### `VideoProcessado` (v1)

Schema: [`video-processado.v1.schema.json`](../contracts/events/video-processado.v1.schema.json)

| Campo | Tipo | Descrição |
|---|---|---|
| `chaveZip` | string | `zips/<userId>/<videoId>.zip` |
| `qtdFrames` | integer ≥ 1 | Quantidade de imagens no zip (também na metadata `x-amz-meta-frames` do objeto). |

```json
{
  "eventId": "c3d4e5f6-0718-4293-a4b5-c6d7e8f90a1b",
  "eventType": "VideoProcessado",
  "schemaVersion": 1,
  "videoId": "0b7a3c1e-2f4d-4a5b-8c6d-7e8f9a0b1c2d",
  "userId": "a4f8e2c1-1111-2222-3333-444455556666",
  "occurredAt": "2026-12-03T14:33:41.917Z",
  "payload": {
    "chaveZip": "zips/a4f8e2c1-1111-2222-3333-444455556666/0b7a3c1e-2f4d-4a5b-8c6d-7e8f9a0b1c2d.zip",
    "qtdFrames": 93
  }
}
```

### `VideoFalhou` (v1)

Schema: [`video-falhou.v1.schema.json`](../contracts/events/video-falhou.v1.schema.json)

| Campo | Tipo | Descrição |
|---|---|---|
| `codigo` | string (enum) | Classe do erro, tabela abaixo. |
| `motivo` | string | Texto curto para o usuário, **sem detalhe técnico** (o stderr do ffmpeg só vai para o log). Vira `mensagem_erro` e o corpo do e-mail. |

| `codigo` | Origem | Exemplo de `motivo` |
|---|---|---|
| `VIDEO_INVALIDO` | ffprobe/ffmpeg não lê o arquivo, ou duração (15 min) ou resolução (1080p) acima do máximo | "O arquivo não é um vídeo válido ou passa da duração ou da resolução máxima." |
| `SEM_FRAMES` | ffmpeg terminou sem gerar nenhuma imagem | "Não foi possível extrair imagens do vídeo." |
| `TEMPO_ESGOTADO` | ffmpeg passou do timeout a partir da 2ª tentativa (`ApproximateReceiveCount` ≥ 2); na 1ª, o job é tentado de novo | "O processamento do vídeo excedeu o tempo limite." |
| `ARQUIVO_AUSENTE` | `NoSuchKey` (404) no vídeo. `403` é tratado como passageiro (ADR-0003 §5) | "O arquivo do vídeo não foi encontrado." |
| `TENTATIVAS_ESGOTADAS` | Consumidor da DLQ de jobs ² | "Não foi possível processar o vídeo após várias tentativas." |

```json
{
  "eventId": "e5f60718-2930-4a4b-9c5d-6e7f8091a2b3",
  "eventType": "VideoFalhou",
  "schemaVersion": 1,
  "videoId": "0b7a3c1e-2f4d-4a5b-8c6d-7e8f9a0b1c2d",
  "userId": "a4f8e2c1-1111-2222-3333-444455556666",
  "occurredAt": "2026-12-03T14:32:12.330Z",
  "payload": {
    "codigo": "VIDEO_INVALIDO",
    "motivo": "O arquivo não é um vídeo válido ou passa da duração ou da resolução máxima."
  }
}
```

## Assinaturas por serviço

| Serviço | Publica | Consome |
|---|---|---|
| `video-api` | `VideoProcessamentoSolicitado` (jobs) | `VideoProcessamentoIniciado`, `VideoProcessado`, `VideoFalhou` (results) |
| `video-worker` | `VideoProcessamentoIniciado`, `VideoProcessado`, `VideoFalhou` (results) | `VideoProcessamentoSolicitado` (jobs e jobs-dlq) |

## Versionamento

- Campo novo **opcional** no payload: mesma `schemaVersion`; o consumidor
  ignora campo que não conhece.
- Campo removido, renomeado ou com tipo alterado: nova `schemaVersion` e novo
  arquivo `<evento>.v<N>.schema.json`. O produtor só passa a publicar a nova
  versão depois que o consumidor aceita as duas.
