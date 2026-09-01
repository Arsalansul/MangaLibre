"""add localized titles

Revision ID: f19a6d9d2701
Revises: 6f42e70bd128
"""

from alembic import op
import sqlalchemy as sa


revision = "f19a6d9d2701"
down_revision = "6f42e70bd128"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "titles",
        sa.Column("localized_titles", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
    )


def downgrade():
    op.drop_column("titles", "localized_titles")
