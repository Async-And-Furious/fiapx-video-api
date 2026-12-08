# ADR-0002: Divisão em dois serviços e estrutura hexagonal

## Status

Proposta (aguarda validação do grupo)

## Contexto

O projeto base da FIAP X é um processo único: recebe o upload, roda o ffmpeg
na mesma requisição, grava em disco local e serve o zip. Nenhuma réplica
enxerga o arquivo da outra, e um vídeo longo prende o servidor.

O enunciado pede "desenvolvimento de microsserviços" e "boas práticas de
arquitetura" (p.2), sem número mínimo de serviços. Os dois trabalhos do
sistema têm perfis opostos:

| | Atender o usuário | Processar o vídeo |
|---|---|---|
| Duração | Milissegundos | Minutos |
| Recurso | I/O (banco, S3, fila) | CPU (ffmpeg) e disco temporário |
| Escala por | Requisições | Vídeos na fila |
| Se cair | O usuário vê o erro na hora | O job volta à fila (ADR-0003) |

## Decisão

### 1. Dois serviços, um repositório cada

| Serviço | Repositório | Responsabilidade |
|---|---|---|
| **`video-api`** | `fiapx-video-api` | Cadastra o vídeo e devolve a URL de upload; confirma o upload e enfileira o job; lista o status dos vídeos do usuário; devolve a URL de download do zip; consome o resultado do processamento e atualiza o status; notifica o erro por e-mail |
| **`video-worker`** | `fiapx-video-worker` | Consome o job; baixa o vídeo do S3; extrai os frames; gera o zip e o envia ao S3; publica o resultado |

A regra de extração do projeto base é preservada no worker: **1 frame por
segundo** (`ffmpeg -vf fps=1`) e os formatos
`.mp4 .avi .mov .mkv .wmv .flv .webm`.

### 2. O worker não acessa o banco da API

- O PostgreSQL é **só da `video-api`**: credencial, migrações e escrita.
- O `video-worker` não tem credencial de banco. Ele recebe tudo de que precisa
  no evento do job e comunica o resultado **só por evento** na fila de
  resultados. Quem muda o status é a `video-api`, ao consumir esse evento.
- Não há chamada REST entre os dois. Contratos e garantias:
  [ADR-0003](./0003-mensageria-e-processamento-assincrono.md).

Assim, o worker escala, cai ou é reimplantado sem afetar o banco nem a API, e
o esquema do banco muda sem coordenar dois serviços.

### 3. Dois processos na `video-api`

A mesma imagem da `video-api` roda com dois comandos, em dois Deployments
(#13, #14):

- **HTTP:** FastAPI, atrás do API Gateway;
- **consumidor de resultados:** lê a fila de resultados, atualiza o status e
  envia o e-mail de erro (#18, #19).

Os dois compartilham domínio, casos de uso e adaptadores; só a entrada muda.
HTTP e consumo escalam e falham de forma independente.

### 4. Estrutura hexagonal nos dois serviços

```
src/<pacote>/
├── domain/        entidades, value objects, regras e erros do domínio
├── application/   casos de uso e portas (typing.Protocol)
├── adapters/      implementações das portas e pontos de entrada, um subpacote por tecnologia
└── main.py        ponto de composição: cria os adaptadores e injeta nos casos de uso
tests/
├── unit/          domínio e casos de uso, com dublês das portas
└── integration/   adaptadores contra dublês da infraestrutura (moto para a AWS)
```

Regras:

- **`domain` não importa nada** de framework, banco, AWS ou de outra camada do
  serviço: só a biblioteca padrão.
- **`application` importa só `domain` e a biblioteca padrão.** Módulos como
  `tempfile` e `zipfile` podem ser usados direto no caso de uso; framework,
  banco e AWS ficam atrás de uma porta. As portas são `Protocol` do módulo
  `typing`, declaradas em `application`, com o nome do que o caso de uso
  precisa (ex.: `RepositorioDeVideos`, `ArmazenamentoDeArquivos`), não da
  tecnologia.
- **`adapters` implementa as portas.** É a única camada que importa FastAPI,
  SQLAlchemy ou boto3.
- **`main.py` é o único lugar que conhece as implementações concretas.** Nada
  de container de injeção de dependência: a composição é código Python simples.

### 5. Estrutura de referência de cada repositório

**`fiapx-video-api`** (pacote `video_api`):

```
fiapx-video-api/
├── src/video_api/
│   ├── domain/            Video, StatusVideo e as transições de status (#4)
│   ├── application/       casos de uso (solicitar upload, confirmar, listar, baixar, registrar resultado) e portas
│   ├── adapters/
│   │   ├── http/          rotas FastAPI e schemas Pydantic de entrada e saída
│   │   ├── db/            repositório SQLAlchemy
│   │   ├── s3/            URLs pré-assinadas e HeadObject
│   │   ├── sqs/           publicador do job e consumidor de resultados
│   │   ├── ses/           envio do e-mail de erro
│   │   └── cognito/       busca do e-mail do usuário
│   └── main.py
├── alembic/               migrações (#4)
├── tests/{unit,integration}/
├── k8s/                   manifests da API e do consumidor (#6)
├── docs/                  ADRs e arquitetura de todo o sistema
├── Dockerfile
├── pyproject.toml
└── uv.lock
```

**`fiapx-video-worker`** (pacote `video_worker`):

```
fiapx-video-worker/
├── src/video_worker/
│   ├── domain/            Job, regra de extração (1 frame/s, formatos aceitos), classificação do erro
│   ├── application/       caso de uso processar vídeo e portas
│   ├── adapters/
│   │   ├── sqs/           consumidor de jobs, publicador de resultados e, se confirmado, consumidor da DLQ (ADR-0003)
│   │   ├── s3/            download do vídeo e upload do zip
│   │   └── ffmpeg/        chamada ao ffmpeg por subprocess
│   └── main.py            composição, pool de threads e tratamento do SIGTERM
├── tests/{unit,integration}/
├── k8s/                   manifests do worker (#6)
├── Dockerfile
├── pyproject.toml
└── uv.lock
```

A documentação de arquitetura do sistema inteiro fica em `fiapx-video-api/docs/`;
o worker só tem o próprio README.

## Alternativas consideradas

### Um serviço só (monólito, como o projeto base)

Descartado. A API e o processamento escalariam juntos: para ter mais
ffmpeg em paralelo, seria preciso subir mais réplicas da API, e um pico de
vídeos disputaria CPU com as requisições de status.

### Worker escrevendo o status direto no banco

Descartado. Elimina a fila de resultados, mas o worker passa a precisar de
credencial, de rede até o RDS e de conhecer o esquema da `video-api`. Os dois
serviços voltariam a ser um só no banco, e cada migração afetaria os dois.

### Três ou mais serviços (ex.: notificação separada)

Descartado. A notificação é um efeito do resultado que a `video-api` já
consome, com uma chamada ao SES. Um serviço a mais é mais um repositório, uma
pipeline, uma imagem e um Deployment, sem requisito que peça isso.

### Consumidor de resultados numa thread do pod HTTP

Descartado. Economiza um Deployment, mas cada réplica HTTP do HPA viraria
também um consumidor, e uma falha no consumo derrubaria a API. Era a
alternativa da pendência do Epic #13, decidida pelo Deployment separado.

### Camadas por tipo (`controllers/`, `services/`, `repositories/`)

Descartado. É a estrutura mais comum em FastAPI, mas não impede o caso de uso
de importar o SQLAlchemy. A hexagonal deixa a regra de dependência visível
nas pastas e permite testar os casos de uso sem banco nem AWS.

## Consequências positivas

- Cada serviço escala pelo seu gargalo: API por requisições, worker por CPU
  (HPA, ADR-0003).
- Domínio e casos de uso testáveis sem infraestrutura, o que ajuda a chegar
  aos 80% de cobertura ([ADR-0001](./0001-linguagem-e-stack.md)).
- Os dois serviços têm o mesmo esqueleto: quem conhece um, navega no outro.

## Consequências negativas

- O status do vídeo é eventualmente consistente: muda quando a API consome o
  resultado, não quando o worker termina.
- Mais peças do que o projeto base: duas imagens, três Deployments e duas filas.
- A hexagonal exige uma porta e um adaptador por dependência externa, mesmo
  quando há uma só implementação.

## Riscos

- **Baixo:** a divisão segue o perfil de carga e não depende de decisão
  ainda aberta.

## Referências

- Hackathon Fase 5, p.2 e p.3
- Projeto base da FIAP X (`main.go`)
- Issues #2 (esta decisão), #3 (mensageria), #4 (persistência), #13 e #20
  (Epics dos serviços), #14 e #21 (esqueletos), #18 e #19 (consumidor e e-mail)
- `async-furious-project`: ADR-0006 (Clean Architecture e DDD na Fase 4)
- [`typing.Protocol`](https://docs.python.org/3.14/library/typing.html#typing.Protocol)
