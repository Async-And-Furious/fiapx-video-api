"""Ambiente do Alembic: a URL vem da mesma configuração da aplicação."""

import os

from alembic import context

from video_api.adapters.db.conexao import criar_engine
from video_api.adapters.db.modelos import Base
from video_api.configuracao import url_do_banco


def rodar() -> None:
    if context.is_offline_mode():
        # ``--sql`` só gera o script: não conecta nem lê segredo.
        context.configure(dialect_name="postgresql", literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
        return

    with criar_engine(url_do_banco(os.environ)).connect() as conexao:
        context.configure(connection=conexao, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


rodar()
