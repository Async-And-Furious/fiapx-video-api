# Cadastro, login e chamada autenticada

A [ADR-0005](../adr/0005-autenticacao-cognito-e-borda.md) define a validação
do token, as rotas da borda e a autorização por dono.

```mermaid
sequenceDiagram
    participant C as Cliente
    participant I as Cognito
    participant G as API Gateway
    participant L as ALB interno
    participant A as video-api

    C->>I: Cadastro com e-mail e senha
    I-->>C: Retorna o resultado do cadastro
    C->>I: Login com e-mail e senha
    I-->>C: Retorna o token
    C->>G: GET /api/v1/videos/{id} com o token
    G->>G: Valida o token
    G->>L: Encaminha a chamada e o token pelo VPC Link
    L->>A: Encaminha a chamada e o token
    A->>A: Revalida o token e consulta por id e sub
    alt Vídeo pertence ao usuário
        A-->>L: 200 com o detalhe do vídeo
    else Vídeo ausente ou de outro usuário
        A-->>L: 404
    end
    L-->>G: Resultado
    G-->>C: Resultado
```
