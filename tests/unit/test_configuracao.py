import json
from collections.abc import Iterator

import boto3
import pytest
from moto import mock_aws
from sqlalchemy import URL

from video_api.configuracao import ConfiguracaoCognito, ErroDeConfiguracao, url_do_banco


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        yield


def test_cognito_monta_o_emissor_pela_regiao_e_pool() -> None:
    config = ConfiguracaoCognito.do_ambiente(
        {"COGNITO_USER_POOL_ID": "us-east-2_abc", "COGNITO_CLIENT_ID": "c"}
    )

    assert config.emissor == "https://cognito-idp.us-east-2.amazonaws.com/us-east-2_abc"


def test_cognito_lista_todas_as_variaveis_ausentes() -> None:
    with pytest.raises(ErroDeConfiguracao, match=r"COGNITO_USER_POOL_ID.*COGNITO_CLIENT_ID"):
        ConfiguracaoCognito.do_ambiente({})


def test_database_url_tem_prioridade() -> None:
    assert url_do_banco({"DATABASE_URL": "postgresql+psycopg://x/y"}) == "postgresql+psycopg://x/y"


def test_sem_url_nem_segredo_falha() -> None:
    with pytest.raises(ErroDeConfiguracao):
        url_do_banco({})


@pytest.mark.usefixtures("aws")
def test_url_vem_do_secrets_manager_com_tls_conferido() -> None:
    boto3.client("secretsmanager", region_name="us-east-2").create_secret(
        Name="segredo",
        SecretString=json.dumps(
            {"username": "app", "password": "s@nha", "host": "rds", "port": 5432, "dbname": "fiapx"}
        ),
    )

    url = url_do_banco({"DB_SECRET_ID": "segredo"})

    assert isinstance(url, URL)
    assert (url.username, url.password, url.host, url.database) == ("app", "s@nha", "rds", "fiapx")
    assert url.query["sslmode"] == "verify-full"
