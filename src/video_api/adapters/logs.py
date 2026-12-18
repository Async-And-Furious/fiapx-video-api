"""Logs estruturados em JSON, uma linha por evento (ADR-0007). Mesmo formato do video-worker."""

import json
import logging
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from functools import wraps
from typing import Any, TextIO, override

from video_api.application.correlacao import campos_de_correlacao

# Atributos padrão do LogRecord; o que não está aqui veio de ``extra=`` e vai para o JSON.
_ATRIBUTOS_PADRAO = frozenset(vars(logging.makeLogRecord({}))) | {
    "message",
    "asctime",
    "color_message",  # duplicata colorida que o uvicorn manda em ``extra``
}


class FormatadorJson(logging.Formatter):
    @override
    def format(self, record: logging.LogRecord) -> str:
        dados: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "service": "video-api",
        }
        for chave, valor in vars(record).items():
            if chave not in _ATRIBUTOS_PADRAO and not chave.startswith("_"):
                dados[chave] = valor
        if record.exc_info:
            dados["exception"] = self.formatException(record.exc_info)
        return json.dumps(dados, ensure_ascii=False, default=str)


def _com_correlacao[**P](
    original: Callable[P, logging.LogRecord],
) -> Callable[P, logging.LogRecord]:
    @wraps(original)
    def criar_registro(*args: P.args, **kwargs: P.kwargs) -> logging.LogRecord:
        registro = original(*args, **kwargs)
        # setdefault: o extra= já aplicado no registro vence o contexto. Os campos entram no
        # __dict__ do record, que é onde o agente da New Relic os lê.
        for chave, valor in campos_de_correlacao().items():
            registro.__dict__.setdefault(chave, valor)
        return registro

    return criar_registro


_correlacao_instalada = False


def _instalar_correlacao() -> None:
    # Não dá para usar setLogRecordFactory: a fábrica roda antes do extra=, e o makeRecord
    # recusa (KeyError) um extra= cujo nome já está no record. Por isso o ponto de injeção é
    # o makeRecord do Logger, que roda depois de aplicar o extra=. Igual ao video-worker.
    global _correlacao_instalada  # noqa: PLW0603 - a instalação é feita uma vez por processo
    if _correlacao_instalada:
        return
    original = logging.Logger.makeRecord
    # Monkeypatch deliberado: o mesmo tipo de wrap que o agente da New Relic faz em callHandlers.
    setattr(logging.Logger, "makeRecord", _com_correlacao(original))  # noqa: B010
    _correlacao_instalada = True


def configurar_logs(nivel: str = "INFO", saida: TextIO | None = None) -> None:
    handler = logging.StreamHandler(saida or sys.stdout)
    handler.setFormatter(FormatadorJson())
    raiz = logging.getLogger()
    raiz.handlers[:] = [handler]
    raiz.setLevel(nivel)
    _instalar_correlacao()
    for ruidoso in ("botocore", "boto3", "urllib3"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)
