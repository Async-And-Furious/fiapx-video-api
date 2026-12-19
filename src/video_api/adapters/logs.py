"""Logs estruturados em JSON, uma linha por evento (ADR-0007). Mesmo formato do video-worker."""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any, TextIO, override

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


def configurar_logs(nivel: str = "INFO", saida: TextIO | None = None) -> None:
    handler = logging.StreamHandler(saida or sys.stdout)
    handler.setFormatter(FormatadorJson())
    raiz = logging.getLogger()
    raiz.handlers[:] = [handler]
    raiz.setLevel(nivel)
    for ruidoso in ("botocore", "boto3", "urllib3"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)
