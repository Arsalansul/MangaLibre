"""drop data left behind by the retired demonicscans source

The source was dropped because it numbers chapters by position instead of by
their real number. Its rows are already hidden from readers (nothing registers
the provider any more), but they cannot simply be left in place: once chapter
number alone becomes the logical-chapter identity in b58d0e2c4f13, a release
labelled "Chapter 1094" but numbered 1148 would join the logical chapter of a
genuine chapter 1148 and claim to be a translation of it.

Runs before the merge so the merge never has to fold that mislabelled data in.

Revision ID: a91f4c6d2b70
Revises: a46b7c8d9e01
"""

from alembic import op


revision = "a91f4c6d2b70"
down_revision = "a46b7c8d9e01"
branch_labels = None
depends_on = None

RETIRED_SOURCE = "nyora-demonicscans"


def upgrade() -> None:
    op.execute(f"DELETE FROM source_releases WHERE source_key = '{RETIRED_SOURCE}'")
    op.execute(f"DELETE FROM source_title_mappings WHERE source_key = '{RETIRED_SOURCE}'")
    # Logical chapters the source was the sole owner of. Left in place they
    # would be chapters that exist for no source and cannot be read.
    op.execute("""
        DELETE FROM logical_chapters AS lc
        WHERE NOT EXISTS (
                SELECT 1 FROM source_releases AS release
                WHERE release.logical_chapter_id = lc.id
            )
          AND NOT EXISTS (
                SELECT 1 FROM chapters AS chapter
                WHERE chapter.logical_chapter_id = lc.id
            )
    """)


def downgrade() -> None:
    # Deleted rows are not recoverable, and re-syncing them is pointless: the
    # provider they came from is no longer part of the build. Downgrading past
    # this revision leaves the catalogue without them, which is the state the
    # application already presents.
    pass
