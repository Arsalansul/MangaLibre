"""add persistent MWX catalogue cursors and candidate queue

Revision ID: f06d8c4a9b31
Revises: e81c5a7b9d20
"""

import sqlalchemy as sa
from alembic import op

revision = "f06d8c4a9b31"
down_revision = "e81c5a7b9d20"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("mwx_catalog_cursors",
        sa.Column("source_key", sa.String(), primary_key=True),
        sa.Column("next_page", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_table("mwx_catalog_candidates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_key", sa.String(), nullable=False),
        sa.Column("source_title_id", sa.String(), nullable=False),
        sa.Column("catalog_title", sa.String(), nullable=False),
        sa.Column("cover_image", sa.String()),
        sa.Column("state", sa.String(), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text()),
        sa.Column("title_id", sa.Integer(), sa.ForeignKey("titles.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("source_key", "source_title_id", name="uq_mwx_catalog_candidate"),
    )
    op.create_index("ix_mwx_catalog_candidates_source_key", "mwx_catalog_candidates", ["source_key"])
    op.create_index("ix_mwx_catalog_candidates_state", "mwx_catalog_candidates", ["state"])
    op.execute("UPDATE source_title_mappings SET source_key = 'mwx-mangabuff' WHERE source_key = 'mangabuff'")
    op.execute("UPDATE source_releases SET source_key = 'mwx-mangabuff' WHERE source_key = 'mangabuff'")


def downgrade():
    op.drop_table("mwx_catalog_candidates")
    op.drop_table("mwx_catalog_cursors")
    op.execute("UPDATE source_title_mappings SET source_key = 'mangabuff' WHERE source_key = 'mwx-mangabuff'")
    op.execute("UPDATE source_releases SET source_key = 'mangabuff' WHERE source_key = 'mwx-mangabuff'")
