"""record read progress against the logical chapter, not the legacy row

`user_read_progress.chapter_id` pointed at `chapters`, the pre-multi-source
mirror of MangaDex. Only 7180 of ~290000 stored releases have a row there, so a
chapter served by any other source could not be marked read at all -- the reader
silently skipped the call, and a title read entirely from Nyora accumulated no
progress whatsoever.

`logical_chapters` is the identity every source already merges on, which is also
the right unit for the question being asked: chapter 42 is read once, whichever
site's scan of it the reader opened.

Every existing row carries a chapter with a logical chapter behind it, so the
backfill is exact; a row that somehow has none is dropped rather than guessed
at, since an unread chapter shown as read is the worse of the two errors.

Revision ID: d47b1c9e3f28
Revises: c7d2f4a6b815
"""

import sqlalchemy as sa
from alembic import op


revision = "d47b1c9e3f28"
down_revision = "c7d2f4a6b815"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_read_progress",
        sa.Column("logical_chapter_id", sa.Integer(), nullable=True),
    )
    op.execute("""
        UPDATE user_read_progress AS progress
        SET logical_chapter_id = chapters.logical_chapter_id
        FROM chapters
        WHERE chapters.id = progress.chapter_id
          AND chapters.logical_chapter_id IS NOT NULL
    """)
    op.execute("DELETE FROM user_read_progress WHERE logical_chapter_id IS NULL")

    # The same chapter could be recorded twice before: nothing but application
    # code stopped it, and re-keying folds two languages of one chapter into one
    # row. Fold the duplicates before the constraint that forbids them.
    op.execute("""
        DELETE FROM user_read_progress
        WHERE id NOT IN (
            SELECT min(id) FROM user_read_progress
            GROUP BY user_id, logical_chapter_id
        )
    """)

    op.drop_column("user_read_progress", "chapter_id")
    op.alter_column("user_read_progress", "logical_chapter_id", nullable=False)
    op.create_index(
        "ix_user_read_progress_logical_chapter_id",
        "user_read_progress",
        ["logical_chapter_id"],
    )
    op.create_foreign_key(
        "user_read_progress_logical_chapter_id_fkey",
        "user_read_progress",
        "logical_chapters",
        ["logical_chapter_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_unique_constraint(
        "uq_user_logical_chapter",
        "user_read_progress",
        ["user_id", "logical_chapter_id"],
    )


def downgrade() -> None:
    op.add_column(
        "user_read_progress",
        sa.Column("chapter_id", sa.Integer(), nullable=True),
    )
    # A logical chapter can have several legacy rows (one per language) and the
    # old schema could only name one, so the oldest stands in for the chapter.
    op.execute("""
        UPDATE user_read_progress AS progress
        SET chapter_id = (
            SELECT min(chapters.id) FROM chapters
            WHERE chapters.logical_chapter_id = progress.logical_chapter_id
        )
    """)
    op.execute("DELETE FROM user_read_progress WHERE chapter_id IS NULL")

    op.drop_constraint("uq_user_logical_chapter", "user_read_progress", type_="unique")
    op.drop_constraint(
        "user_read_progress_logical_chapter_id_fkey",
        "user_read_progress",
        type_="foreignkey",
    )
    op.drop_index("ix_user_read_progress_logical_chapter_id", "user_read_progress")
    op.drop_column("user_read_progress", "logical_chapter_id")
    op.alter_column("user_read_progress", "chapter_id", nullable=False)
    op.create_foreign_key(
        "user_read_progress_chapter_id_fkey",
        "user_read_progress",
        "chapters",
        ["chapter_id"],
        ["id"],
    )
