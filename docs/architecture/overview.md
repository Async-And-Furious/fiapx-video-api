# Visão geral da arquitetura (Fase 5, FIAP X)

> Diagrama de contexto e de containers do sistema de processamento de vídeo.
> As decisões estão nas ADRs: stack na
> [ADR-0001](../adr/0001-linguagem-e-stack.md), serviços e estrutura na
> [ADR-0002](../adr/0002-divisao-em-servicos.md), mensageria na
> [ADR-0003](../adr/0003-mensageria-e-processamento-assincrono.md). O fluxo
> passo a passo, do upload ao zip ou ao e-mail de erro, está em
> [processing-flow.md](./processing-flow.md). Infra e CI/CD na
> [ADR-0006](../adr/0006-infraestrutura-e-ci-cd.md), observabilidade na
> [ADR-0007](../adr/0007-observabilidade.md).

## 1. Contexto

O usuário envia vídeos e baixa um `.zip` com os frames. Não há frontend: a
demonstração é por Swagger, Postman ou curl.

```mermaid
flowchart LR
    usuario(["Usuário<br/>Swagger, Postman ou curl"])
    sistema["Sistema FIAP X<br/>recebe vídeos, extrai 1 frame/s<br/>e devolve um .zip"]
    email(["Caixa de e-mail<br/>do usuário"])
    nr["New Relic<br/>(externo)"]

    usuario -->|"login, envio do vídeo,<br/>status e download"| sistema
    sistema -->|"e-mail quando o<br/>processamento falha"| email
    sistema -->|"traces, métricas e logs"| nr
```

| Ator ou sistema | Papel |
|---|---|
| Usuário | Cria conta, faz login com usuário e senha, envia vídeos, acompanha o status e baixa o zip |
| Caixa de e-mail | Recebe a notificação de erro (requisito da p.3) |
| New Relic | Observabilidade, com a mesma conta das Fases 3 e 4 (#6) |

## 2. Containers

Tudo roda na AWS, numa infraestrutura própria da Fase 5 (`fiapx-infra`,
#7), separada da Fase 4.

```mermaid
flowchart TB
    usuario(["Usuário"])

    subgraph AWS["AWS (infraestrutura própria da Fase 5)"]
        cognito["Cognito User Pool<br/>usuário e senha, emite o JWT"]
        gw["API Gateway HTTP API<br/>JWT authorizer do Cognito"]
        alb["ALB interno<br/>via VPC link"]

        subgraph EKS["EKS"]
            apiHttp["video-api: HTTP<br/>FastAPI"]
            apiCons["video-api: consumidor<br/>de resultados"]
            worker["video-worker<br/>pool de threads + ffmpeg"]
        end

        rds[("PostgreSQL (RDS)<br/>tabela video<br/>só da video-api")]
        s3[("S3<br/>videos/ e zips/")]
        qJobs[["SQS jobs<br/>+ DLQ"]]
        qRes[["SQS resultados<br/>+ DLQ"]]
        ses["SES<br/>e-mail de erro"]
    end

    nr["New Relic"]

    usuario -->|"login"| cognito
    usuario -->|"HTTPS + JWT"| gw
    gw --> alb --> apiHttp
    usuario -->|"PUT e GET por<br/>URL pré-assinada"| s3

    apiHttp -->|"cadastra e lista vídeos"| rds
    apiHttp -->|"gera URLs, confere upload"| s3
    apiHttp -->|"VideoProcessamentoSolicitado"| qJobs

    qJobs --> worker
    worker -->|"baixa o vídeo, envia o zip"| s3
    worker -->|"VideoProcessado, VideoFalhou"| qRes

    qRes --> apiCons
    apiCons -->|"atualiza o status"| rds
    apiCons -->|"busca o e-mail"| cognito
    apiCons -->|"envia o e-mail"| ses

    EKS -.->|"agente Python"| nr
```

| Container | Repositório | Responsabilidade |
|---|---|---|
| `video-api`: HTTP | `fiapx-video-api` | Rotas autenticadas: cadastrar vídeo, confirmar upload, listar status, URL de download |
| `video-api`: consumidor | `fiapx-video-api` | Consome a fila de resultados, atualiza o status e envia o e-mail de erro. Mesma imagem, outro comando |
| `video-worker` | `fiapx-video-worker` | Consome a fila de jobs, extrai os frames, gera o zip e publica o resultado. Sem acesso ao banco |
| PostgreSQL (RDS) | `fiapx-infra` | Metadados e status dos vídeos (#4) |
| S3 | `fiapx-infra` | Vídeos enviados e zips gerados (#4) |
| SQS jobs e resultados, com DLQ | `fiapx-infra` | Comunicação entre os serviços (ADR-0003, #11) |
| Cognito, API Gateway, ALB | `fiapx-infra` | Login e borda (#5) |
| SES | `fiapx-infra` | Envio do e-mail de erro (#11, #19) |

Regras que o diagrama mostra:

- **O vídeo não passa pela API:** o usuário envia e baixa direto do S3, por URL
  pré-assinada; a borda limita o payload a 10 MB.
- **O worker não acessa o banco:** só a `video-api` escreve no PostgreSQL;
  o worker fala com ela por evento (ADR-0002).
- **Nenhuma chamada REST entre os serviços:** só as duas filas.

Topologia de rede e de implantação: [infrastructure.md](./infrastructure.md).
Infraestrutura, state e pipelines: [ADR-0006](../adr/0006-infraestrutura-e-ci-cd.md).
