"""Mapeamento SQLAlchemy da tabela ``video`` (docs/architecture/data-model.md, #4)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Index, String, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

STATUS_DO_VIDEO = ("AGUARDANDO_UPLOAD", "NA_FILA", "PROCESSANDO", "CONCLUIDO", "ERRO")


class Base(DeclarativeBase):
    pass


class VideoModelo(Base):
    __tablename__ = "video"
    __table_args__ = (
        CheckConstraint(
            "status IN ({})".format(", ".join(f"'{s}'" for s in STATUS_DO_VIDEO)),
            name="ck_video_status",
        ),
        Index("ix_video_user_id_criado_em", "user_id", "criado_em"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    nome_original: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20))
    chave_video: Mapped[str] = mapped_column(String(1024))
    chave_zip: Mapped[str | None] = mapped_column(String(1024))
    qtd_frames: Mapped[int | None]
    mensagem_erro: Mapped[str | None] = mapped_column(String(300))
    notificado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
