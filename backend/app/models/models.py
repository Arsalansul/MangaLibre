from sqlalchemy import CheckConstraint, Column, Date, Index, Integer, String, Float, DateTime, JSON, Text, Boolean, ForeignKey, UniqueConstraint, func, text as sql_text
from sqlalchemy.orm import DeclarativeBase, deferred, relationship


class Base(DeclarativeBase):
    pass


class SourceRedirectReport(Base):
    __tablename__ = "source_redirect_reports"

    source_key = Column(String(96), primary_key=True)
    from_host = Column(String(253), primary_key=True)
    to_host = Column(String(253), primary_key=True)
    status = Column(Integer, nullable=False)
    example_path = Column(String(120), nullable=False)
    occurrences = Column(Integer, nullable=False)
    last_seen_at = Column(DateTime(timezone=True), nullable=False)
    next_attempt_at = Column(DateTime(timezone=True), nullable=False)
    post_started = Column(Boolean, nullable=False)
    issue_number = Column(Integer, nullable=True)


# A title a team brought in themselves still needs a value in the column every
# join, unique index and sync path is built on, so it gets a synthetic one.
# The prefix is what tells the MangaDex-facing code -- relation imports,
# catalogue refreshes -- that there is no upstream row to go and read.
LOCAL_TITLE_PREFIX = "local:"


def is_local_title(mangadex_id: str | None) -> bool:
    return bool(mangadex_id) and mangadex_id.startswith(LOCAL_TITLE_PREFIX)


class Title(Base):
    __tablename__ = "titles"

    id = Column(Integer, primary_key=True)
    # Not always a MangaDex id: see LOCAL_TITLE_PREFIX.
    mangadex_id = Column(String, unique=True, nullable=False)
    title = Column(String, nullable=False)
    localized_titles = Column(JSON, default=dict, nullable=False, server_default="{}")
    alt_titles = Column(JSON, default=list)
    # Every name above, lowercased into one string, so that searching by name
    # is one indexed lookup rather than a scan expanding JSON row by row. A
    # database trigger keeps it current -- nothing in Python writes it, and
    # nothing outside search reads it, hence deferred.
    search_text = deferred(Column(Text))
    available_chapter_languages = Column(JSON, default=list, nullable=False, server_default="[]")
    chapter_count_hint = Column(Integer, nullable=True)
    chapter_counts_by_language = Column(JSON, default=dict, nullable=False, server_default="{}")
    description = Column(Text)
    cover_image = Column(String)
    status = Column(String)  # ongoing, completed, hiatus, cancelled
    type = Column(String)  # manga, manhua, manhwa, onemanga
    rating = Column(Float, default=0.0, server_default=sql_text("0"))
    rating_count = Column(Integer, default=0, server_default="0")
    # Imported votes are the starting weight of MangaLibre's public rating.
    # Keep them separate from UserRating so changing a local vote can
    # deterministically rebuild the aggregate instead of compounding a rounded
    # average.
    rating_seed = Column(Float, nullable=True)
    rating_seed_count = Column(Integer, default=0, nullable=False, server_default="0")
    rating_seed_source = Column(String, nullable=True)
    rating_seed_source_url = Column(String, nullable=True)
    rating_seed_checked_at = Column(DateTime(timezone=True), nullable=True)
    is_favorite = Column(Boolean, default=False, server_default=sql_text("false"))
    year = Column(Integer)
    content_rating = Column(String, nullable=False, default="safe", server_default="safe")
    # An administrator may correct a bad upstream classification. Source
    # refreshes keep writing their snapshots, but this explicit catalogue
    # decision remains authoritative until an administrator changes it.
    content_rating_override = Column(String, nullable=True)
    # Compatibility for old dumps and scripts. Public visibility is decided by
    # content_rating; this boolean can be removed after every deployment has
    # crossed the content-rating migration.
    is_adult = Column(Boolean, default=False, server_default=sql_text("false"))
    moderation_status = Column(String, nullable=False, default="public", server_default="public", index=True)
    moderation_reason = Column(String, nullable=True)
    moderation_evidence = Column(JSON, default=list, nullable=False, server_default="[]")
    moderation_checked_at = Column(DateTime(timezone=True), nullable=True)
    moderation_override = Column(Boolean, default=False, nullable=False, server_default=sql_text("false"))
    relations_refreshed_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    chapters = relationship("Chapter", back_populates="title", cascade="all, delete-orphan")
    source_mappings = relationship("SourceTitleMapping", back_populates="title", cascade="all, delete-orphan")
    logical_chapters = relationship("LogicalChapter", back_populates="title", cascade="all, delete-orphan")
    genres = relationship("Genre", secondary="title_genres", back_populates="titles")
    authors = relationship("Author", secondary="title_authors", back_populates="titles")
    user_library = relationship("UserLibrary", back_populates="title")
    comments = relationship("Comment", back_populates="title", cascade="all, delete-orphan")
    user_ratings = relationship("UserRating", back_populates="title", cascade="all, delete-orphan")
    artworks = relationship(
        "TitleArtwork",
        back_populates="title",
        cascade="all, delete-orphan",
        order_by="(TitleArtwork.sort_order, TitleArtwork.id)",
    )


class TitleArtwork(Base):
    """A stable artwork role supplied by one title metadata source."""

    __tablename__ = "title_artworks"
    __table_args__ = (
        UniqueConstraint(
            "title_id", "source_key", "source_image_id",
            name="uq_title_artwork_source_image",
        ),
        CheckConstraint("kind IN ('poster')", name="ck_title_artwork_kind"),
    )

    id = Column(Integer, primary_key=True)
    title_id = Column(Integer, ForeignKey("titles.id", ondelete="CASCADE"), nullable=False, index=True)
    source_key = Column(String, nullable=False)
    source_image_id = Column(String, nullable=False)
    image_url = Column(String, nullable=False)
    kind = Column(String, nullable=False, default="poster", server_default="poster")
    sort_order = Column(Integer, nullable=False, default=100, server_default="100")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    title = relationship("Title", back_populates="artworks")


class Chapter(Base):
    __tablename__ = "chapters"

    id = Column(Integer, primary_key=True)
    mangadex_id = Column(String, unique=True, nullable=False)
    title_id = Column(Integer, ForeignKey("titles.id"), nullable=False)
    chapter_number = Column(String, nullable=False)
    name = Column(String, nullable=True)
    volume_number = Column(String, nullable=True)
    translator = Column(String)
    language = Column(String, nullable=False, default="ru", server_default="ru")
    pages_count = Column(Integer, default=0, server_default="0")
    hash = Column(String)
    external_url = Column(String, nullable=True)
    logical_chapter_id = Column(Integer, ForeignKey("logical_chapters.id", ondelete="SET NULL"), nullable=True, index=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    title = relationship("Title", back_populates="chapters")
    logical_chapter = relationship("LogicalChapter", back_populates="legacy_releases")


class SourceTitleMapping(Base):
    __tablename__ = "source_title_mappings"
    __table_args__ = (
        UniqueConstraint("source_key", "source_title_id", name="uq_source_title_identity"),
        UniqueConstraint("title_id", "source_key", name="uq_title_source"),
        # The two halves of what the sweep draws: the rows never asked about
        # yet, then the rows asked about longest ago. `source_key` alone is
        # 85584 index hits and a sort for `mangadex`.
        #
        # The first is partial and empties itself: after one full cycle nothing
        # is unasked any more, and it costs nothing to keep. PostgreSQL gets
        # both from `init_db.py` as well, because `create_all` never runs there
        # -- these are declared here so one definition serves both databases.
        Index("ix_source_title_mappings_unswept", "source_key", "id",
              postgresql_where=sql_text("chapters_refreshed_at IS NULL"),
              sqlite_where=sql_text("chapters_refreshed_at IS NULL")),
        Index("ix_source_title_mappings_swept", "source_key", "chapters_refreshed_at"),
    )

    id = Column(Integer, primary_key=True)
    title_id = Column(Integer, ForeignKey("titles.id", ondelete="CASCADE"), nullable=False, index=True)
    source_key = Column(String, nullable=False, index=True)
    source_title_id = Column(String, nullable=False)
    confirmed = Column(Boolean, nullable=False, default=True, server_default="true")
    # Last metadata seen from this source.  Refreshes only overwrite fields
    # that still equal this snapshot, which preserves later editorial edits.
    metadata_snapshot = Column(JSON, nullable=True)
    metadata_refreshed_at = Column(DateTime(timezone=True), nullable=True)
    # A structural parser failure is terminal for this exact title/source pair.
    # Keeping it in PostgreSQL prevents every page visit from hammering a source
    # whose markup the adapter cannot currently understand.
    chapter_refresh_error = Column(Text, nullable=True)
    # The soft counterpart, and the only thing keeping a pair that fails for a
    # reason we cannot name out of the front of the queue forever: both the
    # sweep and the feed pass stamp it and both skip a pair stamped inside
    # `SWEEP_RETRY_AFTER`. One column and one window on purpose -- see
    # `source_sweep.cooled`.
    chapter_refresh_failed_at = Column(DateTime(timezone=True), nullable=True)
    chapters_refreshed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    title = relationship("Title", back_populates="source_mappings")


class MwxCatalogCursor(Base):
    __tablename__ = "mwx_catalog_cursors"

    source_key = Column(String, primary_key=True)
    next_page = Column(Integer, nullable=False, default=1, server_default="1")
    empty_attempts = Column(Integer, nullable=False, default=0, server_default="0")
    exhausted = Column(Boolean, nullable=False, default=False, server_default="false")
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class MwxCatalogCandidate(Base):
    __tablename__ = "mwx_catalog_candidates"
    __table_args__ = (UniqueConstraint("source_key", "source_title_id", name="uq_mwx_catalog_candidate"),)

    id = Column(Integer, primary_key=True)
    source_key = Column(String, nullable=False, index=True)
    source_title_id = Column(String, nullable=False)
    catalog_title = Column(String, nullable=False)
    cover_image = Column(String, nullable=True)
    state = Column(String, nullable=False, default="pending", server_default="pending", index=True)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    error = Column(Text, nullable=True)
    # What an ambiguous decision was made from, kept so the queue can be
    # drawn -- and richer signals compared -- without asking the source again.
    match_ids = Column(JSON, nullable=True)
    # The same candidates with the score and the signals behind it, best first.
    match_scores = Column(JSON, nullable=True)
    metadata_snapshot = Column(JSON, nullable=True)
    # The normalised name every source card for one work shares, so the queue
    # can ask about the work once instead of once per site that carries it.
    group_key = Column(String, nullable=True, index=True)
    title_id = Column(Integer, ForeignKey("titles.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class LogicalChapter(Base):
    __tablename__ = "logical_chapters"
    __table_args__ = (
        # Chapter number alone is the identity. Volume must stay out of it:
        # sources disagree about volumes far more often than about chapter
        # numbers -- MangaDex leaves the volume empty for most of Naruto while
        # MangaLib fills it in -- and including it split every such chapter into
        # two logical chapters that never merged.
        UniqueConstraint("title_id", "chapter_number", name="uq_logical_chapter_number"),
    )

    id = Column(Integer, primary_key=True)
    title_id = Column(Integer, ForeignKey("titles.id", ondelete="CASCADE"), nullable=False, index=True)
    chapter_number = Column(String, nullable=False)
    # An attribute, not part of the identity: filled by whichever source knows it.
    volume_number = Column(String, nullable=False, default="", server_default="")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    title = relationship("Title", back_populates="logical_chapters")
    releases = relationship("SourceRelease", back_populates="logical_chapter", cascade="all, delete-orphan")
    legacy_releases = relationship("Chapter", back_populates="logical_chapter")
    read_progress = relationship("UserReadProgress", back_populates="logical_chapter", cascade="all, delete-orphan")
    comments = relationship("Comment", back_populates="logical_chapter", cascade="all, delete-orphan")


class SourceRelease(Base):
    __tablename__ = "source_releases"
    __table_args__ = (
        UniqueConstraint("source_key", "source_chapter_id", name="uq_source_release_identity"),
    )

    id = Column(Integer, primary_key=True)
    logical_chapter_id = Column(Integer, ForeignKey("logical_chapters.id", ondelete="CASCADE"), nullable=False, index=True)
    source_key = Column(String, nullable=False, index=True)
    source_chapter_id = Column(String, nullable=False)
    language = Column(String, nullable=False, index=True)
    translator = Column(String, nullable=True)
    name = Column(String, nullable=True)
    pages_count = Column(Integer, nullable=False, default=0, server_default="0")
    content_hash = Column(String, nullable=True)
    external_url = Column(String, nullable=True)
    is_available = Column(Boolean, nullable=False, default=True, server_default="true")
    legacy_chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="SET NULL"), nullable=True, unique=True)
    # Set only on source_key == 'local' rows: it marks a release this site hosts
    # itself and is what the public team page counts. SET NULL rather than
    # CASCADE -- deleting a team must not silently delete chapters readers are
    # part way through.
    team_id = Column(Integer, ForeignKey("teams.id", ondelete="SET NULL"), nullable=True, index=True)
    published_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    logical_chapter = relationship("LogicalChapter", back_populates="releases")
    legacy_chapter = relationship("Chapter")
    team = relationship("Team", back_populates="releases")
    pages = relationship(
        "ChapterPage",
        back_populates="release",
        cascade="all, delete-orphan",
        order_by="ChapterPage.position",
    )


class Genre(Base):
    __tablename__ = "genres"

    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)
    slug = Column(String, unique=True, nullable=False)
    # Two controls, one table: "genre" is the short authored list the Genre
    # filter offers, "tag" the long list of themes and formats the importers
    # bring in. Without the split both controls showed the same 194 options.
    kind = Column(String, nullable=False, server_default="tag")
    # `name` is whatever spelling founded the row; these are the pair the
    # catalogue renders, picked by the reader's interface language.
    name_ru = Column(String)
    name_en = Column(String)

    titles = relationship("Title", secondary="title_genres", back_populates="genres")
    aliases = relationship("GenreAlias", back_populates="genre", cascade="all, delete-orphan")


class GenreAlias(Base):
    """Every spelling that has ever meant one genre, folded to a lookup key.

    Importers speak different languages and spell the same label several ways.
    Before this table each spelling founded its own row, and the vocabulary
    grew to 194 entries, half of them duplicates and typos of the other half.
    """

    __tablename__ = "genre_aliases"

    alias = Column(String, primary_key=True)
    genre_id = Column(Integer, ForeignKey("genres.id", ondelete="CASCADE"), nullable=False, index=True)

    genre = relationship("Genre", back_populates="aliases")


class TitleGenre(Base):
    __tablename__ = "title_genres"
    title_id = Column(Integer, ForeignKey("titles.id"), primary_key=True)
    genre_id = Column(Integer, ForeignKey("genres.id"), primary_key=True)


class Author(Base):
    __tablename__ = "authors"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    role = Column(String)  # story, art, both

    titles = relationship("Title", secondary="title_authors", back_populates="authors")


class TitleAuthor(Base):
    __tablename__ = "title_authors"
    title_id = Column(Integer, ForeignKey("titles.id"), primary_key=True)
    author_id = Column(Integer, ForeignKey("authors.id"), primary_key=True)


class TitleNameKey(Base):
    """Every name a title can be recognised by, normalised, one row each.

    The same keys `title_match.names_from` produces, kept where they can be
    looked up instead of assembled: matching one source card used to mean
    reading all 166241 titles and folding their three name columns into a
    dictionary of 408383 keys, for a handful of `get` calls against it.

    The keys are written by Python, never by SQL. A trigger only records that a
    row's names changed (see `title_name_key_queue`) -- "this row changed"
    cannot be got wrong, while a second spelling of `normalized_name` in
    plpgsql could drift from the first over ß, final sigma or whatever the
    database's ctype thinks a letter is, and drift here is silent: a title
    quietly stops matching itself and is imported a second time.
    """

    __tablename__ = "title_name_keys"
    __table_args__ = (Index("ix_title_name_keys_name_key", "name_key"),)

    title_id = Column(
        Integer, ForeignKey("titles.id", ondelete="CASCADE"), primary_key=True
    )
    name_key = Column(String, primary_key=True)


class TitleNameKeyQueue(Base):
    """Titles whose names changed and whose keys have not been rewritten yet.

    No foreign key: the trigger fires inside the transaction that wrote the
    title, and a row here is a note to self, not a reference. A title deleted
    before the note is read leaves one behind, which the reconciler drops
    along with it.
    """

    __tablename__ = "title_name_key_queue"

    title_id = Column(Integer, primary_key=True)


class TitleRelation(Base):
    __tablename__ = "title_relations"
    __table_args__ = (
        UniqueConstraint("title_id", "related_mangadex_id", "relation_type", name="uq_title_relation"),
    )

    id = Column(Integer, primary_key=True)
    title_id = Column(Integer, ForeignKey("titles.id", ondelete="CASCADE"), nullable=False, index=True)
    related_mangadex_id = Column(String, nullable=False, index=True)
    relation_type = Column(String, nullable=False)
    target_unavailable = Column(Boolean, nullable=False, default=False, server_default="false")


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False)
    email = Column(String, unique=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    avatar = Column(String)
    active_avatar_frame = Column(String(48), nullable=True)
    rating = Column(Integer, default=0, server_default="0")
    is_active = Column(Boolean, default=True, server_default=sql_text("true"))
    is_admin = Column(Boolean, default=False, server_default=sql_text("false"))
    profile_is_public = Column(Boolean, default=False, server_default=sql_text("false"), nullable=False)
    profile_show_activity = Column(Boolean, default=True, server_default=sql_text("true"), nullable=False)
    profile_show_library = Column(Boolean, default=True, server_default=sql_text("true"), nullable=False)
    profile_show_ratings = Column(Boolean, default=True, server_default=sql_text("true"), nullable=False)
    profile_show_genres = Column(Boolean, default=True, server_default=sql_text("true"), nullable=False)
    password_changed_at = Column(DateTime(timezone=True), nullable=True)
    # Access tokens carry this generation. Its default invalidates every token
    # created before the field existed; consent completion increments it again
    # so a pre-consent access token can never become valid later.
    session_version = Column(Integer, nullable=False, default=0, server_default="0")
    # Existing readers are never forced through a new registration step. New
    # accounts set this flag explicitly and clear it when they save or skip the
    # taste survey.
    recommendation_onboarding_pending = Column(
        Boolean, nullable=False, default=False, server_default=sql_text("false")
    )
    # Cache keys carry the version, so a preference/library/rating write can
    # invalidate recommendations without scanning Redis for old keys.
    recommendation_profile_version = Column(
        Integer, nullable=False, default=1, server_default="1"
    )

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    library = relationship("UserLibrary", back_populates="user", cascade="all, delete-orphan")
    read_progress = relationship("UserReadProgress", back_populates="user", cascade="all, delete-orphan")
    comments = relationship("Comment", back_populates="user", cascade="all, delete-orphan")
    ratings = relationship("UserRating", back_populates="user", cascade="all, delete-orphan")
    favorites = relationship("UserFavorite", back_populates="user", cascade="all, delete-orphan")
    comment_reactions = relationship("CommentReaction", back_populates="user", cascade="all, delete-orphan")
    reviews = relationship("Review", back_populates="user", passive_deletes=True)
    review_likes = relationship("ReviewLike", back_populates="user", cascade="all, delete-orphan")
    refresh_sessions = relationship("RefreshSession", back_populates="user", cascade="all, delete-orphan")
    document_acceptances = relationship("UserDocumentAcceptance", back_populates="user", cascade="all, delete-orphan")
    consent_challenges = relationship("ConsentChallenge", back_populates="user", cascade="all, delete-orphan")
    password_reset_tokens = relationship("PasswordResetToken", back_populates="user", cascade="all, delete-orphan")
    external_accounts = relationship("ExternalAccount", back_populates="user", cascade="all, delete-orphan")
    external_link_attempts = relationship("ExternalLinkAttempt", back_populates="user", cascade="all, delete-orphan")
    collections = relationship("Collection", back_populates="owner", cascade="all, delete-orphan")
    saved_collections = relationship("CollectionSave", back_populates="user", cascade="all, delete-orphan")
    recommendation_preferences = relationship(
        "UserRecommendationPreference", back_populates="user", cascade="all, delete-orphan"
    )
    recommendation_feedback = relationship(
        "UserRecommendationFeedback", back_populates="user", cascade="all, delete-orphan"
    )


class UserRecommendationPreference(Base):
    __tablename__ = "user_recommendation_preferences"
    __table_args__ = (
        UniqueConstraint("user_id", "genre_id", name="uq_user_recommendation_preference"),
        CheckConstraint("weight BETWEEN 1 AND 3", name="ck_recommendation_preference_weight"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    genre_id = Column(Integer, ForeignKey("genres.id", ondelete="CASCADE"), nullable=False, index=True)
    weight = Column(Integer, nullable=False, default=1, server_default="1")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="recommendation_preferences")
    genre = relationship("Genre")


class UserRecommendationFeedback(Base):
    __tablename__ = "user_recommendation_feedback"
    __table_args__ = (
        UniqueConstraint("user_id", "title_id", name="uq_user_recommendation_feedback"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title_id = Column(Integer, ForeignKey("titles.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="recommendation_feedback")
    title = relationship("Title")


class Collection(Base):
    __tablename__ = "collections"
    __table_args__ = (
        CheckConstraint("visibility IN ('public', 'unlisted', 'private')", name="ck_collection_visibility"),
        UniqueConstraint("source_key", "source_collection_id", name="uq_collection_external_source"),
        Index("ix_collections_public_updated", "visibility", "updated_at"),
    )

    id = Column(Integer, primary_key=True)
    owner_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    slug = Column(String(96), unique=True, nullable=False, index=True)
    name = Column(String(120), nullable=False)
    description = Column(Text, nullable=False, default="", server_default="")
    visibility = Column(String(16), nullable=False, default="private", server_default="private")
    source_key = Column(String(32), nullable=True)
    source_collection_id = Column(String(160), nullable=True)
    source_url = Column(String, nullable=True)
    synced_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    owner = relationship("User", back_populates="collections")
    items = relationship("CollectionItem", back_populates="collection", cascade="all, delete-orphan", order_by="CollectionItem.position")
    saves = relationship("CollectionSave", back_populates="collection", cascade="all, delete-orphan")
    reports = relationship("CollectionReport", back_populates="collection", cascade="all, delete-orphan")


class CollectionItem(Base):
    __tablename__ = "collection_items"
    __table_args__ = (
        UniqueConstraint("collection_id", "title_id", name="uq_collection_title"),
        UniqueConstraint("collection_id", "position", name="uq_collection_position"),
    )

    id = Column(Integer, primary_key=True)
    collection_id = Column(Integer, ForeignKey("collections.id", ondelete="CASCADE"), nullable=False, index=True)
    title_id = Column(Integer, ForeignKey("titles.id", ondelete="CASCADE"), nullable=False, index=True)
    position = Column(Integer, nullable=False)
    note = Column(Text, nullable=False, default="", server_default="")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    collection = relationship("Collection", back_populates="items")
    title = relationship("Title")


class CollectionSave(Base):
    __tablename__ = "collection_saves"
    __table_args__ = (UniqueConstraint("collection_id", "user_id", name="uq_collection_save"),)

    id = Column(Integer, primary_key=True)
    collection_id = Column(Integer, ForeignKey("collections.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    collection = relationship("Collection", back_populates="saves")
    user = relationship("User", back_populates="saved_collections")


class CollectionReport(Base):
    __tablename__ = "collection_reports"
    __table_args__ = (UniqueConstraint("collection_id", "reporter_id", name="uq_collection_reporter"),)

    id = Column(Integer, primary_key=True)
    collection_id = Column(Integer, ForeignKey("collections.id", ondelete="CASCADE"), nullable=False, index=True)
    reporter_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    reason = Column(String(40), nullable=False)
    details = Column(Text, nullable=False, default="", server_default="")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    collection = relationship("Collection", back_populates="reports")
    reporter = relationship("User")


class Friendship(Base):
    """One canonical row for a pair of readers, regardless of request direction."""

    __tablename__ = "friendships"
    __table_args__ = (
        UniqueConstraint("user_low_id", "user_high_id", name="uq_friendship_pair"),
        CheckConstraint("user_low_id < user_high_id", name="ck_friendship_canonical_pair"),
        CheckConstraint(
            "requested_by_id = user_low_id OR requested_by_id = user_high_id",
            name="ck_friendship_requester_in_pair",
        ),
        CheckConstraint("status IN ('pending', 'accepted')", name="ck_friendship_status"),
        Index("ix_friendships_low_status", "user_low_id", "status"),
        Index("ix_friendships_high_status", "user_high_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    user_low_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    user_high_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    requested_by_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    status = Column(String, nullable=False, default="pending", server_default="pending")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    accepted_at = Column(DateTime(timezone=True), nullable=True)


class ExternalAccount(Base):
    """A verified identity at a provider, never an untrusted profile URL."""

    __tablename__ = "external_accounts"
    __table_args__ = (
        UniqueConstraint("provider", "external_user_id", name="uq_external_account_identity"),
        UniqueConstraint("user_id", "provider", name="uq_user_external_provider"),
        CheckConstraint("provider IN ('telegram', 'vk')", name="ck_external_account_provider"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = Column(String, nullable=False, index=True)
    external_user_id = Column(String, nullable=False)
    username = Column(String, nullable=True)
    display_name = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    user = relationship("User", back_populates="external_accounts")


class ExternalLinkAttempt(Base):
    """Short-lived proof that an external callback belongs to a signed-in user."""

    __tablename__ = "external_link_attempts"
    __table_args__ = (
        UniqueConstraint("provider", "token_hash", name="uq_external_link_token"),
        CheckConstraint("provider IN ('telegram', 'vk')", name="ck_external_link_provider"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = Column(String, nullable=False, index=True)
    token_hash = Column(String(64), nullable=False)
    # VK OAuth needs the original PKCE verifier for the code exchange. It is
    # short-lived and useless after `used_at`; Telegram attempts leave it null.
    code_verifier = Column(String, nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    used_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="external_link_attempts")


class RefreshSession(Base):
    __tablename__ = "refresh_sessions"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(64), unique=True, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="refresh_sessions")


class UserDocumentAcceptance(Base):
    """Append-only evidence of the exact legal document version a reader accepted."""

    __tablename__ = "user_document_acceptances"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "document_type", "document_version",
            name="uq_user_document_acceptance_version",
        ),
        CheckConstraint(
            "document_type IN ('terms', 'privacy')",
            name="ck_user_document_acceptance_type",
        ),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    document_type = Column(String(16), nullable=False)
    document_version = Column(String(32), nullable=False)
    accepted_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="document_acceptances")


class ConsentChallenge(Base):
    """Short-lived, single-use proof that credentials were checked before consent."""

    __tablename__ = "consent_challenges"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(64), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="consent_challenges")


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(64), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="password_reset_tokens")


class UserLibrary(Base):
    __tablename__ = "user_library"
    __table_args__ = (UniqueConstraint("user_id", "title_id", name="uq_user_library_user_title"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    title_id = Column(Integer, ForeignKey("titles.id"), nullable=False)
    status = Column(String, default="reading", server_default="reading")  # reading, completed, on_hold, dropped, plan_to_read
    score = Column(Integer, nullable=True)
    notes = Column(Text)
    reading_language = Column(String, nullable=False, default="ru", server_default="ru")
    awareness_frontier = Column(String, nullable=True)
    awareness_initialized = Column(Boolean, nullable=False, default=False, server_default="false")

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user = relationship("User", back_populates="library")
    title = relationship("Title", back_populates="user_library")


class UserFavorite(Base):
    __tablename__ = "user_favorites"
    __table_args__ = (UniqueConstraint("user_id", "title_id", name="uq_user_favorite"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title_id = Column(Integer, ForeignKey("titles.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="favorites")
    title = relationship("Title")


class UserReadProgress(Base):
    """One row per chapter a reader has finished, keyed by logical chapter.

    Not by `Chapter`: that table only ever mirrored MangaDex, so keying on it
    made progress unrecordable for every chapter served by another source. The
    logical chapter is also the honest unit -- chapter 42 is read once, whatever
    site's scan of it was open at the time.
    """

    __tablename__ = "user_read_progress"
    __table_args__ = (
        UniqueConstraint("user_id", "logical_chapter_id", name="uq_user_logical_chapter"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    logical_chapter_id = Column(
        Integer,
        ForeignKey("logical_chapters.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    read_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="read_progress")
    logical_chapter = relationship("LogicalChapter", back_populates="read_progress")


class WalletBalance(Base):
    """Fast projection of the append-only wallet ledger.

    Buckets are separate from day one so a later paid balance can be refunded
    without pretending earned rewards were money. PostgreSQL remains the source
    of truth; Redis must never own any part of this state.
    """

    __tablename__ = "wallet_balances"
    __table_args__ = (
        CheckConstraint("earned_balance >= 0", name="ck_wallet_earned_nonnegative"),
        CheckConstraint("purchased_balance >= 0", name="ck_wallet_purchased_nonnegative"),
        CheckConstraint("bonus_balance >= 0", name="ck_wallet_bonus_nonnegative"),
    )

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    earned_balance = Column(Integer, nullable=False, default=0, server_default="0")
    purchased_balance = Column(Integer, nullable=False, default=0, server_default="0")
    bonus_balance = Column(Integer, nullable=False, default=0, server_default="0")
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class WalletOperation(Base):
    """One user-visible wallet event; entries below are its bucket postings."""

    __tablename__ = "wallet_operations"
    __table_args__ = (
        CheckConstraint("balance_after >= 0", name="ck_wallet_operation_balance_nonnegative"),
        CheckConstraint(
            "kind IN ('reading_reward', 'payment', 'purchase', 'refund', 'bonus', 'adjustment')",
            name="ck_wallet_operation_kind",
        ),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(32), nullable=False)
    idempotency_key = Column(String(96), nullable=False, unique=True)
    reference_type = Column(String(32), nullable=False)
    reference_id = Column(String(96), nullable=False)
    details = Column(JSON, nullable=False, default=dict, server_default="{}")
    balance_after = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)

    entries = relationship(
        "WalletEntry", back_populates="operation", cascade="all, delete-orphan"
    )


class WalletEntry(Base):
    """A signed posting to one wallet bucket."""

    __tablename__ = "wallet_entries"
    __table_args__ = (
        CheckConstraint("amount <> 0", name="ck_wallet_entry_nonzero"),
        CheckConstraint(
            "bucket IN ('earned', 'purchased', 'bonus')", name="ck_wallet_entry_bucket"
        ),
    )

    id = Column(Integer, primary_key=True)
    operation_id = Column(
        Integer, ForeignKey("wallet_operations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    bucket = Column(String(16), nullable=False)
    amount = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    operation = relationship("WalletOperation", back_populates="entries")


class LibraPackage(Base):
    """A server-owned bundle of purchased Libra offered for real money."""

    __tablename__ = "libra_packages"
    __table_args__ = (
        CheckConstraint("libra_amount > 0", name="ck_libra_package_amount_positive"),
        CheckConstraint("price_kopecks > 0", name="ck_libra_package_price_positive"),
        CheckConstraint("version > 0", name="ck_libra_package_version_positive"),
    )

    slug = Column(String(48), primary_key=True)
    name_ru = Column(String(120), nullable=False)
    name_en = Column(String(120), nullable=False)
    libra_amount = Column(Integer, nullable=False)
    price_kopecks = Column(Integer, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True, server_default=sql_text("true"))
    sort_order = Column(Integer, nullable=False, default=0, server_default="0")
    version = Column(Integer, nullable=False, default=1, server_default="1")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class LibraPackageAudit(Base):
    """Append-only record of every administrator catalogue mutation."""

    __tablename__ = "libra_package_audits"
    __table_args__ = (
        CheckConstraint("action IN ('create', 'update')", name="ck_libra_package_audit_action"),
    )

    id = Column(Integer, primary_key=True)
    package_slug = Column(String(48), nullable=False, index=True)
    admin_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    action = Column(String(16), nullable=False)
    before = Column(JSON, nullable=True)
    after = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class LibraPayment(Base):
    """Durable payment intent; all commercial values are immutable snapshots."""

    __tablename__ = "libra_payments"
    __table_args__ = (
        CheckConstraint("libra_amount > 0", name="ck_libra_payment_amount_positive"),
        CheckConstraint("price_kopecks > 0", name="ck_libra_payment_price_positive"),
        CheckConstraint(
            "status IN ('pending', 'succeeded', 'canceled', 'refunded')",
            name="ck_libra_payment_status",
        ),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    package_slug = Column(String(48), nullable=False)
    package_name = Column(String(120), nullable=False)
    libra_amount = Column(Integer, nullable=False)
    price_kopecks = Column(Integer, nullable=False)
    currency = Column(String(3), nullable=False, default="RUB", server_default="RUB")
    provider = Column(String(24), nullable=False, default="robokassa", server_default="robokassa")
    status = Column(String(16), nullable=False, default="pending", server_default="pending", index=True)
    customer_email = Column(String, nullable=False)
    provider_operation_id = Column(String(96), nullable=True, unique=True)
    wallet_operation_id = Column(
        Integer, ForeignKey("wallet_operations.id", ondelete="RESTRICT"), nullable=True, unique=True
    )
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    paid_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AvatarFrame(Base):
    """A sellable avatar-frame product. PostgreSQL is the catalogue authority."""

    __tablename__ = "avatar_frames"
    __table_args__ = (
        CheckConstraint("price >= 0", name="ck_avatar_frame_price_nonnegative"),
        CheckConstraint("render_version >= 1", name="ck_avatar_frame_render_version"),
        CheckConstraint("render_key = slug", name="ck_avatar_frame_renderer_identity"),
        CheckConstraint(
            "status IN ('draft', 'active', 'archived')", name="ck_avatar_frame_status"
        ),
        CheckConstraint(
            "rarity IN ('common', 'rare', 'epic', 'legendary')",
            name="ck_avatar_frame_rarity",
        ),
        CheckConstraint(
            "ends_at IS NULL OR starts_at IS NULL OR ends_at > starts_at",
            name="ck_avatar_frame_sale_window",
        ),
    )

    slug = Column(String(48), primary_key=True)
    name_ru = Column(String(120), nullable=False)
    name_en = Column(String(120), nullable=False)
    description_ru = Column(Text, nullable=False, default="", server_default="")
    description_en = Column(Text, nullable=False, default="", server_default="")
    price = Column(Integer, nullable=False)
    # Rendering is a versioned client capability, distinct from commercial
    # metadata. Asset hashes pin raster revisions; code-native SVGs use NULL.
    render_key = Column(String(48), nullable=False)
    render_version = Column(Integer, nullable=False, default=1, server_default="1")
    asset_hash = Column(String(64), nullable=True)
    rarity = Column(String(16), nullable=False, default="common", server_default="common")
    status = Column(String(16), nullable=False, default="draft", server_default="draft", index=True)
    sort_order = Column(Integer, nullable=False, default=0, server_default="0")
    starts_at = Column(DateTime(timezone=True), nullable=True)
    ends_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class UserAvatarFrame(Base):
    """An avatar frame permanently owned by a reader."""

    __tablename__ = "user_avatar_frames"
    __table_args__ = (
        UniqueConstraint("user_id", "frame_slug", name="uq_user_avatar_frame"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    frame_slug = Column(
        String(48),
        ForeignKey(
            "avatar_frames.slug", ondelete="RESTRICT", name="fk_user_avatar_frames_catalog"
        ),
        nullable=False,
    )
    operation_id = Column(
        Integer, ForeignKey("wallet_operations.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    acquired_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ReadingRewardClaim(Base):
    """Permanent outcome of the first completion of one logical chapter.

    A zero-amount claim means the reader completed the chapter after reaching
    the daily cap. Keeping that row prevents saving the completion until a
    later day and makes the cap a limit on reading rewards, not on API timing.
    """

    __tablename__ = "reading_reward_claims"
    __table_args__ = (
        UniqueConstraint("user_id", "logical_chapter_id", name="uq_reading_reward_claim"),
        CheckConstraint("amount >= 0", name="ck_reading_reward_amount_nonnegative"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    logical_chapter_id = Column(
        Integer,
        ForeignKey("logical_chapters.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    operation_id = Column(
        Integer, ForeignKey("wallet_operations.id", ondelete="RESTRICT"), nullable=True, unique=True
    )
    reward_program_version = Column(Integer, nullable=False, default=1, server_default="1")
    reward_date = Column(Date, nullable=False, index=True)
    amount = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Comment(Base):
    __tablename__ = "comments"
    __table_args__ = (
        CheckConstraint(
            "(title_id IS NOT NULL AND logical_chapter_id IS NULL) OR "
            "(title_id IS NULL AND logical_chapter_id IS NOT NULL)",
            name="ck_comment_exactly_one_target",
        ),
    )

    id = Column(Integer, primary_key=True)
    title_id = Column(Integer, ForeignKey("titles.id", ondelete="CASCADE"), nullable=True)
    # The logical chapter, not a release: one chapter is one discussion however
    # many teams have translated it, and most releases have no `chapters` row to
    # point at in the first place.
    logical_chapter_id = Column(Integer, ForeignKey("logical_chapters.id", ondelete="CASCADE"), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    text = Column(Text, nullable=False)
    parent_id = Column(Integer, ForeignKey("comments.id"), nullable=True)
    likes_count = Column(Integer, default=0, server_default="0")
    dislikes_count = Column(Integer, default=0, nullable=False, server_default="0")
    is_spoiler = Column(Boolean, default=False, nullable=False, server_default=sql_text("false"))
    is_deleted = Column(Boolean, default=False, nullable=False, server_default=sql_text("false"))
    edited_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    title = relationship("Title", back_populates="comments")
    logical_chapter = relationship("LogicalChapter", back_populates="comments")
    user = relationship("User", back_populates="comments")
    replies = relationship("Comment", back_populates="parent", cascade="all, delete-orphan")
    parent = relationship("Comment", back_populates="replies", remote_side=[id])
    reactions = relationship("CommentReaction", back_populates="comment", cascade="all, delete-orphan")


class CommentReaction(Base):
    __tablename__ = "comment_reactions"
    __table_args__ = (
        UniqueConstraint("user_id", "comment_id", name="uq_comment_reaction"),
        CheckConstraint("value IN (-1, 1)", name="ck_comment_reaction_value"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    comment_id = Column(Integer, ForeignKey("comments.id", ondelete="CASCADE"), nullable=False, index=True)
    value = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="comment_reactions")
    comment = relationship("Comment", back_populates="reactions")


class UserRating(Base):
    __tablename__ = "user_ratings"
    __table_args__ = (UniqueConstraint("user_id", "title_id", name="uq_user_rating"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    title_id = Column(Integer, ForeignKey("titles.id"), nullable=False)
    score = Column(Integer, nullable=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="ratings")
    title = relationship("Title", back_populates="user_ratings")


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (
        UniqueConstraint("user_id", "title_id", name="uq_review_user_title"),
        CheckConstraint("rating BETWEEN 1 AND 10", name="ck_review_rating"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    title_id = Column(Integer, ForeignKey("titles.id", ondelete="CASCADE"), nullable=False, index=True)
    rating = Column(Integer, nullable=False)
    heading = Column(String(200), nullable=True)
    body = Column(Text, nullable=False)
    is_spoiler = Column(Boolean, default=False, nullable=False, server_default=sql_text("false"))
    likes_count = Column(Integer, default=0, nullable=False, server_default="0")
    is_deleted = Column(Boolean, default=False, nullable=False, server_default=sql_text("false"))
    edited_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="reviews")
    title = relationship("Title")
    likes = relationship("ReviewLike", back_populates="review", cascade="all, delete-orphan")


class ReviewLike(Base):
    __tablename__ = "review_likes"
    __table_args__ = (UniqueConstraint("user_id", "review_id", name="uq_review_like"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    review_id = Column(Integer, ForeignKey("reviews.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="review_likes")
    review = relationship("Review", back_populates="likes")


class Team(Base):
    """A translation team hosting its releases here rather than elsewhere."""

    __tablename__ = "teams"

    id = Column(Integer, primary_key=True)
    # The public page lives at /team/{slug}, so the slug is the team's address
    # and cannot collide.
    slug = Column(String, unique=True, nullable=False, index=True)
    name = Column(String, nullable=False)
    description = Column(Text, nullable=False, default="", server_default="")
    avatar_url = Column(String, nullable=True)
    banner_url = Column(String, nullable=True)
    is_verified = Column(Boolean, nullable=False, default=False, server_default=sql_text("false"))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    links = relationship(
        "TeamLink",
        back_populates="team",
        cascade="all, delete-orphan",
        order_by="TeamLink.position",
    )
    members = relationship("TeamMember", back_populates="team", cascade="all, delete-orphan")
    releases = relationship("SourceRelease", back_populates="team")


class TeamLink(Base):
    """Where a team collects money and readers -- boosty, telegram, its own site.

    Kept as rows rather than a JSON column on Team because the team edits them as
    a list, and an ordered list of typed rows is what both the editor and the
    public page render.
    """

    __tablename__ = "team_links"

    id = Column(Integer, primary_key=True)
    team_id = Column(Integer, ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String, nullable=False)  # boosty|patreon|telegram|discord|vk|site|other
    url = Column(String, nullable=False)
    label = Column(String, nullable=True)
    position = Column(Integer, nullable=False, default=0, server_default="0")

    team = relationship("Team", back_populates="links")


class TeamMember(Base):
    """Membership is the whole of the "translator" user type.

    A boolean on User would be a second source of truth that can disagree with
    this table, so there is none: a user is a team user exactly while a row here
    exists.
    """

    __tablename__ = "team_members"
    __table_args__ = (UniqueConstraint("team_id", "user_id", name="uq_team_member"),)

    id = Column(Integer, primary_key=True)
    team_id = Column(Integer, ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String, nullable=False, default="editor", server_default="editor")  # owner|editor
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    team = relationship("Team", back_populates="members")
    user = relationship("User")


class ChapterPage(Base):
    """One stored page image -- the first table here that describes real bytes.

    `content_hash` is not an integrity check but part of the public URL: the page
    address changes whenever the bytes do, which is what makes those URLs safe to
    cache forever, unlike every borrowed page image on this site.
    """

    __tablename__ = "chapter_pages"
    __table_args__ = (UniqueConstraint("release_id", "position", name="uq_chapter_page_position"),)

    id = Column(Integer, primary_key=True)
    release_id = Column(Integer, ForeignKey("source_releases.id", ondelete="CASCADE"), nullable=False, index=True)
    position = Column(Integer, nullable=False)  # 0-based and contiguous
    # Opaque to everything but the storage backend: local disk and S3 lay their
    # objects out differently and a reader never sees this value.
    storage_key = Column(String, nullable=False)
    content_hash = Column(String(64), nullable=False)
    content_type = Column(String, nullable=False)
    byte_size = Column(Integer, nullable=False)
    width = Column(Integer, nullable=False)
    height = Column(Integer, nullable=False)

    release = relationship("SourceRelease", back_populates="pages")


class CanarySnapshot(Base):
    """What one canary saw last time, so this time has something to compare to.

    The canaries ask questions whose answer is only meaningful against the
    previous answer: how many sources the feed walk touched, how many chapters
    it retired, when a pass last did any work at all. Held in memory that would
    be true until the first restart -- and a restart is exactly when a thing
    starts going wrong, so the comparison would be missing at the moment it is
    needed. Four rows in a table is the cheapest way to survive one.

    `streak` is why a single reading is not enough to store. A pass finding
    nothing once is ordinary -- a source was down, a feed was empty -- and a
    pass finding nothing twice running is a fault. Alerting on the first
    reading would have the bot cry wolf every time a site had a bad minute.
    """

    __tablename__ = "canary_snapshots"

    # The condition's own name (`feed.sources_dropped`), not a row id: there is
    # exactly one current reading per canary and the name is what asks for it.
    signal = Column(String, primary_key=True)
    observed = Column(JSON, nullable=False)
    streak = Column(Integer, nullable=False, default=0, server_default="0")
    observed_at = Column(DateTime(timezone=True), server_default=func.now(),
                         onupdate=func.now(), nullable=False)

class ReadingDay(Base):
    __tablename__ = "reading_days"

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    day = Column(Date, primary_key=True)
