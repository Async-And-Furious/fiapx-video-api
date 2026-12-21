# Teste de pico em simulador local (#33)

O cenário usa [Locust como biblioteca](https://docs.locust.io/en/2.43.1/use-as-lib.html)
em um único processo. Cada usuário entra uma vez e envia sua quantidade
configurada de vídeos. Depois da janela de envios, o cenário consulta os
IDs conhecidos até ficarem terminais ou até o prazo de drenagem.

## Executar em loopback

Após instalar `tests/load/requirements.txt` em um ambiente Python isolado,
rode `python -m tests.load.verificar -v`. O comando sobe um servidor em
`127.0.0.1` com porta livre e verifica o fluxo e o executável do Locust.
O arquivo usado pelo simulador contém bytes sintéticos para verificar o
multipart.

Para usar outro simulador local, instale `tests/load/requirements.txt` em um
ambiente Python isolado. Forneça um arquivo JSON fora do repositório com uma
lista de objetos `{"usuario": "...", "senha": "..."}`. Use contas distintas,
senhas, tokens, URLs e mídia sintéticos e descartáveis, gerados para o
simulador. O executável aceita os arquivos informados pelo operador, e o
relatório inclui o hash da mídia. Use o simulador embutido para gerar dados
de teste sem preparar arquivos manualmente.

```bash
python -m tests.load.executar \
  --api http://127.0.0.1:8000 --cognito http://127.0.0.1:8001 \
  --armazenamento http://127.0.0.1:8002 --client-id simulado \
  --contas /tmp/contas-sinteticas.json --video /tmp/video-sintetico.mp4 \
  --usuarios 2 --taxa-usuarios 2 --videos-por-usuario 1 \
  --prazo-envios 10 --prazo-drenagem 5 --intervalo 0.2 --timeout-http 2 \
  --saida /tmp/evidencia-carga-local.json
```

Os números do exemplo são apenas de simulação. A taxa indica quantos usuários
virtuais iniciar por segundo. Com cada usuário enviando sua cota, a taxa de
uploads depende da latência das etapas. Os prazos e intervalos são em segundos.
O prazo global de drenagem limita também as consultas em curso. O cenário
consulta até quatro IDs ao mesmo tempo e usa cada vaga liberada para
continuar a fila. A saída exige um arquivo inédito. O primeiro Ctrl+C para os
envios, encerra a rodada com os IDs conhecidos e grava a evidência parcial
com o motivo `SIGINT`. O código de saída é `1`.
O cenário aceita somente origens HTTP em `127.0.0.1` com porta explícita,
confere a origem da URL de upload, desabilita proxies do ambiente e recusa
redirecionamentos. O JWT vai apenas para a API. As métricas usam nomes fixos
de etapa. Senhas, tokens, URLs assinadas e corpos de resposta ficam fora do
JSON, da saída padrão e dos logs, inclusive em DEBUG. O multipart é montado
em memória. Meça o consumo do gerador
antes de aumentar o tamanho do arquivo ou a concorrência.

## Contrato simulado e evidência

- Confere `GET /health/ready` e simula `InitiateAuth` com
  `USER_PASSWORD_AUTH`, usando `AuthenticationResult.AccessToken`. A referência
  da [#34 fica na PR #48](https://github.com/Async-And-Furious/fiapx-video-api/pull/48),
  que ainda é rascunho.
- Solicita com `POST /api/v1/videos` e `nome_arquivo`, espera `201` e usa o
  `id` UUID, `url` e `fields` do POST multipart previsto na
  [#15](https://github.com/Async-And-Furious/fiapx-video-api/issues/15).
  O arquivo é o último campo. Na confirmação, aceita `200` e `202` como a PR #48.
  A [#16](https://github.com/Async-And-Furious/fiapx-video-api/issues/16) cita
  `200`, e o [diagrama](../../docs/architecture/processing-flow.md) cita `202`.
  Confirme o código no OpenAPI implantado antes de promover o cenário.
- Assume que o detalhe da [#17](https://github.com/Async-And-Furious/fiapx-video-api/issues/17)
  devolve `id` e `status` no objeto de raiz. Compara os IDs confirmados,
  observados pela API e terminais. Exige os três conjuntos iguais e
  um ID distinto por tentativa planejada. `ids_pendentes` lista os estados
  não terminais observados, e `ids_sem_observacao` lista os IDs conhecidos
  para os quais a API ainda não devolveu um status válido. O relatório
  preserva a etapa que falhou e o último status por ID. `CONCLUIDO` e
  `ERRO` contam como terminais para reconciliação. As métricas incluem
  chamadas iniciadas e interrompidas por prazo ou Ctrl+C. Uma confirmação
  só conta após resposta HTTP aceita. Código de saída `1` indica divergência
  ou interrupção.

## O que falta para o aceite em HML

A [main atual](../../docs/openapi.json) só publica as rotas de saúde.
Confirme o contrato implantado das #15–#18, o login e a borda da #12 e a
capacidade/escala da #25 antes de habilitar um destino autorizado. Calibre
o maior vídeo aceito e o perfil de pico. Confronte os IDs com a listagem
paginada completa das contas do ensaio ou com leitura autorizada do banco,
pois o cenário local só consulta IDs conhecidos. Ainda é preciso provar
fila acima de zero no pico e vazia no fim, dois pods processando em paralelo,
ações do HPA e pelo menos um ZIP válido. Preparo e limpeza de contas e
objetos ficam para o ensaio autorizado. [Critérios da #33](https://github.com/Async-And-Furious/fiapx-video-api/issues/33)
