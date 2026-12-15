"""Health checks, composição, consumidor e logs."""

import io
import json
import logging
import threading
from typing import Any

import pytest
from fastapi.testclient import TestClient

from video_api import consumidor, main
from video_api.adapters.http.app import criar_app
from video_api.adapters.http.autenticacao import ValidadorDeToken
from video_api.adapters.logs import configurar_logs
from video_api.configuracao import ConfiguracaoCognito

# Porta 1: nada escuta ali, então a conexão falha na hora.
ENV = {
    "COGNITO_USER_POOL_ID": "us-east-2_teste",
    "COGNITO_CLIENT_ID": "client-1",
    "DATABASE_URL": "postgresql+psycopg://u:s@127.0.0.1:1/x",
}


@pytest.mark.parametrize(("banco", "esperado"), [(True, 200), (False, 503)])
def test_ready_reflete_o_banco_e_live_nao_depende_dele(banco: bool, esperado: int) -> None:
    config = ConfiguracaoCognito("https://emissor.teste", "client-1")
    cliente = TestClient(criar_app(lambda: banco, ValidadorDeToken(config)))

    assert cliente.get("/health/live").status_code == 200
    assert cliente.get("/health/ready").status_code == esperado


def test_app_montado_com_banco_fora_responde_503() -> None:
    cliente = TestClient(main.montar_app(ENV))

    resposta = cliente.get("/health/ready")

    assert resposta.status_code == 503
    assert resposta.headers["X-Content-Type-Options"] == "nosniff"


def test_main_sem_configuracao_sai_com_codigo_2() -> None:
    assert main.main({}) == main.SAIDA_CONFIGURACAO_INVALIDA


def test_main_sobe_o_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    chamadas: list[dict[str, Any]] = []
    monkeypatch.setattr("uvicorn.run", lambda _app, **kw: chamadas.append(kw))

    assert main.main(ENV) == 0
    assert chamadas == [{"host": "0.0.0.0", "port": 8000, "log_config": None}]


def test_consumidor_encerra_quando_pedem(monkeypatch: pytest.MonkeyPatch) -> None:
    tratadores: dict[int, Any] = {}
    monkeypatch.setattr("signal.signal", tratadores.__setitem__)
    parar = threading.Event()
    parar.set()

    assert consumidor.main(parar) == 0
    for tratar in tratadores.values():
        tratar(0, None)


def test_log_sai_em_json_com_os_campos_extras() -> None:
    saida = io.StringIO()
    configurar_logs("INFO", saida)

    try:
        raise RuntimeError("falhou")
    except RuntimeError:
        logging.getLogger("teste").exception("olá", extra={"video_id": "v-1"})

    linha = json.loads(saida.getvalue())
    assert linha["message"] == "olá"
    assert linha["service"] == "video-api"
    assert linha["video_id"] == "v-1"
    assert "RuntimeError" in linha["exception"]
