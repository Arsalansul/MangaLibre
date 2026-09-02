"""add title relations refresh state

Revision ID: e24f5a6b7c83
Revises: d13e4f5a6b72
"""
from alembic import op
import sqlalchemy as sa

revision = "e24f5a6b7c83"
down_revision = "d13e4f5a6b72"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("titles", sa.Column("relations_refreshed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("titles", "relations_refreshed_at")
