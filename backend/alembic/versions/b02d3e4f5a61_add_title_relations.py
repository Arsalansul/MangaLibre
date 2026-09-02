"""add MangaDex title relations

Revision ID: b02d3e4f5a61
Revises: a91c2d4e5f60
"""
from alembic import op
import sqlalchemy as sa

revision = "b02d3e4f5a61"
down_revision = "a91c2d4e5f60"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "title_relations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title_id", sa.Integer(), sa.ForeignKey("titles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("related_mangadex_id", sa.String(), nullable=False),
        sa.Column("relation_type", sa.String(), nullable=False),
        sa.UniqueConstraint("title_id", "related_mangadex_id", "relation_type", name="uq_title_relation"),
    )
    op.create_index("ix_title_relations_title_id", "title_relations", ["title_id"])
    op.create_index("ix_title_relations_related_mangadex_id", "title_relations", ["related_mangadex_id"])


def downgrade() -> None:
    op.drop_table("title_relations")
