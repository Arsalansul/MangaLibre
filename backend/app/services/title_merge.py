"""Folding one catalogue row into another when they turned out to be one work.

Two rows for the same manga is the ordinary end state of importing from
seventeen sites: one of them spells the name the way MangaDex does, another the
way the scanlator did, and neither knew about the other. The ambiguity queue is
mostly made of their consequences -- a source card that matches both of them
has no right answer to give, because the question itself is wrong.

Merging is not deleting. Everything attached to the row being dropped is worth
keeping: chapters readers are part way through, the mapping that tells a source
where to fetch from, favourites, ratings, comments. So every reference moves
first and the row is deleted last, and where the keeper already has its own
version of something -- chapter 12, a mapping for the same site, the same
reader's rating -- the keeper's wins and the duplicate is dropped rather than
forced in. It runs inside the caller's transaction: a half-merged title is a
worse object than either of the two it came from.
"""
from __future__ import annotations

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    Chapter, Comment, LogicalChapter, MwxCatalogCandidate, Review, SourceRelease,
    SourceTitleMapping, Title, TitleAuthor, TitleGenre, TitleRelation, UserFavorite,
    ReadingRewardClaim, UserLibrary, UserRating, UserReadProgress,
)
from app.services.rating_aggregate import rebuild_title_rating


async def _fold_chapters(db: AsyncSession, keep: Title, drop: Title) -> int:
    """Move the dropped title's chapters over, merging the numbers that collide.

    Chapter 12 exists once per work, so where both rows have one the releases,
    the reading progress and the discussion move onto the keeper's and the
    duplicate chapter goes. A reader who had read both keeps one row, because
    reading it twice is not a thing that happened.
    """
    theirs = (await db.execute(select(LogicalChapter).where(
        LogicalChapter.title_id == drop.id))).scalars().all()
    if not theirs:
        return 0
    mine = (await db.execute(select(LogicalChapter).where(
        LogicalChapter.title_id == keep.id))).scalars().all()
    ours = {row.chapter_number: row.id for row in mine}
    # Which volume a chapter belongs to is filled in by whichever source knew
    # it, so a keeper that never learned it takes the answer the other row had.
    ours_volume = {row.chapter_number: row.volume_number for row in mine}
    folded = 0
    for chapter in theirs:
        target = ours.get(chapter.chapter_number)
        if target is None:
            chapter.title_id = keep.id
            ours[chapter.chapter_number] = chapter.id
            ours_volume[chapter.chapter_number] = chapter.volume_number
            continue
        if not ours_volume.get(chapter.chapter_number) and chapter.volume_number:
            await db.execute(update(LogicalChapter).where(LogicalChapter.id == target)
                             .values(volume_number=chapter.volume_number))
        await db.execute(update(SourceRelease)
                         .where(SourceRelease.logical_chapter_id == chapter.id)
                         .values(logical_chapter_id=target))
        await db.execute(update(Chapter)
                         .where(Chapter.logical_chapter_id == chapter.id)
                         .values(logical_chapter_id=target))
        await db.execute(update(Comment)
                         .where(Comment.logical_chapter_id == chapter.id)
                         .values(logical_chapter_id=target))
        already = set((await db.execute(select(UserReadProgress.user_id).where(
            UserReadProgress.logical_chapter_id == target))).scalars())
        await db.execute(delete(UserReadProgress).where(
            UserReadProgress.logical_chapter_id == chapter.id,
            UserReadProgress.user_id.in_(already or {0})))
        await db.execute(update(UserReadProgress)
                         .where(UserReadProgress.logical_chapter_id == chapter.id)
                         .values(logical_chapter_id=target))
        # Claims outlive catalogue deduplication. Where the reader completed
        # both formerly separate chapters, keep the target claim and its ledger
        # history; otherwise repoint the claim before the duplicate chapter is
        # deleted so it cannot be earned again under the keeper.
        rewarded = set((await db.execute(select(ReadingRewardClaim.user_id).where(
            ReadingRewardClaim.logical_chapter_id == target))).scalars())
        await db.execute(delete(ReadingRewardClaim).where(
            ReadingRewardClaim.logical_chapter_id == chapter.id,
            ReadingRewardClaim.user_id.in_(rewarded or {0})))
        await db.execute(update(ReadingRewardClaim)
                         .where(ReadingRewardClaim.logical_chapter_id == chapter.id)
                         .values(logical_chapter_id=target))
        await db.delete(chapter)
        folded += 1
    await db.flush()
    return folded


async def _move_per_user_rows(db: AsyncSession, model, keep_id: int, drop_id: int) -> None:
    """Hand over a reader's own rows, keeping the one they already had.

    A favourite, a rating, a library entry and a review are one per reader per
    work. If the same reader held both rows, the keeper's is the one that
    survives: it is the row the site has been showing them.
    """
    already = set((await db.execute(select(model.user_id).where(
        model.title_id == keep_id))).scalars())
    await db.execute(delete(model).where(
        model.title_id == drop_id, model.user_id.in_(already or {0})))
    await db.execute(update(model).where(model.title_id == drop_id).values(title_id=keep_id))


async def _move_links(db: AsyncSession, model, column, keep_id: int, drop_id: int) -> None:
    """Attach the dropped title's genres or authors that the keeper lacks."""
    already = set((await db.execute(select(column).where(
        model.title_id == keep_id))).scalars())
    await db.execute(delete(model).where(
        model.title_id == drop_id, column.in_(already or {0})))
    await db.execute(update(model).where(model.title_id == drop_id).values(title_id=keep_id))


def _absorb_metadata(keep: Title, drop: Title) -> None:
    """Fill in what the keeper does not know from what the other row knew.

    Nothing already recorded is overwritten. The keeper is the row an
    administrator chose to keep, and a merge is not the moment to silently
    replace its summary or its cover with a second site's version of them.
    """
    for field in ("description", "cover_image", "status", "type", "year", "chapter_count_hint"):
        if not getattr(keep, field) and getattr(drop, field):
            setattr(keep, field, getattr(drop, field))
    from app.services.content_rating import most_restrictive
    keep_rating = most_restrictive(
        keep.content_rating, "suggestive" if keep.is_adult else "safe"
    )
    drop_rating = most_restrictive(
        drop.content_rating, "suggestive" if drop.is_adult else "safe"
    )
    overrides = [
        value for value in (
            getattr(keep, "content_rating_override", None),
            getattr(drop, "content_rating_override", None),
        ) if value
    ]
    keep.content_rating_override = (
        most_restrictive(*overrides) if overrides else None
    )
    keep.content_rating = (
        keep.content_rating_override or most_restrictive(keep_rating, drop_rating)
    )
    keep.is_adult = keep.content_rating in {"suggestive", "explicit"}
    from app.services.content_moderation import BLOCKED, QUARANTINED
    if BLOCKED in {keep.moderation_status, drop.moderation_status}:
        keep.moderation_status = BLOCKED
        keep.moderation_reason = keep.moderation_reason or drop.moderation_reason
        keep.moderation_override = keep.moderation_override or drop.moderation_override
    elif QUARANTINED in {keep.moderation_status, drop.moderation_status}:
        keep.moderation_status = QUARANTINED
        keep.moderation_reason = keep.moderation_reason or drop.moderation_reason
        keep.moderation_evidence = [
            *(keep.moderation_evidence or []), *(drop.moderation_evidence or []),
        ][:20]
    # Names are the reason the two rows were ever told apart, so every one of
    # them is kept: the next source card that arrives spelling it the other way
    # must find this row rather than start a third.
    names = list(keep.alt_titles or [])
    for name in [drop.title, *(drop.alt_titles or [])]:
        if name and name not in names and name != keep.title:
            names.append(name)
    keep.alt_titles = names
    keep.localized_titles = {**(drop.localized_titles or {}), **(keep.localized_titles or {})}
    languages = list(keep.available_chapter_languages or [])
    languages += [code for code in (drop.available_chapter_languages or []) if code not in languages]
    keep.available_chapter_languages = languages
    keep.chapter_counts_by_language = {**(drop.chapter_counts_by_language or {}),
                                       **(keep.chapter_counts_by_language or {})}


async def merge_titles(db: AsyncSession, keep_id: int, drop_id: int) -> dict:
    """Make `drop_id` into `keep_id` and delete it. Caller commits."""
    if keep_id == drop_id:
        raise ValueError("Нельзя объединить тайтл с самим собой")
    keep, drop = await db.get(Title, keep_id), await db.get(Title, drop_id)
    if keep is None or drop is None:
        raise LookupError("Тайтл не найден")

    report = {"kept": keep_id, "dropped": drop_id,
              "chapters_folded": await _fold_chapters(db, keep, drop)}
    await db.execute(update(Chapter).where(Chapter.title_id == drop.id).values(title_id=keep.id))

    # A site cannot deliver two different pages for one work, so where both rows
    # are mapped to the same site the keeper's page is the one that stands.
    mapped = set((await db.execute(select(SourceTitleMapping.source_key).where(
        SourceTitleMapping.title_id == keep.id))).scalars())
    await db.execute(delete(SourceTitleMapping).where(
        SourceTitleMapping.title_id == drop.id,
        SourceTitleMapping.source_key.in_(mapped or {""})))
    await db.execute(update(SourceTitleMapping)
                     .where(SourceTitleMapping.title_id == drop.id).values(title_id=keep.id))

    await _move_links(db, TitleGenre, TitleGenre.genre_id, keep.id, drop.id)
    await _move_links(db, TitleAuthor, TitleAuthor.author_id, keep.id, drop.id)
    # A favourite, a rating, a library entry and a review are one per reader per
    # work; a comment is not.
    for model in (UserFavorite, UserRating, UserLibrary, Review):
        await _move_per_user_rows(db, model, keep.id, drop.id)
    await db.execute(update(Comment).where(Comment.title_id == drop.id).values(title_id=keep.id))

    # A relation is the pair (what it points at, what kind of relation it is),
    # so only a duplicate of both is dropped.
    related = set((await db.execute(select(
        TitleRelation.related_mangadex_id, TitleRelation.relation_type,
    ).where(TitleRelation.title_id == keep.id))).all())
    for row in (await db.execute(select(TitleRelation).where(
            TitleRelation.title_id == drop.id))).scalars().all():
        if (row.related_mangadex_id, row.relation_type) in related:
            await db.delete(row)
        else:
            row.title_id = keep.id
    await db.flush()
    # Other works pointed at this one by its MangaDex id, which is about to stop
    # existing. A sequel that loses its prequel is the same bug in a new place.
    await db.execute(update(TitleRelation)
                     .where(TitleRelation.related_mangadex_id == drop.mangadex_id)
                     .values(related_mangadex_id=keep.mangadex_id))
    # The queue rows that named the dropped id are exactly the question this
    # merge answers; they keep pointing at the surviving work.
    await db.execute(update(MwxCatalogCandidate)
                     .where(MwxCatalogCandidate.title_id == drop.id).values(title_id=keep.id))

    _absorb_metadata(keep, drop)
    # Deleted as a row rather than as an object: the ORM would cascade into
    # chapters, comments and ratings, and those have just been handed to the
    # keeper. If anything still points here the database says so and the whole
    # merge is rolled back, which is the failure worth having.
    await db.execute(delete(Title).where(Title.id == drop.id))
    db.expunge(drop)
    await db.flush()

    if not keep.rating_seed_count and drop.rating_seed_count:
        keep.rating_seed = drop.rating_seed
        keep.rating_seed_count = drop.rating_seed_count
        keep.rating_seed_source = drop.rating_seed_source
        keep.rating_seed_source_url = drop.rating_seed_source_url
        keep.rating_seed_checked_at = drop.rating_seed_checked_at
    await rebuild_title_rating(db, keep)
    await db.flush()
    return report
