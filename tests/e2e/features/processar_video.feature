# language: pt
# Fluxos completos contra o HML (#34). Contrato: docs/architecture/processing-flow.md e #15 a #17.
Funcionalidade: Processar um vídeo de ponta a ponta
  Para receber as imagens de um vídeo sem esperar na tela
  Como usuário da FIAP X
  Quero enviar o vídeo, acompanhar o status e baixar o zip com os frames

  Contexto:
    Dado que a API está no ar

  @caminho-feliz
  Cenário: Vídeo válido termina em CONCLUIDO e o zip traz um frame por segundo
    Dado um usuário novo, cadastrado e com login feito
    Quando ele solicita o upload de "video-10s.mp4"
    E envia o arquivo direto ao S3
    E confirma o upload
    Então o vídeo chega ao status "CONCLUIDO"
    E a listagem do usuário mostra o vídeo com o status "CONCLUIDO"
    E o zip baixado abre e tem 10 imagens

  # O e-mail é conferido à mão na caixa de E2E_EMAIL_ERRO: o teste não lê a caixa de entrada.
  @caminho-de-erro
  Cenário: Arquivo inválido com extensão aceita termina em ERRO com uma mensagem
    Dado o usuário que recebe o e-mail de erro, com login feito
    Quando ele solicita o upload de "quebrado.mp4"
    E envia o arquivo direto ao S3
    E confirma o upload
    Então o vídeo chega ao status "ERRO"
    E a listagem do usuário mostra o vídeo com o status "ERRO"
    E o vídeo traz uma mensagem de erro para o usuário
