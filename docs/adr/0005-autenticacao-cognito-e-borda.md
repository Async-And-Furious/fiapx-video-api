# ADR-0005: Autenticação com Cognito e rotas da borda

## Status

Decisão aprovada pelo grupo em 16/12/2026 para a [issue #5](https://github.com/Async-And-Furious/fiapx-video-api/issues/5).
Veja o [diagrama de sequência](../architecture/edge-topology.md).

## Contexto

A Fase 5 exige autenticação com usuário e senha e restringe o acesso de
cada usuário aos próprios vídeos. O e-mail também é necessário para as
notificações de erro definidas na [ADR-0003](0003-mensageria-e-processamento-assincrono.md).

## Decisão

- **Cadastro e login direto no Cognito (opção A).** O cliente usa a API do
  Cognito User Pool com e-mail e senha obrigatórios, via `SignUp` e
  `InitiateAuth`, sem Hosted UI. A demonstração prevê `scripts/login.sh`
  e o botão Authorize do Swagger. A fachada `/auth/*` (opção B) faria as
  senhas passarem pela aplicação e acrescentaria endpoints para manter.
- **Validação na borda e na API.** O API Gateway HTTP API valida o JWT do
  Cognito em todas as rotas de vídeo. Ele encaminha o token no
  cabeçalho `Authorization` pelo VPC Link ao ALB interno e à `video-api`.
  Como o ALB interno pode receber tráfego da VPC, a API revalida o token
  com as chaves públicas do Cognito (JWKS em cache) antes de usar o
  identificador `sub`. A API só usa a identidade do token validado.
- **Autorização por dono.** A criação associa o vídeo ao `sub`. A listagem
  filtra pelo dono. Detalhe, download e confirmação de upload consultam
  pelo identificador do vídeo e pelo dono. Um vídeo inexistente ou de
  outro usuário devolve `404` para preservar a privacidade. Veja a
  [ADR-0004](0004-persistencia-e-armazenamento.md).

## Rotas

| Método | Rota | Exige JWT | Destino |
|---|---|---|---|
| POST | `/api/v1/videos` | Sim | `video-api` |
| GET | `/api/v1/videos` | Sim | `video-api` |
| GET | `/api/v1/videos/{id}` | Sim | `video-api` |
| GET | `/api/v1/videos/{id}/download` | Sim | `video-api` |
| POST | `/api/v1/videos/{id}/confirmar-upload` | Sim | `video-api` |
| GET | `/health/live` | Não | `video-api` |
| GET | `/health/ready` | Não | `video-api` |
| GET | `/docs` | Não | `video-api` |
| GET | `/openapi.json` | Não | `video-api` |

O provisionamento do Cognito e do API Gateway pertence ao
[épico de Plataforma](https://github.com/Async-And-Furious/fiapx-video-api/issues/7).
