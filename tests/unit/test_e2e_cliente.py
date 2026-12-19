"""O e2e só roda contra o HML; aqui ficam as partes dele que dá para conferir no CI (#34)."""

from typing import Any

import boto3
import httpx2
import pytest
from moto import mock_aws

from tests.e2e.ambiente import OBRIGATORIAS, Ambiente, ErroAmbienteIncompleto
from tests.e2e.cliente import ClienteDaApi, ErroNoFluxo
from tests.e2e.usuarios import UsuariosDeTeste


def cliente(*respostas: httpx2.Response) -> tuple[ClienteDaApi, list[httpx2.Request]]:
    fila, pedidos = list(respostas), []

    def responder(pedido: httpx2.Request) -> httpx2.Response:
        pedido.read()
        pedidos.append(pedido)
        return fila.pop(0)

    http = httpx2.Client(transport=httpx2.MockTransport(responder))
    return ClienteDaApi(http, "https://api.teste", "token-1"), pedidos


def video(status: str, **extras: Any) -> httpx2.Response:
    return httpx2.Response(200, json={"id": "v-1", "status": status, **extras})


def test_espera_passar_pelos_status_intermediarios() -> None:
    api, pedidos = cliente(video("NA_FILA"), video("PROCESSANDO"), video("CONCLUIDO"))

    assert api.esperar_status("v-1", "CONCLUIDO", 5, 0)["status"] == "CONCLUIDO"
    assert len(pedidos) == 3


def test_status_final_diferente_falha_na_hora_com_a_mensagem() -> None:
    api, _ = cliente(video("ERRO", mensagem_erro="vídeo inválido"))

    with pytest.raises(ErroNoFluxo, match=r"terminou em ERRO.*vídeo inválido"):
        api.esperar_status("v-1", "CONCLUIDO", 5, 0)


def test_video_parado_falha_no_fim_do_prazo() -> None:
    api, _ = cliente(video("NA_FILA"))

    with pytest.raises(ErroNoFluxo, match="parado em NA_FILA"):
        api.esperar_status("v-1", "CONCLUIDO", 0, 0)


def test_upload_manda_os_fields_antes_do_arquivo_e_sem_o_token() -> None:
    api, pedidos = cliente(httpx2.Response(204))

    api.enviar({"url": "https://s3.teste", "fields": {"key": "k", "policy": "p"}}, "a.mp4", b"xyz")

    [pedido] = pedidos
    corpo = pedido.content
    # O S3 ignora qualquer campo que venha depois do arquivo.
    assert corpo.index(b'name="key"') < corpo.index(b'name="policy"') < corpo.index(b'name="file"')
    assert "authorization" not in pedido.headers


def test_erro_do_s3_nao_mostra_a_assinatura_da_url() -> None:
    link = httpx2.Response(200, json={"url": "https://s3.teste/z.zip?X-Amz-Signature=segredo"})
    api, _ = cliente(link, httpx2.Response(403, text="AccessDenied"))

    with pytest.raises(ErroNoFluxo, match="403") as erro:
        api.baixar_zip("v-1")
    assert "segredo" not in str(erro.value)


def test_ambiente_incompleto_falha_dizendo_o_que_falta() -> None:
    env = dict.fromkeys(OBRIGATORIAS, "x") | {"E2E_SENHA": ""}

    with pytest.raises(ErroAmbienteIncompleto, match=r"ausentes: E2E_SENHA$"):
        Ambiente.de_variaveis(env)


def test_ambiente_usa_os_padroes() -> None:
    env = dict.fromkeys(OBRIGATORIAS, "x") | {"E2E_API_URL": "https://api.teste/"}

    ambiente = Ambiente.de_variaveis(env)

    assert (ambiente.api_url, ambiente.regiao) == ("https://api.teste", "us-east-2")
    assert (ambiente.espera_maxima_s, ambiente.intervalo_s) == (600, 5)


def test_listagem_e_confirmacao_usam_o_token() -> None:
    lista = httpx2.Response(200, json={"itens": [{"id": "v-1", "status": "NA_FILA"}]})
    api, pedidos = cliente(httpx2.Response(202, json={}), lista)

    api.confirmar_upload("v-1")

    assert api.listar() == [{"id": "v-1", "status": "NA_FILA"}]
    assert pedidos[0].url.path == "/api/v1/videos/v-1/confirmar-upload"
    assert {p.headers["authorization"] for p in pedidos} == {"Bearer token-1"}


@mock_aws
def test_usuario_de_teste_entra_sem_confirmar_codigo_e_pode_ser_apagado() -> None:
    cognito = boto3.client("cognito-idp", region_name="us-east-2")
    pool = cognito.create_user_pool(PoolName="e2e", UsernameAttributes=["email"])["UserPool"]["Id"]
    app = cognito.create_user_pool_client(
        UserPoolId=pool, ClientName="e2e", ExplicitAuthFlows=["ALLOW_USER_PASSWORD_AUTH"]
    )["UserPoolClient"]["ClientId"]
    usuarios = UsuariosDeTeste(cognito, pool, app)

    usuarios.garantir("a@teste.com", "Senha-Forte-1")
    usuarios.garantir("a@teste.com", "Outra-Senha-2")  # já existe: a senha continua a primeira

    assert usuarios.entrar("a@teste.com", "Senha-Forte-1")
    usuarios.apagar("a@teste.com")
    assert cognito.list_users(UserPoolId=pool)["Users"] == []
