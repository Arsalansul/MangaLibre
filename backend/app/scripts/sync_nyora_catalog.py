"""Map the local catalogue onto the Nyora sources and pull their chapters.

Searching every source once per local title would be tens of thousands of
requests against someone else's site, so the walk goes the other way: read a
bounded slice of each source's own listing and match those names against the
catalogue locally. Only unambiguous one-to-one name matches are stored, which
keeps a wrong mapping -- a source silently serving a different manga under a
similar name -- out of the database at the cost of some coverage.

Usage: python -m app.scripts.sync_nyora_catalog [--pages N] [--delay SECONDS]
       [--source KEY ...] [--dry-run]

Do not run this against the production catalogue as it stands. Two reasons,
both of which have to be fixed before it is safe again:

`select(Title)` below loads every title as a full ORM object to build its own
name index. That was written when the catalogue was small. It is 166k titles
now, which measured at roughly 1.2 GB of resident memory, and the same
measurement put the ceiling somewhere near 262k before the process is killed
outright. `app.services.title_index.load_name_index` exists precisely because
of this and reads only the columns a name index needs.

And it writes `SourceTitleMapping(confirmed=True)` on a single exact name
match of its own making. The catalogue's own matching -- `matching_titles`,
the stored name keys, the candidate list for anything ambiguous -- was built
to keep exactly that decision out of a script's hands, and this one predates
it and goes around it. A wrong mapping written confirmed is not reviewed by
anything afterwards.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
from collections import Counter

from sqlalchemy import select

from app.database.session import async_session
from app.core.config import get_settings
from app.models.models import SourceTitleMapping, Title
from app.services.chapter_providers import chapter_provider_registry
from app.services.chapter_providers.base import SourceTitleCandidate
from app.services.chapter_providers.nyora import NyoraChapterProvider
from app.services.sync_service import SyncService

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)
settings = get_settings()


def normalize_title(value: str) -> str:
    return re.sub(r"\s+", " ", value.casefold()).strip()


def title_names(title: Title) -> set[str]:
    names = {title.title}
    if isinstance(title.localized_titles, dict):
        names.update(value for value in title.localized_titles.values() if isinstance(value, str))
    if isinstance(title.alt_titles, list):
        names.update(value for value in title.alt_titles if isinstance(value, str))
    return {normalize_title(name) for name in names if normalize_title(name)}


async def collect_listing(
    provider: NyoraChapterProvider, pages: int, delay: float
) -> list[SourceTitleCandidate]:
    """Read up to `pages` listing pages, stopping as soon as one adds nothing.

    A parser that ignores paging answers every page with the same entries, and
    one that runs out returns none, so both end the walk rather than spending
    the whole page budget on duplicates.
    """
    seen: set[str] = set()
    entries: list[SourceTitleCandidate] = []
    for page in range(1, pages + 1):
        try:
            candidates = await provider.list_popular(page=page)
        except Exception:
            logger.warning("%s: listing page %s failed, stopping", provider.key, page, exc_info=True)
            break
        fresh = [entry for entry in candidates if entry.source_id not in seen]
        if not fresh:
            break
        seen.update(entry.source_id for entry in fresh)
        entries.extend(fresh)
        if delay:
            await asyncio.sleep(delay)
    return entries


async def map_source(
    provider: NyoraChapterProvider, args: argparse.Namespace
) -> list[dict]:
    """Decide what this source's listing maps onto, and act on it.

    Returns one record per listing entry -- including the ones it rejects,
    which is the point. What the run wrote is already in the log; what it
    declined to write, and on what evidence, was nowhere until now, and that
    is the half a person has to read to judge whether the matching is any
    good.
    """
    entries = await collect_listing(provider, args.pages, args.delay)
    logger.info("%s: listed %s entries", provider.key, len(entries))
    if not entries:
        return []

    decisions: list[dict] = []
    async with async_session() as db:
        titles = (await db.execute(select(Title))).scalars().all()
        local_by_name: dict[str, set[int]] = {}
        for title in titles:
            for name in title_names(title):
                local_by_name.setdefault(name, set()).add(title.id)

        existing = (await db.execute(
            select(SourceTitleMapping).where(SourceTitleMapping.source_key == provider.key)
        )).scalars().all()
        mapped_title_ids = {mapping.title_id for mapping in existing}
        mapped_source_ids = {mapping.source_title_id for mapping in existing}

        pending: list[tuple[int, str, str]] = []
        # By source id rather than in the order the site handed the listing
        # back. Two entries can point at one local title, and whichever comes
        # first takes it -- so in listing order the outcome is decided by the
        # site's ranking, which moves between runs. That made two dumps of the
        # same source incomparable, and comparing two dumps is what the dump is
        # for.
        for entry in sorted(entries, key=lambda entry: entry.source_id):
            key = normalize_title(entry.title)
            matched_ids: set[int] = set()
            if entry.source_id in mapped_source_ids:
                decision = "source-already-mapped"
            else:
                matched_ids = local_by_name.get(key, set())
                if len(matched_ids) != 1:
                    decision = "ambiguous" if matched_ids else "no-match"
                else:
                    title_id = next(iter(matched_ids))
                    if title_id in mapped_title_ids:
                        decision = "title-already-mapped"
                    else:
                        decision = "map"
                        pending.append((title_id, entry.source_id, entry.title))
                        mapped_title_ids.add(title_id)
            decisions.append({
                "source_key": provider.key,
                "source_id": entry.source_id,
                "title": entry.title,
                # A list of one today. It stays a list so that a dump taken
                # after the key function changes differs in this field alone
                # where the decision itself did not move.
                "keys": [key] if key else [],
                "decision": decision,
                "title_ids": sorted(matched_ids),
            })

        counts = Counter(record["decision"] for record in decisions)
        logger.info(
            "%s: %s new mappings, %s ambiguous names, %s already mapped",
            provider.key, len(pending), counts["ambiguous"], len(existing),
        )
        for name in sorted(counts):
            logger.info("%s: %s %s", provider.key, counts[name], name)
        if args.dry_run:
            for title_id, _, source_title in pending[:20]:
                logger.info("%s: would map title_id=%s %r", provider.key, title_id, source_title)
            return decisions

        for title_id, source_id, _ in pending:
            db.add(SourceTitleMapping(
                title_id=title_id,
                source_key=provider.key,
                source_title_id=source_id,
                confirmed=True,
            ))
        await db.commit()

        synced = failed = 0
        for index, (title_id, _, source_title) in enumerate(pending, start=1):
            try:
                count = await SyncService(db).sync_title_chapters(title_id, provider.key)
                synced += 1
                logger.info(
                    "%s [%s/%s] title_id=%s %r: %s releases",
                    provider.key, index, len(pending), title_id, source_title, count,
                )
            except Exception:
                failed += 1
                await db.rollback()
                # One broken title must not cost the rest of the source.
                logger.warning(
                    "%s [%s/%s] failed title_id=%s %r",
                    provider.key, index, len(pending), title_id, source_title, exc_info=True,
                )
            if args.delay:
                await asyncio.sleep(args.delay)
        logger.info("%s: mapped=%s synced=%s failed=%s", provider.key, len(pending), synced, failed)
    return decisions


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=int, default=20, help="Listing pages to read per source")
    parser.add_argument("--delay", type=float, default=0.25, help="Seconds between requests to a source")
    parser.add_argument("--source", action="append", dest="sources", help="Limit to these provider keys")
    parser.add_argument("--dry-run", action="store_true", help="Report the matches without writing them")
    parser.add_argument("--json", dest="json_path", help="Write every match decision to this file")
    args = parser.parse_args()

    providers = [
        provider for provider in map(chapter_provider_registry.get, chapter_provider_registry.keys())
        if isinstance(provider, NyoraChapterProvider)
        and provider.key not in settings.BACKGROUND_SYNC_EXCLUDED_KEYS
        and (not args.sources or provider.key in args.sources)
    ]
    if not providers:
        raise SystemExit("No Nyora providers are registered")

    # Sources are walked one after another: they share the single-threaded
    # bridge, so running them together would only queue behind each other.
    decisions: list[dict] = []
    for provider in providers:
        decisions.extend(await map_source(provider, args))

    # Written whether or not the run was dry. A dump of what a real run
    # decided is worth at least as much as a dump of what a rehearsal would
    # have: it is the only record of the entries it passed over.
    if args.json_path:
        decisions.sort(key=lambda record: (record["source_key"], record["source_id"]))
        with open(args.json_path, "w", encoding="utf-8") as handle:
            json.dump(decisions, handle, ensure_ascii=False, indent=1)
        logger.info("Wrote %s decisions to %s", len(decisions), args.json_path)


if __name__ == "__main__":
    asyncio.run(main())
