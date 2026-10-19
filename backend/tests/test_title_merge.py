"""Folding one catalogue row into another without losing what was attached.

The queue is mostly made of works imported twice, so merging them is the action
that actually empties it. What these tests hold to is that a merge never costs a
reader anything: the chapter they were part way through, the rating they gave,
the mapping that tells a site where to fetch from all survive, and where both
rows had their own version of the same thing exactly one of them remains.
"""
from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import (
    Author, Base, Comment, Genre, LogicalChapter, MwxCatalogCandidate, Review,
    SourceRelease, SourceTitleMapping, Title, TitleAuthor, TitleGenre, TitleRelation,
    ReadingRewardClaim, User, UserFavorite, UserLibrary, UserRating, UserReadProgress,
    WalletEntry, WalletOperation,
)
from app.services.title_merge import merge_titles


async def _session():
    engine = create_async_engine(
        "sqlite+aiosqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)()


async def _title(db, name: str, **fields) -> Title:
    title = Title(mangadex_id=f"md-{name}-{fields.get('year', '')}", title=name, **fields)
    db.add(title)
    await db.flush()
    return title


async def _user(db, name: str) -> User:
    user = User(username=name, email=f"{name}@example.com", hashed_password="unused")
    db.add(user)
    await db.flush()
    return user


async def _chapter(db, title: Title, number: str, **fields) -> LogicalChapter:
    chapter = LogicalChapter(title_id=title.id, chapter_number=number, **fields)
    db.add(chapter)
    await db.flush()
    return chapter


@pytest.mark.asyncio
async def test_a_chapter_only_the_dropped_row_had_comes_across():
    db = await _session()
    keep, drop = await _title(db, "Kusuriya"), await _title(db, "Kusuriya", year=2017)
    await _chapter(db, keep, "1")
    await _chapter(db, drop, "2")
    await db.commit()

    report = await merge_titles(db, keep.id, drop.id)
    await db.commit()

    assert report["chapters_folded"] == 0
    numbers = (await db.execute(select(LogicalChapter.chapter_number).where(
        LogicalChapter.title_id == keep.id))).scalars().all()
    assert sorted(numbers) == ["1", "2"]
    assert await db.get(Title, drop.id) is None


@pytest.mark.asyncio
async def test_the_same_chapter_on_both_rows_becomes_one_chapter():
    # Two rows for one work means two copies of chapter 1, each with its own
    # releases and its own readers. Afterwards there is one chapter 1 carrying
    # both sites' releases, and nobody has read it twice.
    db = await _session()
    keep, drop = await _title(db, "Kusuriya"), await _title(db, "Kusuriya", year=2017)
    reader, other = await _user(db, "reader"), await _user(db, "other")
    ours = await _chapter(db, keep, "1")
    theirs = await _chapter(db, drop, "1", volume_number="3")
    db.add_all([
        SourceRelease(logical_chapter_id=ours.id, source_key="mwx-a",
                      source_chapter_id="a1", language="ru"),
        SourceRelease(logical_chapter_id=theirs.id, source_key="mwx-b",
                      source_chapter_id="b1", language="en"),
        UserReadProgress(user_id=reader.id, logical_chapter_id=ours.id),
        UserReadProgress(user_id=reader.id, logical_chapter_id=theirs.id),
        UserReadProgress(user_id=other.id, logical_chapter_id=theirs.id),
        Comment(logical_chapter_id=theirs.id, user_id=reader.id, text="caught up"),
    ])
    await db.flush()
    first_reward = WalletOperation(
        user_id=reader.id, kind="reading_reward", idempotency_key="merge-ours",
        reference_type="logical_chapter", reference_id=str(ours.id), details={},
        balance_after=2,
    )
    first_reward.entries.append(WalletEntry(bucket="earned", amount=2))
    second_reward = WalletOperation(
        user_id=reader.id, kind="reading_reward", idempotency_key="merge-theirs",
        reference_type="logical_chapter", reference_id=str(theirs.id), details={},
        balance_after=4,
    )
    second_reward.entries.append(WalletEntry(bucket="earned", amount=2))
    db.add_all([first_reward, second_reward])
    await db.flush()
    db.add_all([
        ReadingRewardClaim(
            user_id=reader.id, logical_chapter_id=ours.id, operation_id=first_reward.id,
            reward_date=date(2026, 10, 19), amount=2,
        ),
        ReadingRewardClaim(
            user_id=reader.id, logical_chapter_id=theirs.id, operation_id=second_reward.id,
            reward_date=date(2026, 10, 19), amount=2,
        ),
    ])
    await db.commit()

    report = await merge_titles(db, keep.id, drop.id)
    await db.commit()

    assert report["chapters_folded"] == 1
    chapters = (await db.execute(select(LogicalChapter))).scalars().all()
    assert [chapter.id for chapter in chapters] == [ours.id]
    # The volume number the keeper never knew came across with the releases.
    assert chapters[0].volume_number == "3"
    assert {release.source_key for release in (await db.execute(
        select(SourceRelease))).scalars()} == {"mwx-a", "mwx-b"}
    progress = (await db.execute(select(UserReadProgress))).scalars().all()
    assert sorted(row.user_id for row in progress) == sorted([reader.id, other.id])
    assert all(row.logical_chapter_id == ours.id for row in progress)
    assert (await db.scalar(select(Comment.logical_chapter_id))) == ours.id
    claims = (await db.execute(select(ReadingRewardClaim))).scalars().all()
    assert [(claim.user_id, claim.logical_chapter_id) for claim in claims] == [
        (reader.id, ours.id)
    ]
    # Ledger history is append-only even when catalogue identity is folded.
    assert await db.scalar(select(func.count(WalletOperation.id))) == 2


@pytest.mark.asyncio
async def test_a_site_already_mapped_to_the_keeper_keeps_that_page():
    # One site cannot deliver two pages for one work. The keeper's page is the
    # one an administrator has been looking at, so it stands.
    db = await _session()
    keep, drop = await _title(db, "Hero"), await _title(db, "Hero", year=2020)
    db.add_all([
        SourceTitleMapping(title_id=keep.id, source_key="mwx-a",
                           source_title_id="https://a.example/ours", confirmed=True),
        SourceTitleMapping(title_id=drop.id, source_key="mwx-a",
                           source_title_id="https://a.example/theirs", confirmed=True),
        SourceTitleMapping(title_id=drop.id, source_key="mwx-b",
                           source_title_id="https://b.example/theirs", confirmed=True),
    ])
    await db.commit()

    await merge_titles(db, keep.id, drop.id)
    await db.commit()

    mappings = {row.source_key: row.source_title_id for row in (await db.execute(
        select(SourceTitleMapping))).scalars()}
    assert mappings == {"mwx-a": "https://a.example/ours",
                        "mwx-b": "https://b.example/theirs"}


@pytest.mark.asyncio
async def test_one_reader_who_held_both_rows_ends_with_one_of_each():
    db = await _session()
    keep, drop = await _title(db, "Hero"), await _title(db, "Hero", year=2020)
    reader, other = await _user(db, "reader"), await _user(db, "other")
    db.add_all([
        UserFavorite(user_id=reader.id, title_id=keep.id),
        UserFavorite(user_id=reader.id, title_id=drop.id),
        UserFavorite(user_id=other.id, title_id=drop.id),
        UserRating(user_id=reader.id, title_id=keep.id, score=8),
        UserRating(user_id=reader.id, title_id=drop.id, score=2),
        UserRating(user_id=other.id, title_id=drop.id, score=10),
        UserLibrary(user_id=reader.id, title_id=drop.id, status="reading"),
        Review(user_id=reader.id, title_id=keep.id, rating=8, body="kept"),
        Review(user_id=reader.id, title_id=drop.id, rating=2, body="duplicate"),
        Review(user_id=other.id, title_id=drop.id, rating=9, body="moved"),
        Comment(title_id=drop.id, user_id=other.id, text="waiting for more"),
    ])
    await db.commit()

    await merge_titles(db, keep.id, drop.id)
    await db.commit()

    favorites = (await db.execute(select(UserFavorite))).scalars().all()
    assert sorted(row.user_id for row in favorites) == sorted([reader.id, other.id])
    assert all(row.title_id == keep.id for row in favorites)
    ratings = {row.user_id: row.score for row in (await db.execute(
        select(UserRating))).scalars()}
    # The rating the reader gave the row that survives is the one they see.
    assert ratings == {reader.id: 8, other.id: 10}
    reviews = {row.user_id: row.body for row in (await db.execute(select(Review))).scalars()}
    assert reviews == {reader.id: "kept", other.id: "moved"}
    assert (await db.scalar(select(func.count()).select_from(UserLibrary))) == 1
    assert (await db.scalar(select(Comment.title_id))) == keep.id
    # The keeper's public rating is recomputed from what it now holds.
    kept = await db.get(Title, keep.id)
    assert kept.rating == 9.0 and kept.rating_count == 2


@pytest.mark.asyncio
async def test_the_keeper_learns_what_it_did_not_know_and_forgets_nothing():
    db = await _session()
    keep = await _title(db, "Kusuriya no Hitorigoto", description="Maomao works in the palace.")
    drop = await _title(db, "The Apothecary Diaries", year=2017, status="ongoing",
                        description="Another retelling of the same story.",
                        cover_image="/covers/other.jpg", is_adult=True,
                        alt_titles=["Kusuriya"], localized_titles={"en": "The Apothecary Diaries"})
    await db.commit()

    await merge_titles(db, keep.id, drop.id)
    await db.commit()

    kept = await db.get(Title, keep.id)
    # Nothing already recorded is overwritten; only the gaps are filled.
    assert kept.description == "Maomao works in the palace."
    assert kept.year == 2017 and kept.status == "ongoing"
    assert kept.cover_image == "/covers/other.jpg" and kept.is_adult is True
    # Every name the dropped row answered to is kept, so the next source card
    # spelling it that way finds this row instead of starting a third.
    assert set(kept.alt_titles) == {"The Apothecary Diaries", "Kusuriya"}
    assert kept.localized_titles == {"en": "The Apothecary Diaries"}


@pytest.mark.asyncio
async def test_genres_authors_and_relations_are_added_not_duplicated():
    db = await _session()
    keep, drop = await _title(db, "Hero"), await _title(db, "Hero", year=2020)
    shared = Genre(name="Action", slug="action")
    extra = Genre(name="Drama", slug="drama")
    writer, artist = Author(name="Oda"), Author(name="Nakamura")
    db.add_all([shared, extra, writer, artist])
    await db.flush()
    db.add_all([
        TitleGenre(title_id=keep.id, genre_id=shared.id),
        TitleGenre(title_id=drop.id, genre_id=shared.id),
        TitleGenre(title_id=drop.id, genre_id=extra.id),
        TitleAuthor(title_id=keep.id, author_id=writer.id),
        TitleAuthor(title_id=drop.id, author_id=writer.id),
        TitleAuthor(title_id=drop.id, author_id=artist.id),
        TitleRelation(title_id=keep.id, related_mangadex_id="md-x", relation_type="sequel"),
        TitleRelation(title_id=drop.id, related_mangadex_id="md-x", relation_type="sequel"),
        TitleRelation(title_id=drop.id, related_mangadex_id="md-y", relation_type="prequel"),
    ])
    await db.commit()

    await merge_titles(db, keep.id, drop.id)
    await db.commit()

    assert {row.genre_id for row in (await db.execute(
        select(TitleGenre))).scalars()} == {shared.id, extra.id}
    assert {row.author_id for row in (await db.execute(
        select(TitleAuthor))).scalars()} == {writer.id, artist.id}
    relations = (await db.execute(select(TitleRelation))).scalars().all()
    assert {(row.related_mangadex_id, row.relation_type) for row in relations} == {
        ("md-x", "sequel"), ("md-y", "prequel")}
    assert all(row.title_id == keep.id for row in relations)


@pytest.mark.asyncio
async def test_a_work_pointing_at_the_dropped_row_now_points_at_the_keeper():
    # A sequel whose prequel stops existing is the same bug in a new place.
    db = await _session()
    keep, drop = await _title(db, "Hero"), await _title(db, "Hero", year=2020)
    sequel = await _title(db, "Hero: After")
    db.add(TitleRelation(title_id=sequel.id, related_mangadex_id=drop.mangadex_id,
                         relation_type="prequel"))
    db.add(MwxCatalogCandidate(source_key="mwx-a", source_title_id="1", catalog_title="Hero",
                               state="ambiguous", title_id=drop.id))
    keeper_id = keep.mangadex_id
    await db.commit()

    await merge_titles(db, keep.id, drop.id)
    await db.commit()

    assert (await db.scalar(select(TitleRelation.related_mangadex_id).where(
        TitleRelation.title_id == sequel.id))) == keeper_id
    # The queue row that named the dropped id asked exactly the question this
    # merge answers, so it follows the surviving work.
    assert (await db.scalar(select(MwxCatalogCandidate.title_id))) == keep.id


@pytest.mark.asyncio
async def test_a_title_cannot_be_merged_into_itself_or_into_nothing():
    db = await _session()
    keep = await _title(db, "Hero")
    await db.commit()

    with pytest.raises(ValueError):
        await merge_titles(db, keep.id, keep.id)
    with pytest.raises(LookupError):
        await merge_titles(db, keep.id, keep.id + 999)
