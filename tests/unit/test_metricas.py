"""Eventos de negócio para a New Relic (#28)."""

from typing import Any

import newrelic.agent
import pytest

from video_api.adapters.metricas import MetricasNewRelic
from video_api.application.metricas import MetricasDeNegocio, SemMetricas


class AgenteFalso:
    def __init__(self) -> None:
        self.eventos: list[tuple[str, dict[str, Any], Any]] = []

    def application(self) -> str:
        return "app"

    def record_custom_event(self, tipo: str, atributos: dict[str, Any], application: Any) -> None:
        if atributos["video_id"] == "explode":
            raise RuntimeError("agente fora")
        self.eventos.append((tipo, atributos, application))


@pytest.fixture
def agente(monkeypatch: pytest.MonkeyPatch) -> AgenteFalso:
    falso = AgenteFalso()
    monkeypatch.setattr(newrelic.agent, "application", falso.application)
    monkeypatch.setattr(newrelic.agent, "record_custom_event", falso.record_custom_event)
    return falso


def test_eventos_de_upload_e_de_status_sem_dado_pessoal(agente: AgenteFalso) -> None:
    metricas: MetricasDeNegocio = MetricasNewRelic()

    metricas.upload_solicitado("v-1")
    metricas.upload_confirmado("v-1")
    metricas.status_mudou("v-1", de="AGUARDANDO_UPLOAD", para="NA_FILA")

    assert agente.eventos == [
        ("UploadSolicitadoMetric", {"video_id": "v-1"}, "app"),
        ("UploadConfirmadoMetric", {"video_id": "v-1"}, "app"),
        (
            "VideoStatusMudou",
            {"video_id": "v-1", "de": "AGUARDANDO_UPLOAD", "para": "NA_FILA"},
            "app",
        ),
    ]


def test_falha_do_agente_vira_aviso_e_nao_propaga(
    agente: AgenteFalso, caplog: pytest.LogCaptureFixture
) -> None:
    MetricasNewRelic().status_mudou("explode", de="NA_FILA", para="ERRO")

    assert agente.eventos == []
    assert "falha ao registrar evento na New Relic" in caplog.text


def test_sem_metricas_nao_faz_nada() -> None:
    metricas: MetricasDeNegocio = SemMetricas()

    metricas.upload_solicitado("v-1")
    metricas.upload_confirmado("v-1")
    metricas.status_mudou("v-1", de="NA_FILA", para="CONCLUIDO")


def test_agente_real_sem_license_key_descarta_o_evento() -> None:
    # Sem monkeypatch: o agente instalado não foi inicializado, e o registro é ignorado.
    MetricasNewRelic().upload_solicitado("v-1")
