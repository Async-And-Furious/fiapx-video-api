# ADR-0001: Linguagem e stack da Fase 5 (Python 3.14)

## Status

Proposta (aguarda validação do grupo). A linguagem foi decidida pelo grupo em
19/11/2026; esta ADR registra a decisão e fecha a stack e as versões.

## Contexto

O enunciado da Fase 5 não fixa linguagem (p.2 e p.3). O projeto base da FIAP X
é um `main.go` em Go + Gin e serve só como referência da regra de negócio:
1 frame por segundo (`ffmpeg -vf fps=1`) e os formatos
`.mp4 .avi .mov .mkv .wmv .flv .webm`.

As Fases 1 a 4 foram feitas em NestJS/TypeScript. A diretriz da Fase 5 é ficar
o mais perto possível das fases anteriores: mesma AWS, mesmo EKS, mesmo
Terraform, mesma New Relic, mesma esteira de qualidade. A linguagem é a
principal exceção.

A carga de trabalho tem duas formas (ver
[ADR-0002](./0002-divisao-em-servicos.md)):

- **`video-api`:** CRUD pequeno sobre PostgreSQL, URLs pré-assinadas do S3,
  consumo de fila e envio de e-mail. É I/O, com pouca CPU.
- **`video-worker`:** chama o ffmpeg, que é CPU-bound mas roda **fora do
  interpretador**, como subprocesso. O código Python só orquestra: baixa o
  vídeo, chama o ffmpeg, compacta e envia.

## Decisão

### Linguagem

**Python 3.14**, com a imagem base `python:3.14-slim` nos dois serviços.

### Stack

A tabela fixa a linha de versão (major.minor). A versão exata fica no
`uv.lock` de cada repositório: subir dentro da linha é rotina; trocar de major
passa por esta ADR.

| Camada | Escolha | Versão | Observação |
|---|---|---|---|
| HTTP (`video-api`) | FastAPI + Uvicorn | 0.165 / 0.55 | Gera o OpenAPI/Swagger sozinho; Uvicorn é o servidor ASGI |
| Validação | Pydantic | 2.14 | Vem com o FastAPI; valida entrada e configuração |
| AWS (S3, SQS, SES, Cognito) | boto3 | 1.44 | SDK oficial da AWS; credencial por EKS Pod Identity (#12) |
| Banco | SQLAlchemy + psycopg | 2.1 / 3.3 | ORM e driver do PostgreSQL |
| Migrações | Alembic | 1.20 | São o "script de criação do banco" da p.4 (#4) |
| Worker (`video-worker`) | Processo Python com threads limitadas pela concorrência e long polling no SQS | (biblioteca padrão) | ffmpeg via `subprocess`, instalado do pacote Debian na imagem. Concorrência e prazos na [ADR-0003](./0003-mensageria-e-processamento-assincrono.md) |
| Dependências | `uv` | 0.13 | `pyproject.toml` + `uv.lock`; o `uv sync --frozen` também é usado no build da imagem |
| Lint e formatação | `ruff` | 0.17 | Substitui o eslint e o prettier da Fase 4 |
| Tipos | `mypy` | 2.4 | Substitui o `tsc` da Fase 4 |
| Testes | `pytest` + `pytest-cov` | 9.2 / 7.1 | Cobertura mínima de **80%**, como na Fase 4 |
| Dublê da AWS nos testes | `moto` | 5.2 | S3, SQS e SES em memória, sem conta AWS |
| BDD | `pytest-bdd` | 9.0 | Só no teste ponta a ponta (#34) |
| Observabilidade | agente `newrelic` | 14.x | Instrumenta FastAPI, boto3 e psycopg sem código (#6, #27) |

Esteira de CI (SonarCloud, Trivy, OWASP ZAP, contrato OpenAPI), Dockerfile e
deploy: [ADR-0006](./0006-infraestrutura-e-ci-cd.md) (#6).

### Por que 3.14 e não 3.15

O Python 3.15 saiu em outubro de 2026, mas em 05/12/2026 o `boto3` e o agente
da New Relic ainda não declaram suporte a ele no PyPI. As duas bibliotecas
estão no caminho de todo request e de todo job. O 3.14 é suportado por toda a
tabela e recebe correções de segurança até outubro de 2030.

A versão *free-threaded* (`3.14t`) não é usada: o paralelismo que importa está
no ffmpeg, fora do interpretador.

### Código síncrono, não `async`

boto3, SQLAlchemy (no modo usado) e psycopg são chamados de forma
**síncrona**. Por isso:

- as rotas do FastAPI são `def`, não `async def`. O FastAPI roda rotas `def`
  num pool de threads; uma rota `async def` com chamada bloqueante travaria o
  event loop e todas as outras requisições do pod;
- o worker usa threads, não `asyncio`. O GIL não limita o paralelismo, porque
  a thread fica esperando o subprocesso do ffmpeg, e a espera libera o GIL.

Ficam de fora o `aioboto3` e o `asyncpg`: a API não tem volume que justifique
a segunda forma de escrever código.

## Alternativas consideradas

### Go (linguagem do projeto base)

- **A favor:** o projeto base já está em Go; binário estático e imagem
  pequena; goroutines baratas.
- **Contra:** curva de aprendizado para um grupo que vem de TypeScript nas
  Fases 1 a 4, num prazo curto (29/01/2027, com as festas no meio). O ganho de desempenho não aparece,
  porque o tempo do job está no ffmpeg, que é o mesmo em qualquer linguagem.
- **Descartada** pelo grupo em 19/11/2026.

### NestJS/TypeScript (Fases 1 a 4)

- **A favor:** fluência do grupo; os moldes da Fase 4 (CI, Dockerfile, Jest,
  configuração do SonarCloud e da New Relic) seriam reaproveitados quase sem
  mudança.
- **Contra:** o ecossistema de processamento de mídia e de ferramentas de
  teste da Fase 5 é mais natural em Python: boto3 é o SDK de referência da AWS,
  o teste de carga é em Locust (Python), e o FastAPI entrega o Swagger e a
  validação sem a camada de decorators do NestJS.
- **Descartada** pelo grupo em 19/11/2026.

### Python 3.13

Funciona com toda a tabela, mas tem um ano a menos de suporte (até outubro de 2029) e nenhuma
vantagem sobre o 3.14 para este projeto.

## Consequências positivas

- Swagger gerado pelo FastAPI serve de demonstração (não há frontend) e de
  contrato conferido no CI.
- Um único idioma nos dois serviços, nos testes ponta a ponta e no teste de
  carga.
- Stack com poucas peças: biblioteca padrão para concorrência, boto3 para toda
  a AWS, SQLAlchemy para o banco.

## Consequências negativas (custo assumido)

- **Os moldes da Fase 4 são refeitos para Python:** pipeline de CI (`ruff`,
  `mypy`, `pytest`, cobertura no SonarCloud), Dockerfile multi-stage com `uv`,
  configuração do agente da New Relic e a estrutura dos testes. É trabalho da
  Sprint 11 (#14 e #21), não reuso.
- A tipagem é verificada só no CI (`mypy`), não pelo compilador; boto3 tem
  tipos fracos, então os adaptadores AWS precisam de testes.
- O modelo síncrono limita a API a um request por thread. Para o volume do
  hackathon, basta; se não bastar, a saída é mais réplicas (HPA), não `async`.

## Riscos

- **Baixo:** todas as bibliotecas da tabela são maduras e suportam o 3.14.
- **Médio:** a experiência do grupo nas Fases 1 a 4 é em TypeScript. Mitigação:
  a estrutura de pastas é a mesma nos dois serviços
  ([ADR-0002](./0002-divisao-em-servicos.md)), e o esqueleto de cada um (#14,
  #21) é feito antes das Features.

## Referências

- Hackathon Fase 5, p.2 (desafio) e p.3 (requisitos)
- Projeto base da FIAP X (`main.go`): regra de extração
- Issues #2 (esta decisão), #4 (persistência), #6 (infra e CI), #14 e #21
  (esqueletos), #27 (instrumentação), #34 (BDD)
- `async-furious-project`: ADR-0007 (stack da Fase 4)
- [Python 3.14](https://docs.python.org/3.14/),
  [FastAPI: `async` ou não](https://fastapi.tiangolo.com/async/),
  [SQLAlchemy 2.1](https://docs.sqlalchemy.org/en/21/),
  [Alembic](https://alembic.sqlalchemy.org/),
  [uv](https://docs.astral.sh/uv/)
