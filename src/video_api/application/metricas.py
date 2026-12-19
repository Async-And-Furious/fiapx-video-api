"""Porta dos eventos de negócio para o dashboard (#28). Só ids e status: sem dado pessoal.

Quem chama: a solicitação de upload (#15), a confirmação (#16) e o consumidor de
resultados (#18), em cada mudança de status do vídeo.
"""

from typing import Protocol


class MetricasDeNegocio(Protocol):
    def upload_solicitado(self, video_id: str) -> None: ...

    def upload_confirmado(self, video_id: str) -> None: ...

    def status_mudou(self, video_id: str, de: str, para: str) -> None: ...


class SemMetricas:
    """Não registra nada: testes e execução sem New Relic."""

    def upload_solicitado(self, video_id: str) -> None:
        pass

    def upload_confirmado(self, video_id: str) -> None:
        pass

    def status_mudou(self, video_id: str, de: str, para: str) -> None:
        pass
