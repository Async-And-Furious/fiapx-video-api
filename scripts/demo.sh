#!/usr/bin/env bash
# Demonstração do fluxo completo: login, upload, status e download do zip (#34).
# Uso: scripts/demo.sh <video> [zip de saída]
# Variáveis: API_URL, COGNITO_CLIENT_ID, DEMO_EMAIL, DEMO_SENHA; opcionais: AWS_REGION,
# COGNITO_USER_POOL_ID (com ela, cria o usuário se ele não existir) e ESPERA_MAXIMA_S.
set -euo pipefail

erro() { echo "erro: $*" >&2; exit 1; }
passo() { printf '\n==> %s\n' "$*"; }

[[ $# -ge 1 && $# -le 2 ]] || erro "uso: scripts/demo.sh <video> [zip de saída]"
video=$1
saida=${2:-frames.zip}
[[ -f "$video" ]] || erro "arquivo não encontrado: $video"
for nome in API_URL COGNITO_CLIENT_ID DEMO_EMAIL DEMO_SENHA; do
  [[ -n "${!nome:-}" ]] || erro "variável ausente: $nome"
done
for comando in aws curl jq; do
  command -v "$comando" >/dev/null || erro "comando não encontrado: $comando"
done
export AWS_REGION=${AWS_REGION:-us-east-2}
API_URL=${API_URL%/}

# Token e URLs assinadas nunca são impressos: esta saída aparece no vídeo.
api() { # método, rota, argumentos extras do curl
  local metodo=$1 rota=$2
  shift 2
  curl --silent --show-error --fail-with-body --request "$metodo" \
    --header "Authorization: Bearer $token" "$@" "$API_URL$rota"
}

if [[ -n "${COGNITO_USER_POOL_ID:-}" ]]; then
  if ! aws cognito-idp admin-get-user --user-pool-id "$COGNITO_USER_POOL_ID" \
    --username "$DEMO_EMAIL" >/dev/null 2>&1; then
    passo "Cadastro de $DEMO_EMAIL"
    aws cognito-idp admin-create-user --user-pool-id "$COGNITO_USER_POOL_ID" \
      --username "$DEMO_EMAIL" --message-action SUPPRESS \
      --user-attributes Name=email,Value="$DEMO_EMAIL" Name=email_verified,Value=true >/dev/null
    aws cognito-idp admin-set-user-password --user-pool-id "$COGNITO_USER_POOL_ID" \
      --username "$DEMO_EMAIL" --password "$DEMO_SENHA" --permanent
  fi
fi

passo "Login"
credenciais=$(jq -n --arg email "$DEMO_EMAIL" --arg senha "$DEMO_SENHA" \
  '{USERNAME: $email, PASSWORD: $senha}')
token=$(aws cognito-idp initiate-auth --client-id "$COGNITO_CLIENT_ID" \
  --auth-flow USER_PASSWORD_AUTH --auth-parameters "$credenciais" \
  --query AuthenticationResult.AccessToken --output text)
echo "ok"

passo "Solicita o upload de $(basename "$video")"
corpo=$(jq -n --arg nome "$(basename "$video")" '{nome_arquivo: $nome}')
upload=$(api POST /api/v1/videos --header 'Content-Type: application/json' --data "$corpo")
id=$(jq -er .id <<<"$upload")
echo "id: $id"

passo "Envia o arquivo direto ao S3"
campos=()
while IFS= read -r campo; do
  campos+=(--form-string "${campo%$'\r'}")
done < <(jq -r '.fields | to_entries[] | "\(.key)=\(.value)"' <<<"$upload")
# O arquivo vai por último: o S3 ignora os campos que vierem depois dele.
curl --silent --show-error --fail-with-body --output /dev/null \
  "${campos[@]}" --form "file=@\"$video\"" "$(jq -er .url <<<"$upload")"
echo "ok"

passo "Confirma o upload"
api POST "/api/v1/videos/$id/confirmar-upload" --output /dev/null
echo "ok"

passo "Acompanha o status"
anterior=''
limite=$((SECONDS + ${ESPERA_MAXIMA_S:-600}))
while true; do
  detalhe=$(api GET "/api/v1/videos/$id")
  status=$(jq -er .status <<<"$detalhe")
  [[ "$status" == "$anterior" ]] || echo "$(date +%T) $status"
  anterior=$status
  case "$status" in
    CONCLUIDO) break ;;
    ERRO)
      jq -r '"mensagem: \(.mensagem_erro)"' <<<"$detalhe"
      echo "O aviso também vai por e-mail para $DEMO_EMAIL."
      exit 1
      ;;
  esac
  ((SECONDS < limite)) || erro "o vídeo não terminou no prazo; último status: $status"
  sleep "${INTERVALO_S:-3}"
done

passo "Lista os vídeos do usuário"
api GET /api/v1/videos | jq -r '.itens[] | "\(.id)  \(.status)  \(.nome_original)"'

passo "Baixa o zip"
link=$(api GET "/api/v1/videos/$id/download" | jq -er .url)
curl --silent --show-error --fail --output "$saida" "$link"
echo "$saida: $(jq -r .qtd_frames <<<"$detalhe") imagens"
