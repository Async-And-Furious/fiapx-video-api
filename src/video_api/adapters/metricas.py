"""Eventos customizados na New Relic (#28), pelo agente que o ``newrelic-admin`` sobe.

Sem ``NEW_RELIC_LICENSE_KEY`` o agente fica inativo e o registro é descartado por ele.
"""

import logging
from collections.abc import Mapping

import newrelic.agent

logger = logging.getLogger(__name__)


class MetricasNewRelic:
    def upload_solicitado(self, video_id: str) -> None:
        self._registrar("UploadSolicitadoMetric", {"video_id": video_id})

    def upload_confirmado(self, video_id: str) -> None:
        self._registrar("UploadConfirmadoMetric", {"video_id": video_id})

    def status_mudou(self, video_id: str, de: str, para: str) -> None:
        # Fonte do painel "vídeos por status" (#29).
        self._registrar("VideoStatusMudou", {"video_id": video_id, "de": de, "para": para})

    @staticmethod
    def _registrar(tipo: str, atributos: Mapping[str, str]) -> None:
        try:
            # application explícita: o consumidor de resultados roda fora de uma requisição.
            newrelic.agent.record_custom_event(
                tipo, dict(atributos), application=newrelic.agent.application()
            )
        except Exception:
            # Métrica nunca derruba a requisição nem o consumo.
            logger.warning("falha ao registrar evento na New Relic", exc_info=True)
