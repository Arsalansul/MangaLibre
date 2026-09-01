"""add favorites, chapter comments and reactions

Revision ID: e5a728c3b109
Revises: d34f79a21c08
"""
from alembic import op
import sqlalchemy as sa

revision = "e5a728c3b109"
down_revision = "d34f79a21c08"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("user_favorites",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title_id", sa.Integer(), sa.ForeignKey("titles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "title_id", name="uq_user_favorite"))
    op.create_index("ix_user_favorites_user_id", "user_favorites", ["user_id"])
    op.create_index("ix_user_favorites_title_id", "user_favorites", ["title_id"])
    op.add_column("comments", sa.Column("chapter_id", sa.Integer(), nullable=True))
    op.add_column("comments", sa.Column("dislikes_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("comments", sa.Column("is_spoiler", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("comments", sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("comments", sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True))
    op.alter_column("comments", "title_id", nullable=True)
    op.create_foreign_key("fk_comments_chapter", "comments", "chapters", ["chapter_id"], ["id"], ondelete="CASCADE")
    op.create_check_constraint(
        "ck_comment_exactly_one_target", "comments",
        "(title_id IS NOT NULL AND chapter_id IS NULL) OR (title_id IS NULL AND chapter_id IS NOT NULL)")
    op.create_table("comment_reactions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("comment_id", sa.Integer(), sa.ForeignKey("comments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("value", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("value IN (-1, 1)", name="ck_comment_reaction_value"),
        sa.UniqueConstraint("user_id", "comment_id", name="uq_comment_reaction"))
    op.create_index("ix_comment_reactions_user_id", "comment_reactions", ["user_id"])
    op.create_index("ix_comment_reactions_comment_id", "comment_reactions", ["comment_id"])
    # Keep the newest legacy vote before enforcing one rating per user/title.
    op.execute(sa.text("""
        DELETE FROM user_ratings AS older
        USING user_ratings AS newer
        WHERE older.user_id = newer.user_id
          AND older.title_id = newer.title_id
          AND older.id < newer.id
    """))
    op.create_unique_constraint("uq_user_rating", "user_ratings", ["user_id", "title_id"])


def downgrade() -> None:
    op.drop_constraint("uq_user_rating", "user_ratings", type_="unique")
    op.drop_table("comment_reactions")
    op.drop_constraint("ck_comment_exactly_one_target", "comments", type_="check")
    op.drop_constraint("fk_comments_chapter", "comments", type_="foreignkey")
    for name in ("edited_at", "is_deleted", "is_spoiler", "dislikes_count", "chapter_id"):
        op.drop_column("comments", name)
    op.alter_column("comments", "title_id", nullable=False)
    op.drop_table("user_favorites")
