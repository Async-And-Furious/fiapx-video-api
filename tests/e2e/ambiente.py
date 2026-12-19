"""Configuração do teste ponta a ponta, só por variáveis de ambiente (#34)."""

from collections.abc import Mapping
from dataclasses import dataclass, field

OBRIGATORIAS = (
    "E2E_API_URL",
    "E2E_EMAIL_ERRO",
    "E2E_SENHA",
    "COGNITO_USER_POOL_ID",
    "COGNITO_CLIENT_ID",
)


class ErroAmbienteIncompleto(Exception):
    """Falta variável. O teste falha em vez de pular: ele é o portão do congelamento."""


@dataclass(frozen=True)
class Ambiente:
    api_url: str
    email_erro: str
    senha: str = field(repr=False)
    user_pool_id: str
    client_id: str
    regiao: str
    espera_maxima_s: float
    intervalo_s: float

    @classmethod
    def de_variaveis(cls, env: Mapping[str, str]) -> Ambiente:
        faltando = [nome for nome in OBRIGATORIAS if not env.get(nome)]
        if faltando:
            raise ErroAmbienteIncompleto(f"variáveis ausentes: {', '.join(faltando)}")
        return cls(
            api_url=env["E2E_API_URL"].rstrip("/"),
            email_erro=env["E2E_EMAIL_ERRO"],
            senha=env["E2E_SENHA"],
            user_pool_id=env["COGNITO_USER_POOL_ID"],
            client_id=env["COGNITO_CLIENT_ID"],
            regiao=env.get("AWS_REGION") or "us-east-2",
            espera_maxima_s=float(env.get("E2E_ESPERA_MAXIMA_S") or 600),
            intervalo_s=float(env.get("E2E_INTERVALO_S") or 5),
        )
