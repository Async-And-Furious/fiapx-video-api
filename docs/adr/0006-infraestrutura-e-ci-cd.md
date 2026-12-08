# ADR-0006: Infraestrutura, repositórios e CI/CD da Fase 5

## Status

Proposta. Fecha a #6 e registra as decisões do Epic 2 (#7). Diagrama, rede,
permissões e custo: [infrastructure.md](../architecture/infrastructure.md).

## Contexto

A Fase 5 usa a mesma conta AWS da Fase 4 (conta normal, não Academy). A Fase 4
está em avaliação: nenhum repo, state, bucket ou recurso dela é alterado ou
reaproveitado. Por isso a infra é **copiada** para o `fiapx-infra` e adaptada.

O código da Fase 4 tem ramos de Academy (`aws_academy`, `lab_role_arn`,
`vendor/eks`) e scripts de destroy que existem porque o RDS fica em outro repo e
em outro state. Na Fase 5 nada disso é necessário.

## Decisão

### 1. Repositórios

| Repo | Guarda |
|---|---|
| `fiapx-video-api` | API e consumidor, manifests em `k8s/`, `docs/` e as issues |
| `fiapx-video-worker` | Worker e manifests em `k8s/` |
| `fiapx-infra` | Terraform (`base` e `runtime`), bootstrap do state e workflows `up`/`down` |

Cada serviço aplica os próprios manifests ([ADR-0002](./0002-divisao-em-servicos.md), §5).
O `fiapx-infra` entrega o cluster, um namespace por serviço (`video-api` e
`video-worker`), o ECR, as filas e as roles.

### 2. Dois states num bucket próprio

- Bucket `fiapx-tfstate-<conta>`, criado pelo `bootstrap-backend.sh`, com as chaves
  `fiapx-infra/base/terraform.tfstate` e `fiapx-infra/runtime/terraform.tfstate`
  e `use_lockfile = true` (Terraform ≥ 1.11). A Fase 4 usa `tc3-tfstate-<conta>`.
- **`base`**, sempre no ar, custa quase zero: ECR, S3, SQS e DLQs, Cognito, SES
  e os alarmes das filas.
- **`runtime`**, liga e desliga: VPC, EKS, ALB, API Gateway, RDS, segredo do banco
  e roles do Pod Identity. Lê o `base` por `terraform_remote_state`.
- `up` aplica `base` e depois `runtime`; `down` destrói só o `runtime`. O que
  sobrevive ao `down` está em [infrastructure.md](../architecture/infrastructure.md#o-que-sobrevive-ao-down).
- Todo nome usa o prefixo `fiapx-` (`fiapx-hml-*` por ambiente). Nenhum `tc3-*`.

### 3. EKS Pod Identity, não IRSA

O SCP da conta nega `iam:*Provider*`, então não há provedor OIDC do cluster nem
IRSA. Cada aplicação tem uma role e uma `aws_eks_pod_identity_association`
para a ServiceAccount do seu namespace (`video-api/video-api` e
`video-worker/video-worker`), com o addon `eks-pod-identity-agent` e
`enable_irsa = false`. As roles ficam no `runtime`, como acordado na #12.

### 4. Ambiente, cluster e rede

- Só `hml`, em `us-east-2`, com as tags `Project=fiapx`, `Environment=hml` e
  `ManagedBy=terraform`.
- EKS com o módulo `terraform-aws-modules/eks` 20.37.2 do registry, sem o
  `vendor/eks` da Fase 4. A versão do Kubernetes é fixada no primeiro apply.
- 2 nós `t3.medium` SPOT em subnets privadas. HPA com `metrics-server`, sem KEDA
  ([ADR-0003](./0003-mensageria-e-processamento-assincrono.md), §4).
- VPC `10.0.0.0/16` em 2 AZs, com um NAT. Nós, ALB e RDS ficam em subnets privadas.
- RDS PostgreSQL 16 `db.t4g.micro`, privado. A porta 5432 aceita só o SG dos nós.
- Borda: API Gateway HTTP API → VPC Link → ALB interno → pods, com o JWT
  authorizer do Cognito ([#5](https://github.com/Async-And-Furious/fiapx-video-api/issues/5)).

### 5. Cópia da Fase 4

Origem: `origin/develop` de `repo-k8s-infra` e `repo-db-infra`, lido em 07/12/2026,
e o API Gateway de `repo-auth-serverless/infra/hml/main.tf`.

| Origem (Fase 4) | Destino (`fiapx-infra`) | O que muda |
|---|---|---|
| `repo-k8s-infra/modules/vpc/` | `runtime/modules/vpc/` | Só os nomes |
| `repo-k8s-infra/modules/eks/` | `runtime/eks.tf` | Sem Academy, sem IRSA, sem EBS CSI |
| `repo-k8s-infra/modules/ecr/` | `base/modules/ecr/` | Repos `fiapx-hml-video-api` e `fiapx-hml-video-worker` |
| `repo-k8s-infra/modules/alb/` | `runtime/modules/alb/` | Um target group (a API) |
| `repo-k8s-infra/main.tf`: helm do LB Controller, `metrics-server`, `nri-bundle` | `runtime/` | Cluster `fiapx-hml`; sem os `newrelic_*` da Fase 4 ([ADR-0007](./0007-observabilidade.md)) |
| `repo-k8s-infra/main.tf`: namespaces | `runtime/` | `video-api` e `video-worker`, um por serviço |
| `repo-k8s-infra/versions.tf` e `.terraform.lock.hcl` | `base/` e `runtime/` | Sem mudança |
| `repo-k8s-infra/.github/workflows/` (`ci`, `up`, `down`, `trivy`) | `.github/workflows/` | Sem Academy; `down` só do `runtime` |
| `repo-k8s-infra/.github/scripts/bootstrap-backend.sh` | `scripts/` | Bucket e chaves novos |
| `repo-db-infra/backend.tf` | `base/` e `runtime/` | Chave nova |
| `repo-db-infra/modules/rds/` | `runtime/modules/rds/` | Ingresso pelo SG dos nós; sem `destroy_mode` |
| `repo-db-infra/modules/service-secrets/` | `runtime/modules/service-secrets/` | Um segredo (`video-api`) |
| `repo-auth-serverless/infra/hml/main.tf`: API Gateway e VPC Link | `runtime/modules/api-gateway/` | JWT do Cognito no lugar do authorizer Lambda |

**Não copiado:** `vendor/eks`, Kafka, StorageClass `gp3`, `docdb-read-model`, os
scripts de inspeção e validação do destroy, as variáveis de Academy e as Lambdas
de CPF.

**Novo:** Cognito, bucket S3 (`videos/` e `zips/`), SQS de jobs e de resultados com
DLQ ([ADR-0003](./0003-mensageria-e-processamento-assincrono.md)), identidade do
SES e as roles do Pod Identity.

### 6. Pipelines

Em todos os repos a `main` é protegida e exige PR. **(gate)** reprova o PR. O deploy
só roda com o ambiente no ar; sem cluster, o job termina com aviso.

| Etapa | `video-api` | `video-worker` | `fiapx-infra` |
|---|---|---|---|
| Lint e tipos (gate) | `ruff`, `mypy` | `ruff`, `mypy` | `terraform fmt -check`, `validate` |
| Testes (gate) | `pytest`, cobertura ≥ 80% | `pytest`, cobertura ≥ 80%, com `ffmpeg` | — |
| Contrato (gate) | OpenAPI igual a `docs/openapi.json` | — | — |
| Qualidade | SonarCloud | SonarCloud | — |
| Imagem | Multi-stage `python:3.14-slim` | Idem, com `ffmpeg` | — |
| Segurança (gate) | OWASP ZAP e Trivy na imagem | Trivy na imagem | `trivy config` |
| Publicação | ECR, tag = SHA | ECR, tag = SHA | `terraform plan` como artefato |
| Deploy (gate) | `kubectl apply -f k8s/` e `rollout status` | Idem | `up` e `down` manuais |

## Alternativas descartadas

- **Um state só:** o `down` apagaria ECR, S3, Cognito e as filas.
- **Bucket da Fase 4 com outra chave:** um erro de chave atingiria o state da Fase 4.
- **IRSA:** inviável com o SCP.
- **Ambiente PROD:** o enunciado não pede, e dobraria o custo.

## Pendências (decisão do grupo)

1. **Credencial do CI na AWS.** O OIDC do GitHub precisa de um provedor que o SCP
   bloqueia. Recomendada: OIDC se um admin confirmar que o provedor existe; senão,
   chaves de um usuário IAM exclusivo para os repos `fiapx-*`.
2. **Acesso do CI à API do EKS.** Recomendada: endpoint público com o IP do runner
   liberado a cada execução, como na Fase 4.
3. **Falta de SPOT no `up`.** Recomendada: tentar de novo; On-Demand se repetir.
4. **Expiração de `videos/` no S3.** Recomendada: 1 dia; `zips/` não expira.
5. **Limiar do Trivy.** Recomendada: `CRITICAL`.
6. **Banco zerado a cada `up`.** O RDS fica no `runtime`, sem snapshot. Recomendada:
   aceitar, porque o Alembic recria o esquema no deploy.

## Consequências

- O `down` desliga o que custa, e o `up` volta com o mesmo ECR, bucket e usuários.
- Não há chave de longa duração nos pods, e o state da Fase 4 fica fora de alcance.
- Em contrapartida, são dois diretórios Terraform com ordem fixa, e o primeiro `up`
  depende das pendências 1 e 2.
- Riscos: a cota de 5 VPCs e 5 IPs elásticos por região, com a Fase 4 no ar; a
  interrupção de SPOT ([ADR-0003](./0003-mensageria-e-processamento-assincrono.md), §8);
  e a cópia divergir da Fase 4. A tabela do §5 é a referência.

## Referências

- `MDs da fase 5/fase5-decisoes-epico2.md` (2.1 a 2.8) e `fase5-decisoes-epico1.md` (5.1 a 5.4)
- [ADR-0002](./0002-divisao-em-servicos.md), [ADR-0003](./0003-mensageria-e-processamento-assincrono.md), [ADR-0007](./0007-observabilidade.md)
- [Amazon EKS Pod Identity](https://docs.aws.amazon.com/eks/latest/userguide/pod-identities.html)
