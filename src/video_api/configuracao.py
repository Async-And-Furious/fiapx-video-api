"""Configuração lida de variáveis de ambiente (ConfigMap no Kubernetes).

A conexão com o banco vem de ``DATABASE_URL`` (local e CI) ou do segredo do RDS no
Secrets Manager, indicado por ``DB_SECRET_ID`` (HML).
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass

import boto3
from sqlalchemy import URL

REGIAO_PADRAO = "us-east-2"


class ErroDeConfiguracao(ValueError):
    """Configuração ausente ou inválida. O processo não sobe."""


@dataclass(frozen=True, slots=True)
class ConfiguracaoCognito:
    emissor: str
    client_id: str

    @classmethod
    def do_ambiente(cls, env: Mapping[str, str]) -> ConfiguracaoCognito:
        regiao = env.get("AWS_REGION", "").strip() or REGIAO_PADRAO
        pool = env.get("COGNITO_USER_POOL_ID", "").strip()
        client_id = env.get("COGNITO_CLIENT_ID", "").strip()
        faltando = [
            nome
            for nome, valor in (("COGNITO_USER_POOL_ID", pool), ("COGNITO_CLIENT_ID", client_id))
            if not valor
        ]
        if faltando:
            raise ErroDeConfiguracao(f"variáveis obrigatórias ausentes: {', '.join(faltando)}")
        return cls(f"https://cognito-idp.{regiao}.amazonaws.com/{pool}", client_id)


def url_do_banco(env: Mapping[str, str]) -> str | URL:
    """URL do SQLAlchemy. No RDS a conexão exige TLS com o certificado conferido."""
    if url := env.get("DATABASE_URL", "").strip():
        return url
    segredo_id = env.get("DB_SECRET_ID", "").strip()
    if not segredo_id:
        raise ErroDeConfiguracao("defina DATABASE_URL ou DB_SECRET_ID")
    cliente = boto3.client(
        "secretsmanager", region_name=env.get("AWS_REGION", "").strip() or REGIAO_PADRAO
    )
    segredo = json.loads(cliente.get_secret_value(SecretId=segredo_id)["SecretString"])
    # Formato do módulo service-secrets: {username, password, host, port, dbname}.
    return URL.create(
        "postgresql+psycopg",
        username=segredo["username"],
        password=segredo["password"],
        host=segredo["host"],
        port=int(segredo["port"]),
        database=segredo["dbname"],
        query={
            "sslmode": "verify-full",
            "sslrootcert": env.get("DB_CA_BUNDLE", "/app/certs/global-bundle.pem"),
        },
    )
