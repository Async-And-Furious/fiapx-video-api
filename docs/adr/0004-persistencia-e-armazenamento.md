# ADR-0004: Persistência em PostgreSQL e arquivos no S3

## Status

Proposta (aguarda validação do grupo)

## Contexto

O enunciado pede que o sistema persista os dados e liste o status dos vídeos de
cada usuário (p.3), que o zip possa ser baixado (p.2) e que a entrega inclua o
script de criação do banco (p.4). O projeto base guarda vídeo e zip no disco do
servidor e não tem banco: com mais de uma réplica, nenhuma enxerga o arquivo da
outra, e não há status para listar.

Há dois tipos de dado, com necessidades diferentes:

- **arquivos** (vídeo e zip): grandes, gravados uma vez e lidos por inteiro;
- **metadados e status**: pequenos, atualizados várias vezes e consultados por
  usuário.

## Decisão

### 1. Metadados em PostgreSQL

RDS PostgreSQL 16 próprio da Fase 5
([ADR-0006](./0006-infraestrutura-e-ci-cd.md)), acessado só pela `video-api`
([ADR-0002](./0002-divisao-em-servicos.md), §2). Uma tabela, `video`, com
índice em `(user_id, criado_em)` para a listagem. Colunas, restrições e máquina
de estados estão em [data-model.md](../architecture/data-model.md).

- **Transições por `UPDATE` condicional** (`WHERE status IN (...)`), nunca ler e
  depois gravar. Dois consumidores ou uma mensagem repetida não fazem o status
  regredir.
- **Status em `VARCHAR` com `CHECK`**, não em `ENUM` nativo: o `ENUM` quebra o
  `alembic upgrade --sql` (#4), que é como o script SQL é gerado.
- **Do usuário, só o `sub`** do Cognito. Sem e-mail, senha ou hash. O e-mail é
  buscado no Cognito na hora de notificar (#19).

### 2. Arquivos num bucket S3 privado

Bucket `fiapx-hml-videos-<conta>`, criado no state `base` (#10), com bloqueio de
acesso público e criptografia.

| Conteúdo | Chave | Expiração |
|---|---|---|
| Vídeo original | `videos/<userId>/<videoId>/<arquivo>` | 1 dia |
| Zip com os frames | `zips/<userId>/<videoId>.zip` | Não expira |

- `<userId>` é o `sub` e `<videoId>` é o `video.id`. `<arquivo>` é o nome
  sanitizado; o nome original fica só no banco, para exibição (#15).
- **Lifecycle:** uma regra de expiração com prefixo `videos/` e `Days = 1`. O
  S3 soma o prazo à criação do objeto e arredonda para a meia-noite UTC
  seguinte, e a remoção é assíncrona. Na prática o vídeo dura entre 24 e 48
  horas, ou um pouco mais.

### 3. Acesso só por URL pré-assinada

| Operação | Tipo | Expiração | Condições |
|---|---|---|---|
| Upload do vídeo | **POST** pré-assinado | 15 min | Chave exata e `content-length-range` |
| Download do zip | **GET** pré-assinado | 15 min | Só com o vídeo em `CONCLUIDO` |

O POST substitui o `PUT` citado na
[ADR-0003](./0003-mensageria-e-processamento-assincrono.md), §1, e no
[processing-flow.md](../architecture/processing-flow.md): o `PUT` pré-assinado
não limita o tamanho do arquivo, e o POST limita com `content-length-range`.
O resto do fluxo não muda. O valor do limite é pendência do Epic #13
(sugestão: 500 MB).

A rota de confirmação segue os cards #5 e #16,
`POST /api/v1/videos/{id}/confirmar-upload`. Onde os documentos acima escrevem
`/confirmar`, é a mesma rota.

A URL assinada não vai para log.

### 4. Um e-mail de erro por vídeo

A coluna `notificado_em` é **reservada antes do envio**
(`UPDATE ... SET notificado_em = now() WHERE id = :id AND notificado_em IS NULL`),
como pede a #19. Só quem conseguir a reserva envia o e-mail. Isso ajusta a ordem
descrita na ADR-0003, §6 (enviar e depois gravar), que deixaria duas entregas
simultâneas enviarem dois e-mails.

O custo: se o pod morrer entre a reserva e o envio, ou o SES falhar depois das
retentativas do boto3, o e-mail não sai. O status continua `ERRO` e a falha vai
para o log.

### 5. Migrações Alembic são o script de criação do banco

- As migrações ficam em `alembic/`, sobre os modelos do SQLAlchemy 2, e são
  versionadas junto com o código.
- `alembic upgrade head` roda no deploy. O mecanismo (Job ou init container) é
  do esqueleto, #14.
- Para gerar o SQL da entrega (p.4, #32), siga o [passo de regeneração no
  README](../../README.md#banco).
- O banco `fiapx` em si, o RDS e o bucket são criados pelo Terraform (#10), que
  completa o "script de criação do banco de dados ou de outros recursos".

A migração inicial ainda não existe: ela nasce com o código, a partir de
[data-model.md](../architecture/data-model.md).

### 6. Sem Redis

A listagem é uma consulta por `user_id` ordenada por `criado_em`, atendida pelo
índice. Não há consulta cara nem volume que justifique cache, e um cache de
status precisaria ser invalidado a cada transição.

## Alternativas consideradas

### DynamoDB

Barato parado e sem instância para administrar. Descartado: o grupo já opera
PostgreSQL com migrações, e o p.4 pede um script de criação de banco, que sai
pronto do Alembic.

### Arquivos no banco (`bytea`) ou em volume compartilhado (EFS)

Descartados. Vídeo no banco incha o RDS e os backups. O EFS obriga o arquivo a
passar pela API no upload, o que esbarra no limite de 10 MB do API Gateway, e
acrescenta um recurso de rede ao cluster.

### `ENUM` nativo para o status

Descartado pelo motivo do §1.

### Redis para o status

Descartado (§6).

## Consequências positivas

- A API e o worker não guardam arquivo local além do temporário do job.
- O `down` não apaga vídeos nem zips: o bucket está no state `base`.
- O status sobrevive a queda de pod e a mensagem repetida.

## Consequências negativas

- O cliente monta um `multipart/form-data` com os `fields` devolvidos, um pouco
  mais trabalhoso que um `PUT`.
- Reprocessar um vídeo depois da expiração exige novo upload.
- Os zips acumulam no bucket até alguém apagar.

## Riscos

- **Vídeo expira antes do processamento.** A fila retém a mensagem por 14 dias
  e o vídeo dura de 1 a 2 dias. Um job parado por mais que isso (ambiente em
  `down`, por exemplo) falha com `ARQUIVO_AUSENTE`. Aceito: o `down` também
  zera o banco, então o registro desse vídeo já não existiria.
- **Banco zerado a cada `up`** (ADR-0006, pendência 6): os registros se perdem,
  mas os zips ficam no S3, sem dono no banco.

## Referências

- Hackathon Fase 5, p.2 a p.4
- Issues #4 (esta decisão), #10 (RDS e S3), #13, #15 a #19 (`video-api`)
- [Amazon S3 Lifecycle](https://docs.aws.amazon.com/AmazonS3/latest/userguide/intro-lifecycle-rules.html)
- [S3: POST policy](https://docs.aws.amazon.com/AmazonS3/latest/API/sigv4-HTTPPOSTConstructPolicy.html)
- [Alembic: modo offline](https://alembic.sqlalchemy.org/en/latest/offline.html)
