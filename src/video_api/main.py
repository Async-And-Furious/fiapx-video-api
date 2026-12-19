"""Ponto de composição da API HTTP: único lugar que cria os adaptadores concretos."""

import logging
import os
import sys
from collections.abc import Mapping
from functools import partial

import uvicorn
from fastapi import FastAPI

from video_api.adapters.db.conexao import banco_acessivel, criar_engine
from video_api.adapters.http.app import criar_app
from video_api.adapters.http.autenticacao import ValidadorDeToken
from video_api.adapters.logs import configurar_logs
from video_api.configuracao import ConfiguracaoCognito, ErroDeConfiguracao, url_do_banco

logger = logging.getLogger("video_api")

SAIDA_CONFIGURACAO_INVALIDA = 2
PORTA = 8000


def montar_app(env: Mapping[str, str]) -> FastAPI:
    validador = ValidadorDeToken(ConfiguracaoCognito.do_ambiente(env))
    engine = criar_engine(url_do_banco(env))
    return criar_app(partial(banco_acessivel, engine), validador)


def main(env: Mapping[str, str] | None = None) -> int:
    ambiente = os.environ if env is None else env
    configurar_logs("INFO")
    try:
        app = montar_app(ambiente)
    except ErroDeConfiguracao as erro:
        logger.critical("configuração inválida", extra={"erro": str(erro)})
        return SAIDA_CONFIGURACAO_INVALIDA
    # log_config=None: o uvicorn usa o nosso formatador JSON e trata o SIGTERM sozinho.
    uvicorn.run(app, host="0.0.0.0", port=PORTA, log_config=None)  # noqa: S104 - dentro do pod
    return 0


if __name__ == "__main__":
    sys.exit(main())
