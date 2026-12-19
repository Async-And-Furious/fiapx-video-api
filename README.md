# fiapx-video-api

API da FIAP X (Fase 5): cadastra o vídeo, devolve a URL de upload, lista o status,
entrega o zip e consome o resultado do processamento. Por enquanto é o esqueleto
(#14): health checks, autenticação, migração do banco e esteira de CI/CD.

Também guarda a documentação de arquitetura do sistema inteiro, em [`docs/`](docs/).

## Estrutura

```
src/video_api/
├── domain/         # regras puras, sem framework ou AWS
├── application/    # casos de uso e portas (typing.Protocol)
├── adapters/
│   ├── http/       # rotas FastAPI e validação do JWT
│   ├── db/         # conexão e modelos SQLAlchemy
│   └── logs.py     # logs em JSON
├── configuracao.py # variáveis de ambiente e segredo do banco
├── main.py         # composition root da API
└── consumidor.py   # processo da fila de resultados (consome a partir da #18)
alembic/            # migrações: o script de criação do banco
k8s/                # Namespace, ServiceAccount, ConfigMap, Job, Deployments, Service, TargetGroupBinding
tests/
```

## Desenvolvimento

Pré-requisitos: [uv](https://docs.astral.sh/uv/) (baixa o Python 3.14 sozinho) e
Docker, para o PostgreSQL.

```bash
uv sync                                   # dependências (uv.lock)
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest --cov                       # cobertura mínima: 80%
uv run python scripts/exportar_openapi.py # depois de mudar uma rota
```

O teste da migração só roda com `DATABASE_URL` definida. No PowerShell:

```powershell
docker run -d --name fiapx-postgres -e POSTGRES_PASSWORD=local -e POSTGRES_DB=fiapx -p 5432:5432 postgres:16
$env:DATABASE_URL = "postgresql+psycopg://postgres:local@127.0.0.1:5432/fiapx"
uv run alembic upgrade head
```

Subir a API local (o JWT só é conferido nas rotas protegidas):

```powershell
$env:COGNITO_USER_POOL_ID = "us-east-2_local"
$env:COGNITO_CLIENT_ID = "local"
uv run python -m video_api.main
```

Swagger em <http://localhost:8000/docs>.

## Endpoints

| Método | Rota | Token | Resposta |
|---|---|---|---|
| GET | `/health/live` | não | 200 se o processo está no ar |
| GET | `/health/ready` | não | 200 com o banco acessível, senão 503 |

As rotas de vídeo chegam nas #15 a #17. Elas usam a dependência `UsuarioAtual`,
que valida o access token do Cognito (assinatura, emissor, validade e client) e
entrega o `sub`.

## Logs

JSON no stdout, uma linha por evento, no mesmo formato do `video-worker` (ADR-0007):
`timestamp`, `level`, `logger`, `message`, `service` e, quando houver, `video_id`,
`user_id` e `event_id`. O agente da New Relic envia os logs com o APM (logs in context),
e esses três campos viram atributos pesquisáveis.

- Em rota com `UsuarioAtual`, todo log da requisição já sai com o `user_id`, sem `extra=`.
- Para o `video_id` (rota) e o `event_id` (consumidor de resultados), abra
  `with correlacao(video_id=...):`, de `video_api.application.correlacao`.
- Nunca logar token, URL pré-assinada nem e-mail. Um teste confere que o token não aparece
  nem em `DEBUG`.

## Métricas de negócio

Eventos customizados na New Relic (#28), pela porta `application/metricas.py`
(`MetricasDeNegocio`) e pelo adapter `adapters/metricas.py` (`MetricasNewRelic`).
Têm só ids e status, sem dado pessoal:

| Evento | Quem registra | Atributos |
|---|---|---|
| `UploadSolicitadoMetric` | Solicitar upload (#15) | `video_id` |
| `UploadConfirmadoMetric` | Confirmar upload (#16) | `video_id` |
| `VideoStatusMudou` | Toda mudança de status (#16 e #18) | `video_id`, `de`, `para` |

Os casos de uso recebem a porta pelo construtor; nos testes, use `SemMetricas`.
Uma falha do agente vira aviso no log e não afeta a requisição.

## Configuração

| Variável | Padrão | Descrição |
|---|---|---|
| `DATABASE_URL` | — | Conexão direta (local e CI). Tem prioridade sobre o segredo |
| `DB_SECRET_ID` | — | Segredo do RDS no Secrets Manager: `{username, password, host, port, dbname}` |
| `DB_CA_BUNDLE` | `/app/certs/global-bundle.pem` | Certificados do RDS (`sslmode=verify-full`) |
| `COGNITO_USER_POOL_ID` | obrigatória | User Pool que emite os tokens |
| `COGNITO_CLIENT_ID` | obrigatória | App client aceito |
| `AWS_REGION` | `us-east-2` | Região AWS |
| `NEW_RELIC_LICENSE_KEY` | — | Sem ela, o agente não reporta |
| `NEW_RELIC_APP_NAME` | — | `fiapx-video-api-hml` em HML |

Configuração inválida: a API registra o erro e sai com código `2`.

## Banco

```bash
uv run alembic upgrade head                      # aplica
uv run alembic upgrade head --sql > schema.sql   # gera o SQL (entregável da p.4)
uv run alembic revision -m "descrição"           # nova migração
```

## Teste ponta a ponta (HML)

Os cenários de [`processar_video.feature`](tests/e2e/features/processar_video.feature)
cobrem o caminho feliz e o de erro (#34). Só rodam com `-m e2e`; o `pytest` normal os
ignora. Sem as variáveis, falham em vez de pular.

```bash
uv run pytest tests/e2e -m e2e -v   # ou o workflow "E2E HML"
```

- O usuário do caminho feliz é criado e apagado pelo teste. O do caminho de erro fica no
  Cognito, porque a API busca o e-mail dele depois que o vídeo vai para `ERRO`.
- A chegada do e-mail é conferida à mão.
- A credencial AWS precisa de `AdminCreateUser`, `AdminSetUserPassword` e `AdminDeleteUser`
  no User Pool, e o app client, do fluxo `USER_PASSWORD_AUTH` sem *client secret*.
- `E2E_ESPERA_MAXIMA_S` (600) e `E2E_INTERVALO_S` (5) são opcionais.

O contrato vem das #15 a #17. Os cards não fecham dois nomes, e o teste assume `itens` na
listagem e `url` no download. Se a API usar outros, mudar em `tests/e2e/cliente.py` e
`scripts/demo.sh`.

`scripts/demo.sh <video>` faz o mesmo fluxo pelo terminal, para a gravação do vídeo. Precisa
de `aws`, `curl` e `jq`, e das variáveis descritas no início do script.

## Esteira

| Workflow | Quando | O que faz |
|---|---|---|
| `ci.yml` | todo PR e push na `main` | **tests**: ruff, mypy, contrato OpenAPI, pytest com cobertura ≥ 80% (com PostgreSQL). **sonar**: Quality Gate bloqueante. **imagem**: build, usuário não-root, Trivy, API no ar, OWASP ZAP e SIGTERM. |
| `deploy-hml.yml` | push na `main` e `workflow_dispatch` | Imagem no ECR, Job de migração e rollout no namespace `video-api`. Com o ambiente desligado ou sem as variáveis, termina com aviso, sem implantar. |
| `e2e-hml.yml` | `workflow_dispatch` | Teste ponta a ponta contra o HML no ar (ver abaixo). |

### Secrets e variáveis

| Nome | Tipo | Onde | Uso |
|---|---|---|---|
| `SONAR_TOKEN` | secret | repositório | Projeto `Async-And-Furious_fiapx-video-api` no SonarCloud |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN` | secret | environment `hml` | ECR e EKS (o session token é opcional) |
| `NEW_RELIC_LICENSE_KEY` | secret | environment `hml` | Agente da New Relic (opcional) |
| `EKS_CLUSTER_NAME`, `TARGET_GROUP_ARN` | variável | environment `hml` | Cluster e target group do ALB (#9) |
| `DB_SECRET_ID` | variável | environment `hml` | Segredo do RDS (#10) |
| `COGNITO_USER_POOL_ID`, `COGNITO_CLIENT_ID` | variável | environment `hml` | Cognito (#12) |
| `E2E_API_URL` | variável | environment `hml` | URL do API Gateway, para o teste ponta a ponta |
| `E2E_EMAIL_ERRO`, `E2E_SENHA` | secret | environment `hml` | Usuário que recebe o e-mail de erro (endereço verificado no SES) e a senha dos usuários de teste |
| `AWS_REGION`, `ECR_REPOSITORY` | variável | environment `hml` | Opcionais; padrões: `us-east-2` e `fiapx-hml-video-api` |

O pod acessa a AWS por **EKS Pod Identity** (ServiceAccount `video-api/video-api`,
associação na #12): nenhuma credencial fixa.
