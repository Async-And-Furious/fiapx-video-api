import time
from typing import Annotated, Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends
from fastapi.testclient import TestClient

from video_api.adapters.http.app import criar_app
from video_api.adapters.http.autenticacao import ValidadorDeToken, usuario_atual
from video_api.configuracao import ConfiguracaoCognito

CONFIG = ConfiguracaoCognito(emissor="https://emissor.teste", client_id="client-1")
CHAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OUTRA_CHAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class ChavesFalsas(jwt.PyJWKClient):
    """Entrega a chave pública do teste, sem buscar o JWKS na rede."""

    def __init__(self) -> None:
        pass

    def get_signing_key_from_jwt(self, token: str | bytes) -> Any:
        return type("Chave", (), {"key": CHAVE.public_key()})()


def token(chave: rsa.RSAPrivateKey = CHAVE, **mudancas: Any) -> str:
    claims = {
        "sub": "usuario-1",
        "iss": CONFIG.emissor,
        "client_id": CONFIG.client_id,
        "token_use": "access",
        "exp": int(time.time()) + 60,
    } | mudancas
    return jwt.encode(claims, chave, algorithm="RS256")


@pytest.fixture
def cliente() -> TestClient:
    app = criar_app(lambda: True, ValidadorDeToken(CONFIG, ChavesFalsas()))

    @app.get("/eu")
    def eu(sub: Annotated[str, Depends(usuario_atual)]) -> dict[str, str]:
        return {"sub": sub}

    return TestClient(app)


def test_token_valido_devolve_o_sub(cliente: TestClient) -> None:
    resposta = cliente.get("/eu", headers={"Authorization": f"Bearer {token()}"})

    assert resposta.status_code == 200
    assert resposta.json() == {"sub": "usuario-1"}


@pytest.mark.parametrize(
    "invalido",
    [
        token(exp=int(time.time()) - 10),
        token(iss="https://outro.emissor"),
        token(client_id="outro-client"),
        token(token_use="id"),
        token(chave=OUTRA_CHAVE),
        "nao-e-um-jwt",
    ],
    ids=["expirado", "emissor", "client", "id-token", "assinatura", "lixo"],
)
def test_token_invalido_devolve_401(cliente: TestClient, invalido: str) -> None:
    resposta = cliente.get("/eu", headers={"Authorization": f"Bearer {invalido}"})

    assert resposta.status_code == 401
    assert resposta.headers["WWW-Authenticate"] == "Bearer"


def test_sem_token_devolve_401(cliente: TestClient) -> None:
    assert cliente.get("/eu").status_code == 401
