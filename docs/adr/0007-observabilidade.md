# ADR-0007: Observabilidade da Fase 5

## Status

Proposta. Fecha a parte de observabilidade da #6. Os dashboards e os alertas em
si são do Epic de Observabilidade (#26).

## Contexto

O enunciado (p.3) pede observabilidade sem fixar a ferramenta. As Fases 3 e 4
usam a New Relic, e o grupo decidiu reaproveitar a conta (Epic 1, 5.4).

## Decisão

### 1. Instrumentação

- Agente Python `newrelic` 14.x ([ADR-0001](./0001-linguagem-e-stack.md)), que
  instrumenta FastAPI, boto3 e o driver do PostgreSQL sem código de negócio. O
  processo sobe com `newrelic-admin run-program`, e a chave de licença vem de um
  Secret do Kubernetes.
- Aplicações `fiapx-video-api-hml` e `fiapx-video-worker-hml`.
- `nri-bundle` no cluster `fiapx-hml`, para os nós, os pods e o envio dos logs.
  Os nomes próprios separam os dados dos da Fase 4.

### 2. Logs

- JSON no stdout, com `timestamp`, `level`, `message`, `service` e `component`
  e, quando houver, `videoId`, `userId` e `eventType`.
- O `videoId` acompanha todas as linhas de um job nos dois serviços. É assim que
  se segue um vídeo, já que não há trace distribuído pela fila.
- Nunca logar token, segredo, URL pré-assinada nem corpo de e-mail. O `stderr` do
  ffmpeg vai para o log, nunca para o `motivo` do `VideoFalhou`.

### 3. Métricas e alertas mínimos

| Métrica | Fonte | Alerta inicial |
|---|---|---|
| Mensagens nas DLQs | CloudWatch `AWS/SQS` | ≥ 1 por 5 min |
| Idade da mensagem mais antiga na fila de jobs | CloudWatch `AWS/SQS` | > 15 min |
| Profundidade das filas | CloudWatch `AWS/SQS` | — |
| Tempo de processamento (`duracaoMs`) | Métrica customizada no worker | — |
| `VideoFalhou` por `codigo` e exceções | New Relic | > 5 em 10 min |
| Pods do worker disponíveis | `nri-bundle` | 0 por 5 min |
| CPU e espaço do RDS | CloudWatch (alarmes da Fase 4) | Os da Fase 4 |

Os limiares são iniciais; o teste de carga (#33) os valida.

## Pendências (decisão do grupo)

1. **Métricas de fila.** A apresentação (#26) sugere usar só os eventos da
   aplicação, sem integração com a AWS. Recomendada: CloudWatch para as filas e
   as DLQs, que dá a medida exata sem código, com alarme por SNS para o e-mail do grupo.
2. **Nome do campo de log.** Recomendada: `videoId`, igual ao envelope dos eventos.

## Consequências

- Um agente por serviço cobre HTTP, boto3 e banco, e o `videoId` substitui o trace
  distribuído.
- As métricas de fila dependem do CloudWatch, e não só da New Relic.
- Sem a chave de licença o pod sobe, mas não reporta. O `rollout status` não pega
  esse caso: é preciso conferir os dados na New Relic depois do deploy.

## Referências

- [ADR-0003](./0003-mensageria-e-processamento-assincrono.md) e o [catálogo de eventos](../architecture/event-catalog.md)
- [Agente Python da New Relic](https://docs.newrelic.com/docs/apm/agents/python-agent/)
- [Métricas do SQS no CloudWatch](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-available-cloudwatch-metrics.html)
