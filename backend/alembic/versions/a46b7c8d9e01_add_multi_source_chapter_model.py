"""add multi-source chapter model

Revision ID: a46b7c8d9e01
Revises: f35a6b7c8d94
"""

from alembic import op
import sqlalchemy as sa


revision = "a46b7c8d9e01"
down_revision = "f35a6b7c8d94"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_title_mappings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title_id", sa.Integer(), sa.ForeignKey("titles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_key", sa.String(), nullable=False),
        sa.Column("source_title_id", sa.String(), nullable=False),
        sa.Column("confirmed", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("source_key", "source_title_id", name="uq_source_title_identity"),
        sa.UniqueConstraint("title_id", "source_key", name="uq_title_source"),
    )
    op.create_index("ix_source_title_mappings_title_id", "source_title_mappings", ["title_id"])
    op.create_index("ix_source_title_mappings_source_key", "source_title_mappings", ["source_key"])

    op.create_table(
        "logical_chapters",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title_id", sa.Integer(), sa.ForeignKey("titles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chapter_number", sa.String(), nullable=False),
        sa.Column("volume_number", sa.String(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("title_id", "volume_number", "chapter_number", name="uq_logical_chapter_number"),
    )
    op.create_index("ix_logical_chapters_title_id", "logical_chapters", ["title_id"])

    op.add_column("chapters", sa.Column("logical_chapter_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_chapters_logical_chapter_id",
        "chapters",
        "logical_chapters",
        ["logical_chapter_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_chapters_logical_chapter_id", "chapters", ["logical_chapter_id"])

    op.create_table(
        "source_releases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("logical_chapter_id", sa.Integer(), sa.ForeignKey("logical_chapters.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_key", sa.String(), nullable=False),
        sa.Column("source_chapter_id", sa.String(), nullable=False),
        sa.Column("language", sa.String(), nullable=False),
        sa.Column("translator", sa.String(), nullable=True),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("pages_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("content_hash", sa.String(), nullable=True),
        sa.Column("external_url", sa.String(), nullable=True),
        sa.Column("is_available", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("legacy_chapter_id", sa.Integer(), sa.ForeignKey("chapters.id", ondelete="SET NULL"), nullable=True, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("source_key", "source_chapter_id", name="uq_source_release_identity"),
    )
    op.create_index("ix_source_releases_logical_chapter_id", "source_releases", ["logical_chapter_id"])
    op.create_index("ix_source_releases_source_key", "source_releases", ["source_key"])
    op.create_index("ix_source_releases_language", "source_releases", ["language"])

    op.execute("""
        INSERT INTO source_title_mappings (title_id, source_key, source_title_id, confirmed)
        SELECT id, 'mangadex', mangadex_id, true
        FROM titles
        ON CONFLICT (source_key, source_title_id) DO NOTHING
    """)
    op.execute("""
        INSERT INTO logical_chapters (title_id, volume_number, chapter_number)
        SELECT DISTINCT title_id, COALESCE(volume_number, ''), chapter_number
        FROM chapters
        ON CONFLICT (title_id, volume_number, chapter_number) DO NOTHING
    """)
    op.execute("""
        UPDATE chapters AS chapter
        SET logical_chapter_id = logical.id
        FROM logical_chapters AS logical
        WHERE logical.title_id = chapter.title_id
          AND logical.volume_number = COALESCE(chapter.volume_number, '')
          AND logical.chapter_number = chapter.chapter_number
    """)
    op.execute("""
        INSERT INTO source_releases (
            logical_chapter_id, source_key, source_chapter_id, language,
            translator, name, pages_count, content_hash, external_url,
            is_available, legacy_chapter_id
        )
        SELECT
            chapter.logical_chapter_id, 'mangadex', chapter.mangadex_id,
            chapter.language, chapter.translator, chapter.name,
            COALESCE(chapter.pages_count, 0), chapter.hash,
            chapter.external_url, true, chapter.id
        FROM chapters AS chapter
        WHERE chapter.logical_chapter_id IS NOT NULL
        ON CONFLICT (source_key, source_chapter_id) DO NOTHING
    """)


def downgrade() -> None:
    op.drop_table("source_releases")
    op.drop_index("ix_chapters_logical_chapter_id", table_name="chapters")
    op.drop_constraint("fk_chapters_logical_chapter_id", "chapters", type_="foreignkey")
    op.drop_column("chapters", "logical_chapter_id")
    op.drop_table("logical_chapters")
    op.drop_table("source_title_mappings")
