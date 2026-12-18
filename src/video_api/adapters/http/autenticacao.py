"""Validação do access token do Cognito na própria API.

O API Gateway já valida o JWT, mas o ALB interno é alcançável por qualquer pod da
VPC, então a API confere assinatura, emissor, validade e client de novo.
"""

from collections.abc import AsyncIterator
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from video_api.application.correlacao import correlacao
from video_api.configuracao import ConfiguracaoCognito

_bearer = HTTPBearer(auto_error=False)


class ValidadorDeToken:
    def __init__(self, config: ConfiguracaoCognito, chaves: jwt.PyJWKClient | None = None) -> None:
        self._config = config
        # O PyJWKClient guarda as chaves públicas em cache e só busca de novo quando precisa.
        self._chaves = chaves or jwt.PyJWKClient(f"{config.emissor}/.well-known/jwks.json")

    def sub(self, token: str) -> str:
        """Devolve o ``sub`` de um access token válido; senão levanta ``jwt.PyJWTError``."""
        chave = self._chaves.get_signing_key_from_jwt(token)
        claims: dict[str, Any] = jwt.decode(
            token,
            chave.key,
            algorithms=["RS256"],
            issuer=self._config.emissor,
            options={"require": ["exp", "iss", "sub"]},
        )
        # O access token do Cognito não tem "aud": o client vem em "client_id".
        if claims.get("token_use") != "access" or claims.get("client_id") != self._config.client_id:
            raise jwt.InvalidTokenError("token não é um access token deste client")
        return str(claims["sub"])


def usuario_atual(
    request: Request,
    credenciais: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> str:
    """Dependência das rotas protegidas: o ``sub`` do usuário autenticado, ou 401."""
    validador: ValidadorDeToken = request.app.state.validador
    if credenciais is not None:
        try:
            return validador.sub(credenciais.credentials)
        except jwt.PyJWTError:
            pass
    raise HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "token ausente ou inválido",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def usuario_correlacionado(
    sub: Annotated[str, Depends(usuario_atual)],
) -> AsyncIterator[str]:
    """``usuario_atual`` com o ``user_id`` em todo log do resto da requisição (#27).

    É ``async`` de propósito: uma dependência ``def`` roda numa thread do pool, e o que ela
    muda no contexto não volta para a rota. Esta roda na task da requisição, e a rota, mesmo
    ``def``, recebe uma cópia desse contexto na thread dela.
    """
    with correlacao(user_id=sub):
        yield sub


UsuarioAtual = Annotated[str, Depends(usuario_correlacionado)]
