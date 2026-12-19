# fiapx-video-api

A API da FIAP X (Fase 5) é responsável pelo cadastro de vídeos, pelas URLs
temporárias de upload e download, pelo envio à fila e pela consulta de status.
O worker extrai os quadros e gera o ZIP. Esta versão da API oferece health
checks, autenticação, migração do banco e CI/CD. As rotas de vídeo e o consumo
dos resultados entram nas #15 a #18.
[Divisão de responsabilidades](docs/adr/0002-divisao-em-servicos.md)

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
uv sync --frozen                          # dependências (uv.lock)
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest tests/unit --cov            # cobertura mínima: 80%
uv run python scripts/exportar_openapi.py # depois de mudar uma rota
```

O teste de integração é pulado sem `DATABASE_URL`. Ele reverte e reaplica a
migração, então aponte essa variável apenas para um PostgreSQL local descartável.
Os testes unitários simulam o Secrets Manager com `moto` e validam o JWT com
chaves geradas no teste, sem consultar o Cognito. A suíte atual roda sem
credenciais reais nem serviços externos.

No PowerShell, inicie o banco e aguarde `pg_isready` indicar que ele aceita
conexões antes de rodar a migração e a suíte completa:

```powershell
docker run --rm -d --name fiapx-postgres -e POSTGRES_PASSWORD=local -e POSTGRES_DB=fiapx -p 127.0.0.1:5432:5432 postgres:16
docker exec fiapx-postgres pg_isready -h 127.0.0.1 -U postgres -d fiapx
$env:DATABASE_URL = "postgresql+psycopg://postgres:local@127.0.0.1:5432/fiapx"
uv run alembic upgrade head
uv run pytest --cov
```

Subir a API local (o JWT só é conferido nas rotas protegidas):

```powershell
$env:COGNITO_USER_POOL_ID = "us-east-2_local"
$env:COGNITO_CLIENT_ID = "local"
uv run python -m video_api.main
```

Swagger em <http://localhost:8000/docs>.

Ao terminar, pare o banco descartável com `docker stop fiapx-postgres` e limpe
a variável no PowerShell com `Remove-Item Env:DATABASE_URL`.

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
uv run alembic revision -m "descrição"           # nova migração
```

Para regenerar [`docs/schema.sql`](docs/schema.sql) a partir das migrações,
execute o bloco em Bash na raiz do repositório após `uv sync --frozen`.
O modo offline gera o SQL da primeira revisão até `head` sem conectar ao
banco nem ler segredos.
[Modelo de dados](docs/architecture/data-model.md)

```bash
(
  schema=$(mktemp docs/schema.sql.XXXXXX) || exit 1
  trap 'rm -f -- "$schema"' EXIT
  uv run --frozen --no-sync alembic upgrade head --sql > "$schema" &&
    test -s "$schema" &&
    mv "$schema" docs/schema.sql
)
```

Inclua `docs/schema.sql` no mesmo PR que altera a migração. O CI compara o
arquivo versionado com o SQL regenerado e inclui o schema no artefato
`relatorios`.

## Esteira

Em homologação, siga o guia do
[fiapx-infra](https://github.com/Async-And-Furious/fiapx-infra) para preparar
`base` e depois `runtime`. Com o ambiente `hml` configurado e o cluster ativo,
o workflow **Deploy HML** pode ser executado na `main` pela aba **Actions**.
Ele publica a imagem no ECR com o SHA do commit, executa a migração e atualiza
os serviços no Kubernetes. Após o rollout e com a rota publicada no API Gateway,
`GET /health/ready` deve retornar 200.

| Workflow | Quando | O que faz |
|---|---|---|
| `ci.yml` | todo PR e push na `main` | **tests**: ruff, mypy, contrato OpenAPI, pytest com cobertura ≥ 80% (com PostgreSQL) e conferência do schema SQL. **sonar**: Quality Gate bloqueante. **imagem**: build, usuário não-root, Trivy, API no ar, OWASP ZAP e SIGTERM. |
| `deploy-hml.yml` | push na `main` que altera arquivos do deploy ou execução manual na `main` | Imagem no ECR, Job de migração e rollout no namespace `video-api`. Com o ambiente desligado ou sem as variáveis, termina com aviso, sem implantar. |

### Secrets e variáveis

| Nome | Tipo | Onde | Uso |
|---|---|---|---|
| `SONAR_TOKEN` | secret | repositório | Projeto `Async-And-Furious_fiapx-video-api` no SonarCloud |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN` | secret | environment `hml` | ECR e EKS (o session token é opcional) |
| `NEW_RELIC_LICENSE_KEY` | secret | environment `hml` | Agente da New Relic (opcional) |
| `EKS_CLUSTER_NAME`, `TARGET_GROUP_ARN` | variável | environment `hml` | Cluster e target group do ALB (#9) |
| `DB_SECRET_ID` | variável | environment `hml` | Segredo do RDS (#10) |
| `COGNITO_USER_POOL_ID`, `COGNITO_CLIENT_ID` | variável | environment `hml` | Cognito (#12) |
| `AWS_REGION`, `ECR_REPOSITORY` | variável | environment `hml` | Opcionais; padrões: `us-east-2` e `fiapx-hml-video-api` |

O pod acessa a AWS por **EKS Pod Identity** (ServiceAccount `video-api/video-api`,
associação na #12): nenhuma credencial fixa.
