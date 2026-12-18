# Fluxo de Processamento de Vídeo (Fase 5)

> Fonte única do fluxo assíncrono do vídeo, do pedido de upload ao download do
> zip ou à notificação de erro. As decisões (broker, garantias, valores
> iniciais) estão na
> [ADR-0003](../adr/0003-mensageria-e-processamento-assincrono.md); os
> contratos dos eventos, no [catálogo](./event-catalog.md).

## Participantes

| Participante | Papel |
|---|---|
| Usuário | Cliente de linha de comando, Postman ou Swagger, autenticado no Cognito |
| API Gateway | Borda; valida o JWT (#5, #12) |
| `video-api` | Cadastro, status, URLs de upload/download, consumo de resultados, e-mail |
| PostgreSQL | Tabela `video` (#4) |
| S3 | `videos/<userId>/<videoId>/<arquivo>` e `zips/<userId>/<videoId>.zip` |
| `jobs` | Fila `fiapx-hml-video-jobs` (+ `-dlq`) |
| `video-worker` | Consome jobs, extrai frames, gera zip, publica resultado |
| `results` | Fila `fiapx-hml-video-results` (+ `-dlq`) |
| SES | Envio do e-mail de erro |

## Máquina de estados do vídeo

Definida na #4; repetida aqui para leitura do fluxo.

```mermaid
stateDiagram-v2
    [*] --> AGUARDANDO_UPLOAD: POST /videos
    AGUARDANDO_UPLOAD --> NA_FILA: POST /videos/{id}/confirmar
    AGUARDANDO_UPLOAD --> PROCESSANDO: VideoProcessamentoIniciado
    AGUARDANDO_UPLOAD --> CONCLUIDO: VideoProcessado
    NA_FILA --> PROCESSANDO: VideoProcessamentoIniciado
    NA_FILA --> CONCLUIDO: VideoProcessado
    PROCESSANDO --> CONCLUIDO: VideoProcessado
    AGUARDANDO_UPLOAD --> ERRO: VideoFalhou
    NA_FILA --> ERRO: VideoFalhou
    PROCESSANDO --> ERRO: VideoFalhou
    CONCLUIDO --> [*]
    ERRO --> [*]
```

`CONCLUIDO` e `ERRO` são aceitos a partir de qualquer estado não final, inclusive
`AGUARDANDO_UPLOAD` (quando o `UPDATE` para `NA_FILA` falhou depois de a mensagem
ter sido publicada), porque os eventos podem chegar fora de ordem (fila Standard) ou o
`VideoProcessamentoIniciado` pode não chegar (publicação *best effort*).

## Caminho feliz

```mermaid
sequenceDiagram
    autonumber
    actor U as Usuário
    participant GW as API Gateway
    participant API as video-api
    participant DB as PostgreSQL
    participant S3 as S3
    participant J as Fila jobs
    participant W as video-worker
    participant R as Fila results

    U->>GW: POST /api/v1/videos {nomeArquivo} + JWT
    GW->>API: requisição autenticada (sub)
    API->>DB: INSERT video (AGUARDANDO_UPLOAD)
    API->>S3: gera presigned PUT (videos/<userId>/<videoId>/<arquivo>)
    API-->>U: 201 {videoId, uploadUrl}

    U->>S3: PUT uploadUrl (vídeo, direto, sem passar pelo Gateway)
    S3-->>U: 200

    U->>GW: POST /api/v1/videos/{id}/confirmar
    GW->>API: requisição autenticada
    API->>DB: SELECT status (só segue se AGUARDANDO_UPLOAD; senão 409 ou 202 sem publicar)
    API->>S3: HeadObject(chave do vídeo)
    API->>J: SendMessage VideoProcessamentoSolicitado
    API->>DB: UPDATE status=NA_FILA WHERE status='AGUARDANDO_UPLOAD'
    API-->>U: 202 {status: NA_FILA}

    loop long polling (WaitTimeSeconds=20, só com vaga no pool)
        W->>J: ReceiveMessage(MaxNumberOfMessages = vagas livres)
    end
    J-->>W: VideoProcessamentoSolicitado
    W->>R: VideoProcessamentoIniciado (best effort)
    W->>S3: HeadObject(zips/<userId>/<videoId>.zip)
    Note over W,S3: Não existe: processa. Existe: pula para "publica VideoProcessado".

    par heartbeat a cada 60 s
        W->>J: ChangeMessageVisibility(300 s)
    and processamento
        W->>S3: GetObject do vídeo (streaming para diretório temporário)
        W->>W: ffprobe (duração ≤ 15 min, resolução ≤ 1080p)
        W->>W: ffmpeg -nostdin -vf fps=1 frame_%04d.png
        W->>W: zip (ZIP_STORED)
        W->>S3: PutObject zips/<userId>/<videoId>.zip (x-amz-meta-frames)
    end
    W->>R: SendMessage VideoProcessado {chaveZip, qtdFrames}
    W->>J: DeleteMessage
    W->>W: apaga o diretório temporário

    API->>R: ReceiveMessage
    R-->>API: VideoProcessado
    API->>DB: UPDATE status=CONCLUIDO, chave_zip, qtd_frames WHERE status NOT IN (CONCLUIDO, ERRO)
    API->>R: DeleteMessage

    U->>GW: GET /api/v1/videos
    GW->>API: requisição autenticada
    API->>DB: SELECT ... WHERE user_id = :sub ORDER BY criado_em DESC
    API-->>U: 200 [{videoId, status: CONCLUIDO, ...}]

    U->>GW: GET /api/v1/videos/{id}/download
    API->>S3: gera presigned GET (zip, com expiração)
    API-->>U: 200 {downloadUrl}
    U->>S3: GET downloadUrl
    S3-->>U: <videoId>.zip
```

Notas:

- A confirmação só publica se o vídeo está em `AGUARDANDO_UPLOAD`. Confirmar de
  novo um vídeo em `NA_FILA`/`PROCESSANDO` responde `202` sem publicar; em
  `CONCLUIDO`/`ERRO`, `409`. Assim, chamadas repetidas não viram vários jobs.
- A API publica **antes** do `UPDATE`. Se o `UPDATE` falhar depois do envio,
  o vídeo fica em `AGUARDANDO_UPLOAD` até o `VideoProcessado` chegar, que é
  aceito a partir de qualquer estado não final. Só nessa janela (duas
  confirmações quase simultâneas) pode haver uma segunda mensagem, absorvida
  pela idempotência do worker.
- O worker só apaga a mensagem de `jobs` **depois** de publicar em `results`.
  Se cair entre os dois, a mensagem volta e o replay idempotente republica o
  mesmo `VideoProcessado`.

## Caminho de erro

### Erro permanente (vídeo inválido)

```mermaid
sequenceDiagram
    autonumber
    participant J as Fila jobs
    participant W as video-worker
    participant S3 as S3
    participant R as Fila results
    participant API as video-api
    participant DB as PostgreSQL
    participant C as Cognito
    participant SES as SES
    actor U as Usuário

    J-->>W: VideoProcessamentoSolicitado
    W->>S3: GetObject do vídeo
    W->>W: falha permanente (corrompido, > 15 min, > 1080p, 0 frames, 404, timeout na 2ª tentativa)
    Note over W: classificar_erro() → permanente<br/>stderr do ffmpeg só no log
    W->>R: VideoFalhou {codigo, motivo}
    Note over W,R: codigo ∈ VIDEO_INVALIDO, SEM_FRAMES,<br/>ARQUIVO_AUSENTE, TEMPO_ESGOTADO (tabela do catálogo)
    W->>J: DeleteMessage (sem retentativa)

    R-->>API: VideoFalhou
    API->>DB: UPDATE status=ERRO, mensagem_erro WHERE status NOT IN (CONCLUIDO, ERRO)
    API->>C: AdminGetUser(sub) → e-mail
    API->>SES: SendEmail
    API->>DB: UPDATE notificado_em = now() WHERE notificado_em IS NULL
    API->>R: DeleteMessage
    SES-->>U: "Não foi possível processar o seu vídeo"
```

### Erro passageiro: retentativa esgotada → DLQ

```mermaid
sequenceDiagram
    autonumber
    participant J as Fila jobs
    participant W as video-worker
    participant S3 as S3
    participant DLQ as jobs-dlq
    participant WD as video-worker (consumidor da DLQ)
    participant R as Fila results
    participant API as video-api
    participant SES as SES
    actor U as Usuário

    loop tentativas 1 a 5 (maxReceiveCount = 5)
        J-->>W: VideoProcessamentoSolicitado (ApproximateReceiveCount = n)
        W->>S3: GetObject
        S3--xW: erro passageiro (timeout, 5xx)
        Note over W: classificar_erro() → passageiro<br/>NÃO apaga a mensagem
        Note over J: visibilidade expira → mensagem volta
    end
    J->>DLQ: redrive (na tentativa da 6ª recepção; não é entregue ao worker)

    DLQ-->>WD: VideoProcessamentoSolicitado
    WD->>S3: HeadObject(zips/<userId>/<videoId>.zip)
    alt zip já existe (job terminou, mas a mensagem não foi apagada)
        WD->>R: VideoProcessado {chaveZip, qtdFrames}
    else zip não existe
        WD->>R: VideoFalhou {codigo: TENTATIVAS_ESGOTADAS, motivo}
    end
    WD->>DLQ: DeleteMessage
    Note over WD,DLQ: Se publicar falhar, a mensagem volta à DLQ<br/>com espera crescente (60 s, 120 s, ... 12 h)

    R-->>API: VideoFalhou
    API->>API: ERRO + e-mail (mesmos passos do erro permanente)
    API->>SES: SendEmail
    SES-->>U: "Não foi possível processar o seu vídeo"
```

## Pico e queda de pod

```mermaid
sequenceDiagram
    autonumber
    actor U as Muitos usuários
    participant API as video-api
    participant J as Fila jobs
    participant W1 as worker pod 1 (2 vagas)
    participant W2 as worker pod 2 (2 vagas)
    participant K as Kubernetes

    U->>API: 50 confirmações em poucos segundos
    API->>J: 50 × VideoProcessamentoSolicitado
    Note over J: Fila absorve o pico (retenção de 14 dias).<br/>A API respondeu 202 para todos.

    W1->>J: ReceiveMessage(Max=2)
    W2->>J: ReceiveMessage(Max=2)
    Note over W1,W2: Nunca mais de 2 jobs por pod.<br/>HPA cria pods pela CPU até o teto (#25).

    K->>W1: SIGTERM (scale-in, Spot, deploy)
    W1->>W1: para de buscar mensagens
    W1->>W1: espera os jobs até 90 s (contados do sinal); encerra o ffmpeg dos que não terminaram
    W1->>J: ChangeMessageVisibility(0) nas mensagens não terminadas (NÃO apaga)
    J-->>W2: mesmas mensagens, na hora (ou em ≤ 300 s, se a devolução falhar)
    W2->>W2: processa (idempotente pelo videoId)
```

## Idempotência: a mesma mensagem duas vezes

| Situação | Worker | API |
|---|---|---|
| Duplicata depois do processamento | `HeadObject` acha o zip → lê `x-amz-meta-frames` → republica `VideoProcessado` igual, sem ffmpeg | `UPDATE` não afeta linha (`CONCLUIDO` é final) → apaga a mensagem |
| Duplicata simultânea (dois pods) | Os dois processam; o zip é sobrescrito com conteúdo equivalente | Primeiro `VideoProcessado` conclui; o segundo não muda nada |
| `VideoFalhou` depois de `CONCLUIDO` | — | Ignorado (estado final), sem e-mail |
| `VideoFalhou` repetido | — | `ERRO` já gravado; e-mail não reenviado (`notificado_em` preenchido) |
| `VideoProcessamentoIniciado` depois de `CONCLUIDO` | — | Ignorado (`WHERE status IN ('AGUARDANDO_UPLOAD', 'NA_FILA')`) |

## Requisitos da p.3 no fluxo

| Requisito | Trecho do fluxo |
|---|---|
| Processar mais de um vídeo ao mesmo tempo | [Pico e queda de pod](#pico-e-queda-de-pod): N jobs por pod × N pods |
| Em pico, não perder requisição | [Caminho feliz](#caminho-feliz) passos de upload e confirmação (S3 + fila); [Pico e queda de pod](#pico-e-queda-de-pod) |
| Notificar o usuário em caso de erro | [Caminho de erro](#caminho-de-erro): `VideoFalhou` → `ERRO` → SES |
