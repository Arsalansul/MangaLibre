"""align the schema the migrations build with the one create_all builds

The development database was created by create_all in init_db.py and had never
been under alembic. Comparing it against a database built by this chain turned
up three kinds of drift, all of them fixed here and in the models so the two
ways of creating a database agree from now on.

  * chapters.rating is created by 0001 but no model has declared it for a long
    time, so every migrated database carries a dead column.
  * A set of server defaults exists only on the migrated side, because the
    models declared the Python-side default alone. chapters.language is among
    them and is NOT NULL, so a raw INSERT that worked against a migrated
    database failed against a create_all one.
  * Eight uniqueness rules are constraints on the migrated side and unique
    indexes on the create_all side, and genres.name had no uniqueness at all
    there. The guarantee is the same, but only a constraint can be named in
    ON CONFLICT ON CONSTRAINT or dropped by a later op.drop_constraint.
  * comments.title_id is declared ON DELETE CASCADE but 0001 created the key
    without it, so deleting a title fails on a migrated database.

Revision ID: c7d2f4a6b815
Revises: b58d0e2c4f13
"""

from alembic import op


revision = "c7d2f4a6b815"
down_revision = "b58d0e2c4f13"
branch_labels = None
depends_on = None

# Exactly the defaults the models now declare, so the two cannot disagree again.
DEFAULTS = (
    ("chapters", "language", "'ru'"),
    ("chapters", "pages_count", "0"),
    ("comments", "likes_count", "0"),
    ("reviews", "is_spoiler", "false"),
    ("reviews", "likes_count", "0"),
    ("reviews", "is_deleted", "false"),
    ("titles", "rating", "0"),
    ("titles", "rating_count", "0"),
    ("titles", "is_favorite", "false"),
    ("titles", "is_adult", "false"),
    ("user_library", "status", "'reading'"),
    ("users", "rating", "0"),
    ("users", "is_active", "true"),
    ("users", "is_admin", "false"),
)

# (table, constraint, columns, the unique index create_all left in its place)
UNIQUES = (
    ("chapters", "chapters_mangadex_id_key", "mangadex_id", "ix_chapters_mangadex_id"),
    ("genres", "genres_name_key", "name", None),
    ("genres", "genres_slug_key", "slug", "ix_genres_slug"),
    ("refresh_sessions", "refresh_sessions_token_hash_key", "token_hash", "ix_refresh_sessions_token_hash"),
    ("titles", "titles_mangadex_id_key", "mangadex_id", "ix_titles_mangadex_id"),
    ("user_ratings", "uq_user_rating", "user_id, title_id", "uq_user_rating"),
    ("users", "users_email_key", "email", "ix_users_email"),
    ("users", "users_username_key", "username", "ix_users_username"),
)

# Duplicates of the primary key's own index, produced by "primary_key=True,
# index=True" in the models. They cost every write and guarantee nothing.
REDUNDANT_PRIMARY_KEY_INDEXES = (
    "ix_authors_id",
    "ix_chapters_id",
    "ix_comments_id",
    "ix_genres_id",
    "ix_titles_id",
    "ix_user_library_id",
    "ix_user_ratings_id",
    "ix_user_read_progress_id",
    "ix_users_id",
    # Not a primary key, but equally redundant: the UNIQUE constraint added
    # above already indexes the column, so the migrated side carried two.
    "ix_refresh_sessions_token_hash",
)


def upgrade() -> None:
    op.execute("ALTER TABLE chapters DROP COLUMN IF EXISTS rating")

    for table, column, default in DEFAULTS:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN {column} SET DEFAULT {default}")

    for table, constraint, columns, legacy_index in UNIQUES:
        # Inside the branch the constraint is known to be absent, so an index
        # of that name is standalone and safe to drop.
        drop = f"DROP INDEX IF EXISTS {legacy_index};" if legacy_index else ""
        op.execute(f"""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = '{constraint}'
                      AND conrelid = '{table}'::regclass
                ) THEN
                    {drop}
                    ALTER TABLE {table}
                        ADD CONSTRAINT {constraint} UNIQUE ({columns});
                END IF;
            END $$;
        """)

    for index in REDUNDANT_PRIMARY_KEY_INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {index}")

    # Comment.title_id has always said ON DELETE CASCADE, but 0001 created the
    # key without it, so deleting a title fails on a migrated database while it
    # works on a create_all one.
    op.execute("""
        DO $$
        DECLARE
            stale text;
        BEGIN
            SELECT conname INTO stale
            FROM pg_constraint
            WHERE conrelid = 'comments'::regclass
              AND contype = 'f'
              AND pg_get_constraintdef(oid) LIKE 'FOREIGN KEY (title_id)%'
              AND pg_get_constraintdef(oid) NOT LIKE '%ON DELETE CASCADE%';
            IF stale IS NOT NULL THEN
                EXECUTE format('ALTER TABLE comments DROP CONSTRAINT %I', stale);
                ALTER TABLE comments
                    ADD CONSTRAINT comments_title_id_fkey
                    FOREIGN KEY (title_id) REFERENCES titles(id) ON DELETE CASCADE;
            END IF;
        END $$;
    """)


def downgrade() -> None:
    # Nothing to undo. This revision only removes drift: the defaults and the
    # uniqueness rules it settles belong to 0001, and the objects it drops are
    # a dead column and indexes that duplicated a primary key. Restoring any of
    # it would just hand the next comparison the same findings back.
    pass
