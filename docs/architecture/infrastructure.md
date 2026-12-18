# Infraestrutura de implantação (Fase 5, HML)

> As decisões estão na [ADR-0006](../adr/0006-infraestrutura-e-ci-cd.md) e na
> [ADR-0007](../adr/0007-observabilidade.md). O fluxo de mensagens está em
> [processing-flow.md](./processing-flow.md).

## Diagrama de implantação

Região `us-east-2`. O que fica dentro da VPC pertence ao state `runtime`.

```mermaid
flowchart TB
    usuario(["Usuário"])
    ci(["GitHub Actions"])
    nr["New Relic"]

    subgraph AWS["AWS us-east-2"]
        subgraph REG["Serviços regionais"]
            cognito["Cognito"]
            apigw["API Gateway HTTP API<br/>JWT do Cognito"]
            s3[("S3<br/>videos/ e zips/")]
            qJobs[["SQS jobs + DLQ"]]
            qRes[["SQS resultados + DLQ"]]
            ses["SES"]
            ecr["ECR"]
            cw["CloudWatch"]
        end

        subgraph VPC["VPC 10.0.0.0/16, 2 AZs"]
            nat["NAT Gateway<br/>subnet pública"]
            subgraph PRIV["Subnets privadas"]
                alb["ALB interno"]
                subgraph EKS["EKS fiapx-hml, 2 nós t3.medium SPOT"]
                    apiHttp["video-api HTTP"]
                    apiCons["video-api consumidor"]
                    worker["video-worker"]
                    nri["nri-bundle"]
                end
                rds[("RDS PostgreSQL 16")]
            end
        end
    end

    usuario -->|"login"| cognito
    usuario -->|"HTTPS + JWT"| apigw
    apigw -->|"VPC Link"| alb --> apiHttp
    usuario -.->|"URL pré-assinada"| s3

    apiHttp --> rds
    apiCons --> rds
    apiHttp -->|"SendMessage"| qJobs --> worker
    worker -->|"frames e zip"| s3
    worker --> qRes --> apiCons
    apiCons -->|"AdminGetUser"| cognito
    apiCons -->|"e-mail de erro"| ses

    EKS -->|"saída para AWS e New Relic"| nat
    nri -.-> nr
    ci -->|"imagens"| ecr
    ci -->|"Terraform e kubectl"| EKS
```

## O que sobrevive ao `down`

| State | Recursos | Depois do `down` |
|---|---|---|
| `base` | ECR, S3, SQS e DLQs, Cognito, SES e a role da integração AWS da New Relic | Continuam, com usuários, zips, imagens e mensagens (14 dias) |
| `runtime` | VPC, NAT, EKS e Helm, ALB, API Gateway, RDS, segredo do banco, roles do Pod Identity | Destruídos. O banco volta vazio |
| Nenhum (bootstrap) | Bucket `fiapx-tfstate-<conta>` | Continua |

## Fronteiras de rede

| Origem | Destino | Porta | Restrição |
|---|---|---|---|
| Internet | API Gateway | 443 | Exige JWT válido |
| API Gateway | ALB interno | 80 | VPC Link, SG do ALB |
| ALB | Pods da `video-api` | Porta do container | SG do ALB → SG dos nós |
| Pods | RDS | 5432 | SG dos nós → SG do RDS, sem CIDR |
| Pods | APIs da AWS e New Relic | 443 | Saída pelo NAT |
| Usuário | S3 | 443 | Só por URL pré-assinada |
| GitHub Actions | API do EKS | 443 | Endpoint público com CIDR liberado ([pendência 2](../adr/0006-infraestrutura-e-ci-cd.md#pendências-decisão-do-grupo)) |

Nós, ALB e RDS não têm IP público. Os serviços não se chamam por rede: o único
canal entre eles é a fila.

## Permissões por role

| Role | Permissões |
|---|---|
| `video-api` | S3: `PutObject` em `videos/*`, `GetObject` em `videos/*` e `zips/*`, `ListBucket`. SQS: `SendMessage` na fila de jobs; `ReceiveMessage`, `DeleteMessage` e `ChangeMessageVisibility` na de resultados. SES: `SendEmail`. Cognito: `AdminGetUser` |
| `video-worker` | S3: `GetObject` em `videos/*` e `zips/*`, `PutObject` em `zips/*`, `ListBucket`. SQS: `ReceiveMessage`, `DeleteMessage` e `ChangeMessageVisibility` na fila de jobs e na DLQ dela; `SendMessage` na de resultados |

## Custo por hora

Preços de tabela da AWS para `us-east-2`, estimados em 07/12/2026 **sem conferência
online**. O `~` marca valores aproximados. Conferir na
[AWS Pricing Calculator](https://calculator.aws/) antes de usar o número.

| Recurso | US$/hora |
|---|---|
| EKS, control plane | 0,10 |
| NAT Gateway + IPv4 público | 0,05 |
| 2 × `t3.medium` SPOT (On-Demand: 0,083) | ~0,03 |
| ALB interno | 0,0225 |
| RDS `db.t4g.micro` + 20 GB | ~0,019 |
| Discos dos nós, Secrets Manager | ~0,005 |
| `base` (Cognito, S3, SQS, SES, ECR) | ~0 |
| **Total com o `runtime` no ar** | **~0,23** (~US$ 5,50/dia; ~0,28/h com On-Demand) |

Fora do total ficam os custos variáveis: o GB processado pelo NAT, o LCU do ALB,
as requisições do API Gateway e a ingestão na New Relic. O NAT e o control plane
cobram mesmo sem tráfego, por isso o `down` importa.
