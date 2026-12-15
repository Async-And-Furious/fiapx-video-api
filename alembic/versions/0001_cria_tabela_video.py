"""cria a tabela video

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "video",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("nome_original", sa.String(255), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("chave_video", sa.String(1024), nullable=False),
        sa.Column("chave_zip", sa.String(1024)),
        sa.Column("qtd_frames", sa.Integer()),
        sa.Column("mensagem_erro", sa.String(300)),
        sa.Column("notificado_em", sa.DateTime(timezone=True)),
        sa.Column(
            "criado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "atualizado_em",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('AGUARDANDO_UPLOAD', 'NA_FILA', 'PROCESSANDO', 'CONCLUIDO', 'ERRO')",
            name="ck_video_status",
        ),
    )
    op.create_index("ix_video_user_id_criado_em", "video", ["user_id", "criado_em"])


def downgrade() -> None:
    op.drop_table("video")
