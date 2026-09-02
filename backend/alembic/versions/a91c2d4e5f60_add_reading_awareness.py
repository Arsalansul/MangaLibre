"""add per-title reading language and awareness frontier

Revision ID: a91c2d4e5f60
Revises: e5a728c3b109
"""
from alembic import op
import sqlalchemy as sa

revision = "a91c2d4e5f60"
down_revision = "e5a728c3b109"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_library", sa.Column("reading_language", sa.String(), nullable=False, server_default="ru"))
    op.add_column("user_library", sa.Column("awareness_frontier", sa.String(), nullable=True))
    op.add_column("user_library", sa.Column("awareness_initialized", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("user_library", "awareness_initialized")
    op.drop_column("user_library", "awareness_frontier")
    op.drop_column("user_library", "reading_language")
