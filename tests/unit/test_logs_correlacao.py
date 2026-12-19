"""Correlação dos logs por ``video_id``, ``user_id`` e ``event_id`` (#27)."""

import io
import json
import logging
import threading
from collections.abc import Iterator
from typing import Any, override

import pytest
from fastapi.testclient import TestClient

from tests.unit.test_autenticacao import CONFIG, ChavesFalsas, token
from video_api.adapters.http.app import criar_app
from video_api.adapters.http.autenticacao import UsuarioAtual, ValidadorDeToken
from video_api.adapters.logs import configurar_logs
from video_api.application.correlacao import correlacao

log = logging.getLogger("video_api.teste")


class Coletor(logging.Handler):
    def __init__(self, registros: list[logging.LogRecord]) -> None:
        super().__init__()
        self._registros = registros

    @override
    def emit(self, record: logging.LogRecord) -> None:
        self._registros.append(record)


class Saida:
    """Saída JSON de ``configurar_logs`` e os records vistos, com os atributos de cada um."""

    def __init__(self, nivel: str) -> None:
        self.texto = io.StringIO()
        configurar_logs(nivel, self.texto)
        self.registros: list[logging.LogRecord] = []

    def linhas(self) -> list[dict[str, Any]]:
        """Linhas do logger dos testes (o cliente HTTP do teste também loga)."""
        todas = (json.loads(linha) for linha in self.texto.getvalue().splitlines())
        return [linha for linha in todas if linha["logger"] == log.name]


@pytest.fixture
def saida() -> Iterator[Saida]:
    raiz = logging.getLogger()
    handlers, nivel = raiz.handlers[:], raiz.level
    saida = Saida("INFO")
    raiz.addHandler(Coletor(saida.registros))
    try:
        yield saida
    finally:
        raiz.handlers[:] = handlers
        raiz.setLevel(nivel)


def test_campos_do_contexto_vao_para_o_json_e_para_o_record(saida: Saida) -> None:
    with correlacao(video_id="v-1", user_id="u-1", event_id="e-1"):
        log.info("dentro")

    [registro] = saida.registros
    # O agente da New Relic lê os atributos do record, não o JSON.
    assert (vars(registro)["video_id"], vars(registro)["user_id"]) == ("v-1", "u-1")
    [linha] = saida.linhas()
    assert (linha["video_id"], linha["user_id"], linha["event_id"]) == ("v-1", "u-1", "e-1")


def test_contextos_aninhados_somam_os_campos_e_o_extra_vence(saida: Saida) -> None:
    with correlacao(user_id="u-1"), correlacao(video_id="do-contexto"):
        log.info("na rota")
        log.info("com extra", extra={"video_id": "do-extra"})
    log.info("fora")

    rota, extra, fora = saida.linhas()
    assert (rota["user_id"], rota["video_id"]) == ("u-1", "do-contexto")
    assert "event_id" not in rota
    assert extra["video_id"] == "do-extra"
    assert "user_id" not in fora
    assert "video_id" not in fora


def test_threads_diferentes_nao_misturam_os_campos(saida: Saida) -> None:
    barreira = threading.Barrier(2, timeout=5)

    def requisicao(video_id: str) -> None:
        with correlacao(video_id=video_id):
            barreira.wait()
            log.info(video_id)

    threads = [threading.Thread(target=requisicao, args=(v,)) for v in ("v-a", "v-b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert len(saida.registros) == 2
    for registro in saida.registros:
        assert vars(registro)["video_id"] == registro.getMessage()


@pytest.fixture
def cliente() -> TestClient:
    app = criar_app(lambda: True, ValidadorDeToken(CONFIG, ChavesFalsas()))

    # Rota ``def``, como as da API: roda numa thread do pool.
    @app.get("/videos/{video_id}")
    def video(video_id: str, sub: UsuarioAtual) -> dict[str, str]:
        log.info("na rota")
        with correlacao(video_id=video_id):
            log.info("no caso de uso")
        return {"sub": sub}

    return TestClient(app)


def test_rota_autenticada_loga_com_user_id_e_video_id(saida: Saida, cliente: TestClient) -> None:
    resposta = cliente.get("/videos/v-1", headers={"Authorization": f"Bearer {token()}"})
    log.info("depois da requisição")

    assert resposta.status_code == 200
    rota, caso_de_uso, depois = saida.linhas()
    assert rota["user_id"] == "usuario-1"
    assert "video_id" not in rota
    assert (caso_de_uso["user_id"], caso_de_uso["video_id"]) == ("usuario-1", "v-1")
    assert "user_id" not in depois


def test_token_nao_aparece_nos_logs(cliente: TestClient) -> None:
    raiz = logging.getLogger()
    handlers, nivel = raiz.handlers[:], raiz.level
    try:
        # DEBUG: pega também o que FastAPI, Starlette, httpx e PyJWT logam.
        saida = Saida("DEBUG")
        valido, expirado = token(), token(exp=1)
        cliente.get("/videos/v-1", headers={"Authorization": f"Bearer {valido}"})
        cliente.get("/videos/v-1", headers={"Authorization": f"Bearer {expirado}"})
    finally:
        raiz.handlers[:] = handlers
        raiz.setLevel(nivel)

    texto = saida.texto.getvalue()
    assert "na rota" in texto
    for jwt_ in (valido, expirado):
        # A assinatura é a parte que nunca se repete; o cabeçalho JWT é igual em todos.
        assert jwt_.rsplit(".", 1)[1] not in texto
        assert jwt_.split(".")[1] not in texto
