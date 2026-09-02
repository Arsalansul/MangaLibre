"""add title reviews

Revision ID: c2d84f5a9137
Revises: a91c2d4e5f60
"""
from alembic import op
import sqlalchemy as sa

revision = "c2d84f5a9137"
down_revision = "a91c2d4e5f60"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "reviews",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title_id", sa.Integer(), sa.ForeignKey("titles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("heading", sa.String(length=200), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("is_spoiler", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("likes_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("rating BETWEEN 1 AND 10", name="ck_review_rating"),
        sa.UniqueConstraint("user_id", "title_id", name="uq_review_user_title"),
    )
    op.create_index("ix_reviews_user_id", "reviews", ["user_id"])
    op.create_index("ix_reviews_title_id", "reviews", ["title_id"])
    op.create_table(
        "review_likes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("review_id", sa.Integer(), sa.ForeignKey("reviews.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "review_id", name="uq_review_like"),
    )
    op.create_index("ix_review_likes_user_id", "review_likes", ["user_id"])
    op.create_index("ix_review_likes_review_id", "review_likes", ["review_id"])


def downgrade() -> None:
    op.drop_table("review_likes")
    op.drop_table("reviews")
