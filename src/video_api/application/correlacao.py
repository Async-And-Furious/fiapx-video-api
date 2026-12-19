"""Campos de correlação da requisição ou mensagem atual (``video_id``, ``user_id``, ``event_id``).

Só biblioteca padrão (ADR-0002): quem conhece os ids abre o contexto, e o adapter de logs
(``adapters/logs.py``) põe os campos em todo log emitido dentro dele. Mesmo mecanismo do
``video-worker``.
"""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from types import MappingProxyType

# Por requisição: cada uma roda no seu contexto (task do event loop e cópia na thread da rota).
_SEM_CAMPOS: Mapping[str, str] = MappingProxyType({})
_CONTEXTO: ContextVar[Mapping[str, str]] = ContextVar("correlacao", default=_SEM_CAMPOS)


@contextmanager
def correlacao(
    *, video_id: str | None = None, user_id: str | None = None, event_id: str | None = None
) -> Iterator[None]:
    """Põe os ids informados em todo log emitido dentro do bloco, somados aos que já estavam.

    Na API os ids chegam em momentos diferentes (o ``user_id`` na autenticação, o ``video_id``
    na rota), então todos são opcionais. Um ``extra=`` explícito vence o contexto.
    """
    novos = {
        chave: valor
        for chave, valor in (("video_id", video_id), ("user_id", user_id), ("event_id", event_id))
        if valor is not None
    }
    token = _CONTEXTO.set({**_CONTEXTO.get(), **novos})
    try:
        yield
    finally:
        _CONTEXTO.reset(token)


def campos_de_correlacao() -> Mapping[str, str]:
    return _CONTEXTO.get()
