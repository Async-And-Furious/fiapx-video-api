"""Migração contra um PostgreSQL de verdade. Roda quando ``DATABASE_URL`` está definida (CI)."""

import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from video_api.adapters.db.conexao import banco_acessivel, criar_engine
from video_api.adapters.db.modelos import VideoModelo

pytestmark = pytest.mark.skipif(
    not os.environ.get("DATABASE_URL"), reason="sem PostgreSQL (DATABASE_URL)"
)


def video(status: str) -> VideoModelo:
    return VideoModelo(
        id=uuid4(),
        user_id="u",
        nome_original="a.mp4",
        status=status,
        chave_video="videos/u/x/a.mp4",
    )


def test_migracao_cria_a_tabela_igual_ao_modelo() -> None:
    config = Config("alembic.ini")
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    command.check(config)  # falha se o modelo SQLAlchemy divergir das migrações

    engine = criar_engine(os.environ["DATABASE_URL"])
    assert banco_acessivel(engine)
    with Session(engine) as sessao:
        sessao.add(video("AGUARDANDO_UPLOAD"))
        sessao.commit()
    with Session(engine) as sessao:
        sessao.add(video("INVENTADO"))
        with pytest.raises(IntegrityError, match="ck_video_status"):
            sessao.commit()
