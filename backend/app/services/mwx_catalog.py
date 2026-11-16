"""Persistent, rate-bounded MWX catalogue discovery and metadata enrichment."""

import asyncio
import re
import uuid

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.models import MwxCatalogCandidate, MwxCatalogCursor, SourceTitleMapping, Title, TitleGenre
from app.services.authors import link_authors
from app.services.chapter_providers import chapter_provider_registry, is_mwx_provider
from app.services.chapter_providers.base import CatalogMetadataProvider, may_create_titles
from app.services.chapter_providers.mwx import plain
from app.services.genres import resolve_genre_id
from app.services.mwx_metadata import (
    cover_proxy_url,
    enforce_source_age_rating,
    metadata_snapshot,
    upsert_snapshot_artwork,
)
from app.services.title_index import matching_titles, reconcile_name_keys, remember_names
from app.services.title_match import confident_leader, group_key_for, rank_matches
from app.vendor.mwx.engine import EmptyCatalogPage


# Each individual MWX provider already admits at most two simultaneous
# requests. This cap prevents a wide catalogue batch from opening connections
# to every source at once while still keeping slow sources from serializing
# the entire import.
METADATA_FETCH_CONCURRENCY = 12
METADATA_SOURCE_DELAY_SECONDS = 1

# How many queued titles this pass answers for before starting its own work.
# Small on purpose: keeping the keys current is `drain_name_keys_job`'s
# business, and all this pass needs is that the handful of titles written since
# it last ran are findable by the matching below. Two thousand of them is a
# second or two, against a twenty-five minute deadline.
NAME_KEY_BUDGET = 2000


class UnsupportedSource(LookupError):
    """This source can report chapters but cannot describe a whole title.

    Distinct from a fetch that failed, because the verdict is a property of the
    build rather than of the site: retrying it three times and then filing it
    under `failed` buries real failures under rows nothing was ever going to
    import.
    """


def database_text(value: object | None) -> str | None:
    """Drop malformed Unicode code units returned by a third-party parser.

    A few catalogue pages contain isolated UTF-16 surrogates.  PostgreSQL only
    accepts valid UTF-8, and one such title must not abort the entire MWX pass.
    """
    if value is None:
        return None
    return str(value).encode("utf-8", "replace").decode("utf-8")


async def scorable_titles(db, title_ids: list[int], cache: dict[int, Title]) -> list[Title]:
    """The candidate titles with the fields the score reads already loaded.

    A title created earlier in the same pass is not in the batch that was read
    up front, and scoring a subset of the candidates is how a wrong leader wins
    unopposed -- so fetch what is missing instead of dropping it.
    """
    missing = [title_id for title_id in title_ids if title_id not in cache]
    if missing:
        for title in (await db.execute(
            select(Title).where(Title.id.in_(missing))
            .options(selectinload(Title.genres), selectinload(Title.authors))
        )).scalars():
            cache[title.id] = title
    return [cache[title_id] for title_id in title_ids if title_id in cache]


def is_mwx(provider) -> bool:
    return is_mwx_provider(provider) and callable(getattr(provider, "get_catalog", None))


async def discover_mwx_catalog(db, *, pages_per_source=3,
                               source_keys: set[str] | frozenset[str] | None = None) -> dict:
    report = {"discovered": 0, "sources_failed": [], "sources_exhausted": [], "sources_skipped": []}
    for source_key in chapter_provider_registry.keys():
        if source_keys is not None and source_key not in source_keys:
            continue
        provider = chapter_provider_registry.get(source_key)
        if not is_mwx(provider):
            continue
        cursor = await db.get(MwxCatalogCursor, source_key)
        if cursor is None:
            cursor = MwxCatalogCursor(source_key=source_key, next_page=1)
            db.add(cursor)
            await db.flush()
        if cursor.exhausted:
            report["sources_skipped"].append(source_key)
            continue
        try:
            entries = await asyncio.wait_for(
                provider.get_catalog(max_pages=pages_per_source, start_page=cursor.next_page),
                timeout=90,
            )
        except EmptyCatalogPage as exc:
            # Page one returning no cards usually means an obsolete parser or
            # a blocked request. At a progressed cursor it is probably EOF,
            # but require two separate runs so a transient empty response does
            # not permanently truncate a source.
            if cursor.next_page > 1:
                cursor.empty_attempts += 1
                if cursor.empty_attempts >= 2:
                    cursor.exhausted = True
                    report["sources_exhausted"].append(source_key)
                await db.commit()
            if not cursor.exhausted:
                report["sources_failed"].append({"source": source_key, "error": str(exc)})
            continue
        except Exception as exc:
            report["sources_failed"].append({"source": source_key, "error": str(exc)})
            continue
        for entry in entries:
            source_id = database_text(entry.get("link"))
            # The same cleanup the metadata pass applies. A catalogue name that
            # keeps a source's escape sequences ("n          Priden") is what an
            # administrator reads in the ambiguity queue.
            title = plain(database_text(entry.get("title")) or "").strip()
            cover_image = database_text(entry.get("cover"))
            if not source_id or not title:
                continue
            exists = await db.scalar(select(MwxCatalogCandidate.id).where(
                MwxCatalogCandidate.source_key == source_key,
                MwxCatalogCandidate.source_title_id == source_id,
            ))
            if exists is None:
                db.add(MwxCatalogCandidate(source_key=source_key, source_title_id=source_id,
                    catalog_title=title, cover_image=cover_image))
                report["discovered"] += 1
        cursor.next_page += pages_per_source
        cursor.empty_attempts = 0
        await db.commit()
    return report


async def enrich_mwx_metadata(db, *, budget_per_source=200,
                              source_keys: set[str] | frozenset[str] | None = None,
                              source_delay_seconds: float = METADATA_SOURCE_DELAY_SECONDS,
                              per_source_fetch_concurrency: int = 1) -> dict:
    """Enrich a fair, bounded metadata batch from every MWX source."""
    # Everything below matches against the stored keys, so the pass begins by
    # bringing them up to what the name columns currently say.
    #
    # Bounded, because this pass has a deadline and the drain does not. An
    # unbounded drain on a long queue is a livelock: the pass never reaches a
    # candidate, hits its timeout, and five minutes later starts the same drain
    # from the same place. With a budget it does what it can and gets on with
    # the work it exists for; the scheduled drain owns the rest.
    await reconcile_name_keys(db, budget=NAME_KEY_BUDGET)
    pending_source_keys = (await db.execute(
        select(MwxCatalogCandidate.source_key)
        .where(MwxCatalogCandidate.state.in_(("pending", "retry")))
        .distinct()
        .order_by(MwxCatalogCandidate.source_key)
    )).scalars().all()
    enabled_source_keys = []
    for key in pending_source_keys:
        try:
            chapter_provider_registry.get(key)
        except LookupError:
            continue
        enabled_source_keys.append(key)
    pending_source_keys = enabled_source_keys
    if source_keys is not None:
        pending_source_keys = [key for key in pending_source_keys if key in source_keys]
    # Keep a separate bounded queue per source. The waves below draw one item
    # from each queue, so a slow site cannot occupy the whole pass.
    candidates_by_source = []
    for source_key in pending_source_keys:
        rows = (await db.execute(
            select(MwxCatalogCandidate)
            .where(
                MwxCatalogCandidate.source_key == source_key,
                MwxCatalogCandidate.state.in_(("pending", "retry")),
            )
            .order_by(MwxCatalogCandidate.created_at)
            .limit(budget_per_source)
        )).scalars().all()
        # apply_result rolls back whenever a candidate fails, and a rollback
        # expires every ORM row in the shared session -- expire_on_commit=False
        # does not cover it. Later fetch waves must not dereference the original
        # objects (that implicit async load raises MissingGreenlet). The fetch
        # stage only needs these scalars.
        # `catalog_title` is read here for the same reason: the fetch stage
        # offers it as a fallback name, and by then the row it came from may
        # have been expired by another candidate's rollback.
        candidates_by_source.append([
            (row.id, row.source_key, row.source_title_id, row.catalog_title)
            for row in rows
        ])
    report = {"created": 0, "mapped_existing": 0, "ambiguous": 0, "failed": 0,
              "auto_accepted": 0, "skipped": 0, "unmatched": 0,
              "selected": sum(len(rows) for rows in candidates_by_source)}

    async def fetch(candidate):
        candidate_id, source_key, source_title_id, catalog_title = candidate
        try:
            provider = chapter_provider_registry.get(source_key)
            if not isinstance(provider, CatalogMetadataProvider):
                raise UnsupportedSource(
                    f"{source_key} reports chapters but not whole titles"
                )
            found = await provider.catalog_metadata(
                source_title_id, fallback_title=catalog_title
            )
            return (candidate_id, found.snapshot, found.source_title_id,
                    may_create_titles(provider), None)
        except Exception as exc:  # recorded against this candidate below
            return candidate_id, None, None, False, exc

    async def apply_result(candidate_id, snapshot, source_title_id, may_create, fetch_error):
        try:
            candidate = await db.get(MwxCatalogCandidate, candidate_id)
            if candidate is None or candidate.state not in {"pending", "retry"}:
                return
            if fetch_error is not None:
                raise fetch_error
            mapping = await db.scalar(select(SourceTitleMapping).where(
                SourceTitleMapping.source_key == candidate.source_key,
                SourceTitleMapping.source_title_id == source_title_id,
            ))
            if mapping is not None:
                mapped_title = await db.get(Title, mapping.title_id)
                enforce_source_age_rating(mapped_title, snapshot)
                await upsert_snapshot_artwork(
                    db, mapping.title_id, mapping.source_key, snapshot,
                )
                mapping.metadata_snapshot = snapshot
                candidate.state, candidate.title_id, candidate.error = "imported", mapping.title_id, None
                report["mapped_existing"] += 1
                await db.commit()
                return
            known = await title_by_external_id(db, snapshot)
            matches = ({known.id} if known is not None
                       else await matching_titles(db, snapshot))
            if len(matches) > 1:
                # A shared name opens the question; the rest of the metadata
                # usually answers it. Only a candidate that is both convincing
                # and clearly ahead of the others is taken without asking.
                # A cache of its own, thrown away with the candidate. Carrying
                # ORM objects from one candidate to the next is what made a
                # rollback poisonous; `scorable_titles` fetches what it needs,
                # and a question this expensive is asked of two or three titles.
                ranked = rank_matches(snapshot, await scorable_titles(db, sorted(matches), {}))
                leader = confident_leader(ranked)
                if leader is None:
                    candidate.state = "ambiguous"
                    candidate.error = "multiple exact title matches:" + ",".join(map(str, sorted(matches)))
                    # Keep what the decision was made from. Re-fetching a source
                    # page to draw one queue row is a request per row, and the page
                    # may have changed since -- or be gone.
                    candidate.match_ids = [match.title_id for match in ranked] or sorted(matches)
                    candidate.match_scores = [match.as_dict() for match in ranked]
                    candidate.metadata_snapshot = snapshot
                    candidate.group_key = group_key_for(snapshot, candidate.catalog_title)
                    report["ambiguous"] += 1
                    await db.commit()
                    return
                matches = {leader}
                report["auto_accepted"] += 1
            title = await db.get(Title, next(iter(matches))) if matches else None
            if title is None and not may_create:
                # This source describes a work well enough to recognise it among
                # the titles we already have, but not well enough to be the only
                # thing the catalogue ever knows about one. Nothing matched, so
                # there is nothing to attach it to -- and nothing to import.
                #
                # A state of its own rather than "failed": no request went wrong
                # and no attempt is worth spending, and rather than "skipped",
                # which says the source cannot describe titles at all. What is
                # kept is the description, so that the day the title arrives
                # from a source that may create it, this row can be matched
                # again without asking the site a second time.
                candidate.state = "unmatched"
                candidate.error = f"{candidate.source_key} may only map onto titles we already have"
                candidate.metadata_snapshot = snapshot
                candidate.group_key = group_key_for(snapshot, candidate.catalog_title)
                report["unmatched"] += 1
                await db.commit()
                return
            if title is None:
                title = await create_title_from_snapshot(db, snapshot, candidate.source_key)
                # Before the mapping and the genres, so that a candidate this
                # one fails ahead of still cannot see a half-made title: both
                # go back together if it does.
                await remember_names(db, title)
                report["created"] += 1
            else:
                report["mapped_existing"] += 1
            enforce_source_age_rating(title, snapshot)
            await upsert_snapshot_artwork(
                db, title.id, candidate.source_key, snapshot,
            )
            await link_authors(db, title.id, snapshot["authors"], snapshot.get("credits"))
            # A source can expose the same work through more than one catalogue
            # URL. The title already owns this provider, so retain its canonical
            # mapping and mark this duplicate candidate resolved instead of
            # violating uq_title_source and retrying it forever.
            title_mapping = await db.scalar(select(SourceTitleMapping).where(
                SourceTitleMapping.title_id == title.id,
                SourceTitleMapping.source_key == candidate.source_key,
            ))
            if title_mapping is None:
                db.add(SourceTitleMapping(title_id=title.id, source_key=candidate.source_key,
                    source_title_id=source_title_id, confirmed=True, metadata_snapshot=snapshot))
            candidate.state, candidate.title_id, candidate.error = "imported", title.id, None
            for name in snapshot["genres"]:
                genre_id = await resolve_genre_id(db, name)
                if genre_id is None:
                    continue
                exists = await db.scalar(select(TitleGenre).where(
                    TitleGenre.title_id == title.id, TitleGenre.genre_id == genre_id))
                if exists is None:
                    db.add(TitleGenre(title_id=title.id, genre_id=genre_id))
            await db.commit()
        except UnsupportedSource as exc:
            # Not a failure and not worth three attempts: the answer will be
            # the same next pass and the pass after that. Nothing was written
            # before this point, so there is nothing to roll back either.
            skipped = await db.get(MwxCatalogCandidate, candidate_id)
            skipped.state, skipped.error = "skipped", str(exc)[:1000]
            report["skipped"] += 1
            await db.commit()
        except Exception as exc:
            await db.rollback()
            # Nothing to repair. Nothing is carried from one candidate to the
            # next any more: the match is read from the database each time, so
            # what this rollback undid -- including a title it had created and
            # the names it had recorded for it -- is simply not there to be
            # found when the next candidate asks.
            retry = await db.get(MwxCatalogCandidate, candidate_id)
            retry.attempts += 1
            retry.state = "retry" if retry.attempts < 3 else "failed"
            retry.error = str(exc)[:1000]
            report["failed"] += 1
            await db.commit()

    # Each wave contains at most one title from a source. Different sites may
    # progress together, while one site receives sequential requests with a
    # short pause instead of a burst of up to twelve detail-page fetches.
    per_source_fetch_concurrency = max(1, per_source_fetch_concurrency)
    max_source_batch = max((len(rows) for rows in candidates_by_source), default=0)
    for index in range(0, max_source_batch, per_source_fetch_concurrency):
        wave = [candidate for rows in candidates_by_source
                for candidate in rows[index:index + per_source_fetch_concurrency]]
        for offset in range(0, len(wave), METADATA_FETCH_CONCURRENCY):
            batch = wave[offset:offset + METADATA_FETCH_CONCURRENCY]
            fetched = await asyncio.gather(*(fetch(candidate) for candidate in batch))
            for result in fetched:
                await apply_result(*result)
        if index + per_source_fetch_concurrency < max_source_batch and source_delay_seconds > 0:
            await asyncio.sleep(source_delay_seconds)
    return report


async def title_by_external_id(db, snapshot: dict) -> Title | None:
    """The catalogue row this snapshot already names outright, if there is one.

    Only a source whose own identifier is what `titles.mangadex_id` holds fills
    `external_title_id`, and when it does it beats matching by name: a title
    `sync_manga` imported carries that id in the column but has no
    `source_title_mappings` row to be found by, so a candidate for it would
    otherwise be decided by its name -- or by nothing, and imported twice.
    """
    external_id = snapshot.get("external_title_id")
    if not external_id:
        return None
    return await db.scalar(select(Title).where(Title.mangadex_id == external_id))


async def create_title_from_snapshot(db, snapshot: dict, source_key: str) -> Title:
    """A new catalogue row for a work nothing in the catalogue matched.

    The cover is rewritten to our own proxy path only after the flush, because
    the path is built from the id the flush hands out -- and only for an MWX
    source, because that path is `/api/mwx/covers/{id}`, which looks the title
    up among its `mwx-%` mappings alone and answers 404 for anything else. A
    404 nginx holds for ten minutes, so pointing a MangaDex or nyora title at
    it would not be a cosmetic mistake but a title with no cover at all.
    """
    external_id = snapshot.get("external_title_id")
    if external_id and await title_by_external_id(db, snapshot) is not None:
        # Reachable only if something created it between the caller's lookup
        # and this flush. Named rather than left to the unique index, because
        # an IntegrityError here poisons the whole transaction, including the
        # candidate row the caller was about to mark.
        raise ValueError(f"Тайтл с идентификатором {external_id} уже существует")
    language = snapshot["language"]
    title = Title(
        mangadex_id=external_id or "local:" + str(uuid.uuid4()), title=snapshot["title"],
        localized_titles=snapshot.get("localized_titles") or {language: snapshot["localized_title"]},
        alt_titles=snapshot["alt_titles"], description=snapshot["description"],
        cover_image=snapshot["cover_image"], status=snapshot["status"],
        content_rating=snapshot.get("content_rating", "safe"),
        is_adult=snapshot["is_adult"],
        available_chapter_languages=snapshot.get("languages") or [language],
        type=snapshot.get("type"), year=snapshot.get("year"),
        chapter_count_hint=snapshot.get("chapter_count_hint"),
    )
    db.add(title)
    await db.flush()
    if snapshot["cover_image"] and source_key.startswith("mwx-"):
        title.cover_image = cover_proxy_url(title.id)
        await upsert_snapshot_artwork(db, title.id, source_key, snapshot)
    from app.services.content_moderation import apply_automatic_moderation
    apply_automatic_moderation(
        title, genre_names=snapshot.get("genres", []), source_snapshots=[snapshot],
    )
    return title


async def sync_mwx_catalog(db, *, pages_per_source=3, metadata_budget_per_source=200) -> dict:
    return {
        "discovery": await discover_mwx_catalog(db, pages_per_source=pages_per_source),
        "metadata": await enrich_mwx_metadata(db, budget_per_source=metadata_budget_per_source),
    }


def _remember_searched_title(title: Title, value: str | None, language: str) -> None:
    """Keep the human-visible name that led to an explicit import."""
    names = [part.strip() for part in re.split(r"\s*[|]\s*|\s+[/]\s+", value or "") if part.strip()]
    if not names:
        return
    title.alt_titles = list(dict.fromkeys([*(title.alt_titles or []), *names]))
    localized = dict(title.localized_titles or {})
    # MWX's result-list name can be more useful than its detail endpoint name
    # (MangaLib is one such source). Do not overwrite an existing translation.
    localized.setdefault(language, names[0])
    title.localized_titles = localized


async def import_mwx_title(
    db, *, source_key: str, source_title_id: str, searched_title: str | None = None,
    force_create: bool = False,
) -> Title:
    """Import one explicitly selected search result, with normal deduplication."""
    provider = chapter_provider_registry.get(source_key)
    if not is_mwx(provider):
        raise LookupError("Источник не является MWX-провайдером")
    existing = await db.scalar(select(SourceTitleMapping).where(
        SourceTitleMapping.source_key == source_key,
        SourceTitleMapping.source_title_id == source_title_id,
    ))
    if existing is not None:
        title = await db.get(Title, existing.title_id)
        await db.refresh(title, attribute_names=["genres"])
        enforce_source_age_rating(title, {
            "content_rating": (
                "explicit" if getattr(provider, "parser", "") == "hentai2read"
                else "mature" if bool(getattr(provider, "spec", {}).get("adult", False))
                else "safe"
            ),
            "is_adult": bool(getattr(provider, "spec", {}).get("adult", False)),
        })
        _remember_searched_title(title, searched_title, provider.language)
        from app.services.content_moderation import apply_automatic_moderation
        apply_automatic_moderation(title)
        await remember_names(db, title)
        await db.commit()
        return title

    # The lookup above checked a pooled connection out and opened a read
    # transaction; below is somebody else's website, under forty-five seconds.
    # Holding one of the thirty request-pool slots for that is the defect
    # 64ef240 took out of the two reader routes, arriving here through the
    # import button instead. Rollback rather than commit: the lookup wrote
    # nothing of its own, and the administrator's caller
    # (api/admin.py:_apply_resolution) has an uncommitted match_ids = None
    # pending here -- committing it would erase the collision list its queue
    # row is drawn from on an import that then fails. The write below opens
    # its own transaction and is as atomic as it was.
    await db.rollback()
    metadata = await provider.get_metadata(source_title_id, include_chapters=False)
    snapshot = metadata_snapshot(provider, metadata)
    # The same rules the catalogue pass uses, so a title an administrator
    # imports by hand lands on the card the automatic pass would have chosen.
    # Two indexed lookups, because this runs inside a request that `search.py`
    # gives forty-five seconds and reading the catalogue took longer than that.
    known = await title_by_external_id(db, snapshot)
    matches = ({known.id} if known is not None
               else await matching_titles(db, snapshot))
    if len(matches) > 1:
        # Only the titles actually in question carry their genres here. This
        # runs inside a request under a deadline, and eager-loading the
        # catalogue's genres to rank two rows is the rest of that deadline.
        leader = confident_leader(rank_matches(
            snapshot, await scorable_titles(db, sorted(matches), {})))
        if leader is None:
            if not force_create:
                raise ValueError("Найдено несколько тайтлов с таким названием; требуется ручное объединение")
        else:
            matches = {leader}
    title = None if force_create else (await db.get(Title, next(iter(matches))) if matches else None)
    if title is None:
        title = await create_title_from_snapshot(db, snapshot, source_key)
    enforce_source_age_rating(title, snapshot)
    _remember_searched_title(title, searched_title, provider.language)
    mapping = await db.scalar(select(SourceTitleMapping).where(
        SourceTitleMapping.title_id == title.id,
        SourceTitleMapping.source_key == source_key,
    ))
    if mapping is None:
        mapping = SourceTitleMapping(title_id=title.id, source_key=source_key)
        db.add(mapping)
    mapping.source_title_id = metadata["link"]
    mapping.confirmed = True
    mapping.metadata_snapshot = snapshot
    await upsert_snapshot_artwork(db, title.id, source_key, snapshot)
    from app.services.content_moderation import apply_automatic_moderation
    apply_automatic_moderation(
        title, genre_names=snapshot.get("genres", []), source_snapshots=[snapshot],
    )
    await link_authors(db, title.id, snapshot["authors"], snapshot.get("credits"))
    for name in snapshot["genres"]:
        genre_id = await resolve_genre_id(db, name)
        if genre_id is None:
            continue
        exists = await db.scalar(select(TitleGenre).where(
            TitleGenre.title_id == title.id, TitleGenre.genre_id == genre_id,
        ))
        if exists is None:
            db.add(TitleGenre(title_id=title.id, genre_id=genre_id))
    # `_remember_searched_title` has just written names the search result gave,
    # which is the point of the two lines above it -- and the next import from
    # this page should find the title by them rather than create it again.
    await remember_names(db, title)
    await db.commit()
    return title
