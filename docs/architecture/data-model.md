# Modelo de dados do vídeo (Fase 5)

> Tabela `video` e máquina de estados. A decisão de persistência e o layout do
> S3 estão na [ADR-0004](../adr/0004-persistencia-e-armazenamento.md); o fluxo
> completo, em [processing-flow.md](./processing-flow.md).

## Diagrama ER

```mermaid
erDiagram
    video {
        uuid id PK
        varchar user_id "sub do Cognito"
        varchar nome_original
        varchar status
        varchar chave_video
        varchar chave_zip "nulo até CONCLUIDO"
        integer qtd_frames "nulo até CONCLUIDO"
        varchar mensagem_erro "nulo fora de ERRO"
        timestamptz notificado_em "nulo até notificar"
        timestamptz criado_em
        timestamptz atualizado_em
    }
```

É uma tabela só. O usuário vive no Cognito e não tem tabela aqui: `user_id` não
é chave estrangeira.

## Tabela `video`

| Coluna | Tipo | Nulo | Descrição |
|---|---|---|---|
| `id` | `UUID` | Não | Chave primária, gerada pela API. É o `videoId` dos eventos. |
| `user_id` | `VARCHAR(64)` | Não | `sub` do token. Dono do vídeo. |
| `nome_original` | `VARCHAR(255)` | Não | Nome enviado pelo cliente, só para exibição. |
| `status` | `VARCHAR(20)` | Não | Um dos cinco estados abaixo. |
| `chave_video` | `VARCHAR(1024)` | Não | `videos/<userId>/<videoId>/<arquivo>`. |
| `chave_zip` | `VARCHAR(1024)` | Sim | `zips/<userId>/<videoId>.zip`. |
| `qtd_frames` | `INTEGER` | Sim | `qtdFrames` de `VideoProcessado`. |
| `mensagem_erro` | `VARCHAR(300)` | Sim | `motivo` de `VideoFalhou` (mesmo limite do schema do evento). |
| `notificado_em` | `TIMESTAMPTZ` | Sim | Reserva do e-mail de erro (#19, ADR-0004 §4). |
| `criado_em` | `TIMESTAMPTZ` | Não | Padrão `now()`. |
| `atualizado_em` | `TIMESTAMPTZ` | Não | Padrão `now()`; todo `UPDATE` de status grava de novo. |

DDL de referência para a primeira migração:

```sql
CREATE TABLE video (
    id             UUID          PRIMARY KEY,
    user_id        VARCHAR(64)   NOT NULL,
    nome_original  VARCHAR(255)  NOT NULL,
    status         VARCHAR(20)   NOT NULL
        CONSTRAINT ck_video_status CHECK (status IN
            ('AGUARDANDO_UPLOAD', 'NA_FILA', 'PROCESSANDO', 'CONCLUIDO', 'ERRO')),
    chave_video    VARCHAR(1024) NOT NULL,
    chave_zip      VARCHAR(1024),
    qtd_frames     INTEGER,
    mensagem_erro  VARCHAR(300),
    notificado_em  TIMESTAMPTZ,
    criado_em      TIMESTAMPTZ   NOT NULL DEFAULT now(),
    atualizado_em  TIMESTAMPTZ   NOT NULL DEFAULT now()
);

CREATE INDEX ix_video_user_id_criado_em ON video (user_id, criado_em);
```

## Máquina de estados

```mermaid
stateDiagram-v2
    [*] --> AGUARDANDO_UPLOAD: POST /videos
    AGUARDANDO_UPLOAD --> NA_FILA: confirmar-upload
    AGUARDANDO_UPLOAD --> PROCESSANDO: VideoProcessamentoIniciado
    AGUARDANDO_UPLOAD --> CONCLUIDO: VideoProcessado
    AGUARDANDO_UPLOAD --> ERRO: VideoFalhou
    NA_FILA --> PROCESSANDO: VideoProcessamentoIniciado
    NA_FILA --> CONCLUIDO: VideoProcessado
    NA_FILA --> ERRO: VideoFalhou
    PROCESSANDO --> CONCLUIDO: VideoProcessado
    PROCESSANDO --> ERRO: VideoFalhou
    CONCLUIDO --> [*]
    ERRO --> [*]
```

| Gatilho | Novo status | `WHERE status IN (...)` | Também grava |
|---|---|---|---|
| `POST /api/v1/videos` | `AGUARDANDO_UPLOAD` | (é o `INSERT`) | |
| `confirmar-upload` | `NA_FILA` | `AGUARDANDO_UPLOAD` | |
| `VideoProcessamentoIniciado` | `PROCESSANDO` | `AGUARDANDO_UPLOAD`, `NA_FILA` | |
| `VideoProcessado` | `CONCLUIDO` | `AGUARDANDO_UPLOAD`, `NA_FILA`, `PROCESSANDO` | `chave_zip`, `qtd_frames` |
| `VideoFalhou` | `ERRO` | `AGUARDANDO_UPLOAD`, `NA_FILA`, `PROCESSANDO` | `mensagem_erro` |

`CONCLUIDO` e `ERRO` são finais. `UPDATE` que não afeta linha não é falha: é
mensagem repetida ou atrasada, e ela é apagada da fila. Os eventos podem chegar
fora de ordem (fila Standard), por isso os dois finais são aceitos a partir de
qualquer estado não final.

`PROCESSANDO` depende do evento `VideoProcessamentoIniciado`, ainda pendente de
validação do grupo (Epic #13). Se for recusado, o estado sai daqui e do `CHECK`.

## Consultas

Toda consulta de usuário filtra por `user_id`. Vídeo de outro dono devolve 404.

```sql
-- listagem (#17)
SELECT * FROM video
 WHERE user_id = :sub
 ORDER BY criado_em DESC
 LIMIT :limit OFFSET :offset;

-- detalhe e download
SELECT * FROM video WHERE id = :id AND user_id = :sub;
```

## Script de criação do banco

As migrações Alembic são o script exigido na p.4
([ADR-0004](../adr/0004-persistencia-e-armazenamento.md), §5). Com o código no
lugar (#14):

```bash
alembic upgrade head                      # aplica no banco
```

Para gerar o SQL sem conectar ao banco, siga o [passo de regeneração no
README](../../README.md#banco).
