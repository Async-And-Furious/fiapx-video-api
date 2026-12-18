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
- `nri-bundle` no cluster `fiapx-hml`, para os nós e os pods, com
  `newrelic-logging` desligado: os logs das aplicações vão pelo agente (logs in
  context), e o fluent-bit os duplicaria (#9, #27).
  Os nomes próprios separam os dados dos da Fase 4.

### 2. Logs

- JSON no stdout, com `timestamp`, `level`, `logger`, `message` e `service`
  e, quando houver, `video_id`, `user_id` e `event_id`, em snake_case, como os
  atributos de log do Python (#27).
- O `video_id` acompanha todas as linhas de um job nos dois serviços. É assim que
  se segue um vídeo, já que não há trace distribuído pela fila.
- Nunca logar token, segredo, URL pré-assinada nem corpo de e-mail. O `stderr` do
  ffmpeg vai para o log, nunca para o `motivo` do `VideoFalhou`.

### 3. Métricas e alertas mínimos

| Métrica | Fonte | Alerta inicial |
|---|---|---|
| Mensagens nas DLQs | CloudWatch `AWS/SQS`, lido pela integração AWS da New Relic (`QueueSample`) | ≥ 1 por 5 min |
| Idade da mensagem mais antiga na fila de jobs | Idem | > 15 min |
| Profundidade das filas | Idem | — |
| Tempo de processamento (`duracao_ms`) | Evento `VideoProcessadoMetric` do worker | — |
| Vídeos por status | Evento `VideoStatusMudou` da API | — |
| `VideoFalhou` por `codigo` e exceções | New Relic | > 5 em 10 min |
| Pods do worker disponíveis | `nri-bundle` | 0 por 5 min |
| CPU e espaço do RDS | CloudWatch (alarmes da Fase 4) | Os da Fase 4 |

Os limiares são iniciais; o teste de carga (#33) os valida. Os alertas ficam todos
na New Relic (#29).

A integração AWS usa API polling (a cada 5 min), com uma role do `fiapx-infra/base`
que a New Relic assume (External ID = id da conta New Relic). O vínculo da conta é
feito uma vez, à mão, na New Relic.

## Pendências (decisão do grupo)

1. ~~**Métricas de fila.**~~ Decidido em 18/12/2026: integração AWS da New Relic
   (#28). Ela dá a medida exata das filas e DLQs sem código, e os alertas ficam num
   lugar só. Ficaram de fora: só os eventos da aplicação (sem a profundidade da DLQ),
   e o alarme por SNS no CloudWatch (um segundo lugar de alertas).
2. ~~**Nome do campo de log.**~~ Decidido em 11/12/2026: snake_case (`video_id`),
   como na #27 e no `video-worker`. O envelope dos eventos continua em camelCase.

## Consequências

- Um agente por serviço cobre HTTP, boto3 e banco, e o `video_id` substitui o trace
  distribuído.
- As métricas de fila chegam com até ~10 min de atraso (polling de 5 min sobre o
  CloudWatch), o que basta para os alertas de DLQ e de fila parada.
- Sem a chave de licença o pod sobe, mas não reporta. O `rollout status` não pega
  esse caso: é preciso conferir os dados na New Relic depois do deploy.

## Referências

- [ADR-0003](./0003-mensageria-e-processamento-assincrono.md) e o [catálogo de eventos](../architecture/event-catalog.md)
- [Agente Python da New Relic](https://docs.newrelic.com/docs/apm/agents/python-agent/)
- [Métricas do SQS no CloudWatch](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-available-cloudwatch-metrics.html)
