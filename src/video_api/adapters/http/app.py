"""Aplicação FastAPI. Recebe as dependências prontas; quem monta é o ``main.py``."""

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, HTTPException, Request, Response, status

from video_api.adapters.http.autenticacao import ValidadorDeToken


def criar_app(banco_ok: Callable[[], bool], validador: ValidadorDeToken) -> FastAPI:
    app = FastAPI(title="FIAP X - video-api", version="0.1.0")
    app.state.validador = validador

    @app.middleware("http")
    async def cabecalhos_de_seguranca(
        request: Request, proximo: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        resposta = await proximo(request)
        resposta.headers["X-Content-Type-Options"] = "nosniff"
        resposta.headers["Cache-Control"] = "no-store"
        resposta.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        return resposta

    # Rotas ``def`` (ADR-0001): o FastAPI as roda em threads, sem travar o event loop.
    @app.get("/health/live", tags=["health"])
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(
        "/health/ready",
        tags=["health"],
        responses={503: {"description": "Banco inacessível"}},
    )
    def ready() -> dict[str, str]:
        if not banco_ok():
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "banco inacessível")
        return {"status": "ok"}

    return app
