"""Passos dos cenários de ``features/processar_video.feature`` (#34)."""

import io
import os
import uuid
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import boto3
import httpx2
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tests.e2e.ambiente import Ambiente
from tests.e2e.cliente import ClienteDaApi
from tests.e2e.usuarios import UsuariosDeTeste

pytestmark = pytest.mark.e2e
scenarios("features/processar_video.feature")

ARQUIVOS = {
    "video-10s.mp4": (Path(__file__).parents[1] / "fixtures" / "video-10s.mp4").read_bytes(),
    "quebrado.mp4": b"isto nao e um video",
}


@dataclass
class Envio:
    """O que um passo deixa para o seguinte."""

    nome: str = ""
    upload: dict[str, Any] = field(default_factory=dict)
    video: dict[str, Any] = field(default_factory=dict)

    @property
    def video_id(self) -> str:
        return str(self.upload["id"])


@pytest.fixture(scope="session")
def ambiente() -> Ambiente:
    return Ambiente.de_variaveis(os.environ)


@pytest.fixture
def http() -> Iterator[httpx2.Client]:
    with httpx2.Client(timeout=60) as cliente:
        yield cliente


@pytest.fixture
def usuarios(ambiente: Ambiente) -> UsuariosDeTeste:
    cognito = boto3.client("cognito-idp", region_name=ambiente.regiao)
    return UsuariosDeTeste(cognito, ambiente.user_pool_id, ambiente.client_id)


@pytest.fixture
def envio() -> Envio:
    return Envio()


@given("que a API está no ar")
def api_no_ar(http: httpx2.Client, ambiente: Ambiente) -> None:
    ClienteDaApi(http, ambiente.api_url).conferir_no_ar()


@given("um usuário novo, cadastrado e com login feito", target_fixture="api")
def usuario_novo(
    http: httpx2.Client, ambiente: Ambiente, usuarios: UsuariosDeTeste
) -> Iterator[ClienteDaApi]:
    email = f"e2e-{uuid.uuid4()}@example.com"
    usuarios.garantir(email, ambiente.senha)
    try:
        yield ClienteDaApi(http, ambiente.api_url, usuarios.entrar(email, ambiente.senha))
    finally:
        usuarios.apagar(email)


@given("o usuário que recebe o e-mail de erro, com login feito", target_fixture="api")
def usuario_do_email(
    http: httpx2.Client, ambiente: Ambiente, usuarios: UsuariosDeTeste
) -> ClienteDaApi:
    # Fica no Cognito: a API busca o e-mail dele depois que o vídeo vai para ERRO (#19).
    usuarios.garantir(ambiente.email_erro, ambiente.senha)
    token = usuarios.entrar(ambiente.email_erro, ambiente.senha)
    return ClienteDaApi(http, ambiente.api_url, token)


@when(parsers.parse('ele solicita o upload de "{nome}"'))
def solicitar(api: ClienteDaApi, envio: Envio, nome: str) -> None:
    envio.nome = nome
    envio.upload = api.solicitar_upload(nome)


@when("envia o arquivo direto ao S3")
def enviar(api: ClienteDaApi, envio: Envio) -> None:
    api.enviar(envio.upload, envio.nome, ARQUIVOS[envio.nome])


@when("confirma o upload")
def confirmar(api: ClienteDaApi, envio: Envio) -> None:
    api.confirmar_upload(envio.video_id)


@then(parsers.parse('o vídeo chega ao status "{status}"'))
def chega_ao_status(api: ClienteDaApi, envio: Envio, ambiente: Ambiente, status: str) -> None:
    envio.video = api.esperar_status(
        envio.video_id, status, ambiente.espera_maxima_s, ambiente.intervalo_s
    )


@then(parsers.parse('a listagem do usuário mostra o vídeo com o status "{status}"'))
def listagem_mostra(api: ClienteDaApi, envio: Envio, status: str) -> None:
    por_id = {item["id"]: item["status"] for item in api.listar()}
    assert por_id.get(envio.video_id) == status


@then(parsers.parse("o zip baixado abre e tem {quantidade:d} imagens"))
def zip_tem_imagens(api: ClienteDaApi, envio: Envio, quantidade: int) -> None:
    with zipfile.ZipFile(io.BytesIO(api.baixar_zip(envio.video_id))) as arquivo:
        assert arquivo.testzip() is None
        imagens = [nome for nome in arquivo.namelist() if nome.endswith(".png")]
        assert len(imagens) == quantidade
        assert all(arquivo.read(nome).startswith(b"\x89PNG") for nome in imagens)
    assert envio.video["qtd_frames"] == quantidade


@then("o vídeo traz uma mensagem de erro para o usuário")
def traz_mensagem(envio: Envio) -> None:
    mensagem = envio.video["mensagem_erro"]
    assert mensagem
    # Detalhe técnico fica só no log (#19, #24).
    assert "ffmpeg" not in mensagem.lower()
