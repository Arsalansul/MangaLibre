"""add title chapter count metadata

Revision ID: d34f79a21c08
Revises: c84a137e2f52
"""

from alembic import op
import sqlalchemy as sa


revision = "d34f79a21c08"
down_revision = "c84a137e2f52"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "titles",
        sa.Column("chapter_count_hint", sa.Integer(), nullable=True),
    )
    op.add_column(
        "titles",
        sa.Column(
            "chapter_counts_by_language",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'::json"),
        ),
    )


def downgrade() -> None:
    op.drop_column("titles", "chapter_counts_by_language")
    op.drop_column("titles", "chapter_count_hint")
