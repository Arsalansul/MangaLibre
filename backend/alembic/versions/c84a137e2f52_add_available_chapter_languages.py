"""add available chapter languages to titles

Revision ID: c84a137e2f52
Revises: b7c1a3e8d941
"""

from alembic import op
import sqlalchemy as sa


revision = "c84a137e2f52"
down_revision = "b7c1a3e8d941"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "titles",
        sa.Column(
            "available_chapter_languages",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'::json"),
        ),
    )


def downgrade() -> None:
    op.drop_column("titles", "available_chapter_languages")
