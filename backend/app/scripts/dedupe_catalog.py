"""Merge catalogue rows that are two copies of one work. Reports; merges on request.

The ambiguity queue keeps asking the same question because the answer is wrong
on both sides: when one manga occupies two `titles` rows, every source that
carries it collides with both, forever. Merging the pair ends the collision for
every site at once.

A merge cannot be undone, so this script prints what it would do and changes
nothing unless it is asked to:

    docker compose exec -T backend python -m app.scripts.dedupe_catalog
    docker compose exec -T backend python -m app.scripts.dedupe_catalog --apply

Two rows are treated as the same work only when their names normalise to the
same string AND either they share an author or their descriptions are the same
text. A shared name on its own is exactly the evidence that was never enough --
it is what put the pair in the queue in the first place.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict

from sqlalchemy import func, select, update
from app.services.rating_aggregate import rebuild_title_rating
from sqlalchemy.orm import selectinload

from app.database.session import async_session
from app.models.models import (
    Chapter, Comment, LogicalChapter, MwxCatalogCandidate, Review, SourceRelease, SourceTitleMapping,
    Title, TitleAuthor, TitleGenre, TitleRelation, UserFavorite, UserLibrary, UserRating,
    UserReadProgress,
)
from app.services.authors import author_keys
from app.services.title_match import description_overlap, normalized_name

# Two summaries this alike are the same text reprinted, not two works with
# similar plots: pairs known to be different overlap by 0.15 at the ninth
# decile. The bar for a destructive change sits far above that.
SAME_DESCRIPTION = 0.60

# A name shared by this many rows is a name, not a duplicate: "Oneshot",
# "Untitled" and a few parser accidents each collect dozens of unrelated works.
MAX_GROUP = 5


def evidence_for(left: Title, right: Title) -> str | None:
    """Why these two rows are one work, or None if nothing says they are."""
    if author_keys(author.name for author in left.authors) & author_keys(
            author.name for author in right.authors):
        return "общий автор"
    overlap = description_overlap(left.description, right.description)
    if overlap >= SAME_DESCRIPTION:
        return f"описание совпадает на {overlap:.2f}"
    return None


async def _weights(db, title_ids: set[int]) -> dict[int, tuple[int, int]]:
    """How much each row is worth keeping: chapters first, then sources."""
    chapters = dict((await db.execute(
        select(LogicalChapter.title_id, func.count())
        .where(LogicalChapter.title_id.in_(title_ids)).group_by(LogicalChapter.title_id)
    )).all())
    sources = dict((await db.execute(
        select(SourceTitleMapping.title_id, func.count())
        .where(SourceTitleMapping.title_id.in_(title_ids)).group_by(SourceTitleMapping.title_id)
    )).all())
    return {title_id: (chapters.get(title_id, 0), sources.get(title_id, 0)) for title_id in title_ids}


async def find_duplicates(db) -> list[dict]:
    titles = (await db.execute(
        select(Title).options(selectinload(Title.authors))
    )).scalars().all()
    by_name: dict[str, list[Title]] = defaultdict(list)
    for title in titles:
        key = normalized_name(title.title or "")
        if key:
            by_name[key].append(title)

    contested = {title.id for group in by_name.values() if 1 < len(group) <= MAX_GROUP
                 for title in group}
    weights = await _weights(db, contested) if contested else {}
    plans = []
    for group in by_name.values():
        if not 1 < len(group) <= MAX_GROUP:
            continue
        # Keep the row readers already have the most of; the rest join it.
        ordered = sorted(group, key=lambda title: (weights.get(title.id, (0, 0)), -title.id), reverse=True)
        winner, rest = ordered[0], ordered[1:]
        losers = [(loser, reason) for loser in rest if (reason := evidence_for(winner, loser))]
        if losers:
            plans.append({"winner": winner, "losers": losers, "weights": weights})
    return plans


async def merge_title(db, winner: Title, loser: Title) -> None:
    """Move everything that points at `loser` onto `winner`, then delete it.

    Every unique constraint in the way is resolved the same way: the row the
    winner already has is the one that survives. That loses a duplicate
    bookmark, never a reader's only one.
    """
    winner_chapters = {chapter.chapter_number: chapter.id for chapter in (await db.execute(
        select(LogicalChapter).where(LogicalChapter.title_id == winner.id))).scalars()}
    loser_chapters = (await db.execute(
        select(LogicalChapter).where(LogicalChapter.title_id == loser.id))).scalars().all()
    for chapter in loser_chapters:
        twin = winner_chapters.get(chapter.chapter_number)
        if twin is None:
            chapter.title_id = winner.id
            winner_chapters[chapter.chapter_number] = chapter.id
            continue
        taken = {(row.source_key, row.source_chapter_id) for row in (await db.execute(
            select(SourceRelease).where(SourceRelease.logical_chapter_id == twin))).scalars()}
        for release in (await db.execute(
            select(SourceRelease).where(SourceRelease.logical_chapter_id == chapter.id)
        )).scalars().all():
            if (release.source_key, release.source_chapter_id) in taken:
                await db.delete(release)
            else:
                release.logical_chapter_id = twin
                taken.add((release.source_key, release.source_chapter_id))
        read = set((await db.execute(
            select(UserReadProgress.user_id).where(UserReadProgress.logical_chapter_id == twin)
        )).scalars())
        for progress in (await db.execute(
            select(UserReadProgress).where(UserReadProgress.logical_chapter_id == chapter.id)
        )).scalars().all():
            if progress.user_id in read:
                await db.delete(progress)
            else:
                progress.logical_chapter_id = twin
        await db.execute(update(Comment).where(Comment.logical_chapter_id == chapter.id)
                         .values(logical_chapter_id=twin))
        await db.execute(update(Chapter).where(Chapter.logical_chapter_id == chapter.id)
                         .values(logical_chapter_id=twin))
        await db.flush()
        await db.delete(chapter)
    await db.flush()

    # The legacy MangaDex mirror carries a globally unique id, so it can move
    # wholesale.
    await db.execute(update(Chapter).where(Chapter.title_id == loser.id).values(title_id=winner.id))

    taken_sources = set((await db.execute(
        select(SourceTitleMapping.source_key).where(SourceTitleMapping.title_id == winner.id)
    )).scalars())
    for mapping in (await db.execute(
        select(SourceTitleMapping).where(SourceTitleMapping.title_id == loser.id))).scalars().all():
        if mapping.source_key in taken_sources:
            await db.delete(mapping)
        else:
            mapping.title_id = winner.id
            taken_sources.add(mapping.source_key)

    # Everything else the loser owns, each with the key that must stay unique.
    for model, keep_key in (
        (TitleGenre, lambda row: row.genre_id),
        (TitleAuthor, lambda row: row.author_id),
        (TitleRelation, lambda row: (row.related_mangadex_id, row.relation_type)),
        (UserLibrary, lambda row: row.user_id),
        (UserFavorite, lambda row: row.user_id),
        (UserRating, lambda row: row.user_id),
        (Review, lambda row: row.user_id),
    ):
        existing = {keep_key(row) for row in (await db.execute(
            select(model).where(model.title_id == winner.id))).scalars()}
        for row in (await db.execute(select(model).where(model.title_id == loser.id))).scalars().all():
            if keep_key(row) in existing:
                await db.delete(row)
            else:
                row.title_id = winner.id
                existing.add(keep_key(row))
        await db.flush()

    await db.execute(update(Comment).where(Comment.title_id == loser.id).values(title_id=winner.id))
    await db.execute(update(MwxCatalogCandidate).where(MwxCatalogCandidate.title_id == loser.id)
                     .values(title_id=winner.id))

    # Keep what only the losing row knew.
    winner.alt_titles = list(dict.fromkeys([
        *(winner.alt_titles or []), loser.title, *(loser.alt_titles or [])]))
    localized = dict(winner.localized_titles or {})
    for language, name in (loser.localized_titles or {}).items():
        localized.setdefault(language, name)
    winner.localized_titles = localized
    winner.available_chapter_languages = list(dict.fromkeys([
        *(winner.available_chapter_languages or []), *(loser.available_chapter_languages or [])]))
    for field in ("description", "cover_image", "status", "type", "year"):
        if not getattr(winner, field) and getattr(loser, field):
            setattr(winner, field, getattr(loser, field))
    # A merge must never make a title less restricted than one of its halves.
    from app.services.content_rating import most_restrictive
    overrides = [
        value for value in (
            getattr(winner, "content_rating_override", None),
            getattr(loser, "content_rating_override", None),
        ) if value
    ]
    winner.content_rating_override = most_restrictive(*overrides) if overrides else None
    winner.content_rating = (
        winner.content_rating_override
        or most_restrictive(winner.content_rating, loser.content_rating)
    )
    winner.is_adult = winner.content_rating in {"suggestive", "explicit"}

    await db.flush()
    await db.delete(loser)
    await db.flush()
    if not winner.rating_seed_count and loser.rating_seed_count:
        winner.rating_seed = loser.rating_seed
        winner.rating_seed_count = loser.rating_seed_count
        winner.rating_seed_source = loser.rating_seed_source
        winner.rating_seed_source_url = loser.rating_seed_source_url
        winner.rating_seed_checked_at = loser.rating_seed_checked_at
    await rebuild_title_rating(db, winner)


async def run(apply: bool, show: int) -> None:
    async with async_session() as db:
        plans = await find_duplicates(db)
        pairs = sum(len(plan["losers"]) for plan in plans)
        print(f"Duplicate works: {len(plans)}; rows to merge away: {pairs}.")
        for plan in plans[:show]:
            winner = plan["winner"]
            chapters, sources = plan["weights"].get(winner.id, (0, 0))
            print(f'  keep #{winner.id} "{winner.title}" ({chapters} глав, {sources} источников)')
            for loser, reason in plan["losers"]:
                loser_chapters, loser_sources = plan["weights"].get(loser.id, (0, 0))
                print(f'    merge #{loser.id} ({loser_chapters} глав, {loser_sources} источников) -- {reason}')
        if len(plans) > show:
            print(f"  ... and {len(plans) - show} more; pass --show to see them.")
        if not apply:
            print("Nothing was changed. Re-run with --apply to merge.")
            return
        merged = 0
        for plan in plans:
            winner = plan["winner"]
            for loser, _ in plan["losers"]:
                try:
                    await merge_title(db, winner, loser)
                    await db.commit()
                    merged += 1
                except Exception as exc:
                    await db.rollback()
                    print(f"  failed to merge #{loser.id} into #{winner.id}: {exc}")
        print(f"Merged {merged} rows away.")
        print("Re-run app.scripts.backfill_ambiguous_matches so the queue forgets the ids that are gone.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="perform the merges instead of reporting them")
    parser.add_argument("--show", type=int, default=25, help="how many groups to print")
    options = parser.parse_args()
    asyncio.run(run(options.apply, options.show))
