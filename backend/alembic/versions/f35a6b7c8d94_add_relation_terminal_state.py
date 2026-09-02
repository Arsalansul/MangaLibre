"""mark terminally unavailable related targets

Revision ID: f35a6b7c8d94
Revises: e24f5a6b7c83
"""
from alembic import op
import sqlalchemy as sa

revision = "f35a6b7c8d94"
down_revision = "e24f5a6b7c83"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "title_relations",
        sa.Column("target_unavailable", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("title_relations", "target_unavailable")
