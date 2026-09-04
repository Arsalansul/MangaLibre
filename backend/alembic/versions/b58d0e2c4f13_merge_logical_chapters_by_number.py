"""merge logical chapters by number, volume becomes an attribute

Sources agree on chapter numbers far more often than on volumes: MangaDex
leaves the volume empty for most of Naruto while MangaLib fills it in, so the
old (title, volume, chapter) identity gave each of those chapters two logical
rows that could never merge -- exactly what the model exists to prevent.

Runs after a91f4c6d2b70 so the retired source's mislabelled releases are gone
before chapter number alone starts deciding what merges with what.

Revision ID: b58d0e2c4f13
Revises: a91f4c6d2b70
"""

from alembic import op


revision = "b58d0e2c4f13"
down_revision = "a91f4c6d2b70"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Rows already split by volume have to be folded together before the
    # narrower constraint can be created. Keep the row that carries a volume
    # (it is the more informative one) and, among equals, the oldest id.
    op.execute("""
        CREATE TEMPORARY TABLE _logical_chapter_merge AS
        SELECT id AS loser_id, keeper_id
        FROM (
            SELECT
                id,
                first_value(id) OVER (
                    PARTITION BY title_id, chapter_number
                    ORDER BY (volume_number <> '') DESC, id
                ) AS keeper_id
            FROM logical_chapters
        ) AS ranked
        WHERE id <> keeper_id
    """)

    # Carry a volume over to a keeper that has none, so folding never loses it.
    op.execute("""
        UPDATE logical_chapters AS keeper
        SET volume_number = donor.volume_number
        FROM (
            SELECT merge.keeper_id, min(loser.volume_number) AS volume_number
            FROM _logical_chapter_merge AS merge
            JOIN logical_chapters AS loser ON loser.id = merge.loser_id
            WHERE loser.volume_number <> ''
            GROUP BY merge.keeper_id
        ) AS donor
        WHERE keeper.id = donor.keeper_id AND keeper.volume_number = ''
    """)

    op.execute("""
        UPDATE source_releases AS release
        SET logical_chapter_id = merge.keeper_id
        FROM _logical_chapter_merge AS merge
        WHERE release.logical_chapter_id = merge.loser_id
    """)
    op.execute("""
        UPDATE chapters AS chapter
        SET logical_chapter_id = merge.keeper_id
        FROM _logical_chapter_merge AS merge
        WHERE chapter.logical_chapter_id = merge.loser_id
    """)
    op.execute("""
        DELETE FROM logical_chapters
        WHERE id IN (SELECT loser_id FROM _logical_chapter_merge)
    """)
    op.execute("DROP TABLE _logical_chapter_merge")

    op.drop_constraint("uq_logical_chapter_number", "logical_chapters", type_="unique")
    op.create_unique_constraint(
        "uq_logical_chapter_number", "logical_chapters", ["title_id", "chapter_number"]
    )


def downgrade() -> None:
    # The merge itself cannot be undone -- which rows were split by volume is
    # not recorded. Only the constraint is restored, and that is safe: rows
    # unique on (title, chapter) are unique on (title, volume, chapter) too.
    op.drop_constraint("uq_logical_chapter_number", "logical_chapters", type_="unique")
    op.create_unique_constraint(
        "uq_logical_chapter_number",
        "logical_chapters",
        ["title_id", "volume_number", "chapter_number"],
    )
