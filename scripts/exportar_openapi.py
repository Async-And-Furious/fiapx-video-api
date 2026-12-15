"""Gera ``docs/openapi.json`` a partir do código. O CI roda e confere com ``git diff``."""

import json
from pathlib import Path

from video_api.adapters.http.app import criar_app
from video_api.adapters.http.autenticacao import ValidadorDeToken
from video_api.configuracao import ConfiguracaoCognito

DESTINO = Path(__file__).parent.parent / "docs" / "openapi.json"

app = criar_app(lambda: True, ValidadorDeToken(ConfiguracaoCognito("https://exemplo", "exemplo")))
DESTINO.write_text(
    json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
)
