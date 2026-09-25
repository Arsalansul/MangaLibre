"""Try a Nyora parser end to end and say whether it can serve readers.

Enabling a source is one line of configuration, which makes it tempting to
enable one on the strength of its name. The failures are quieter than that: a
parser answers its listing and even lists pages but never yields the image
bytes behind them, or it numbers chapters sequentially instead of by their real
number and then merges into the wrong `LogicalChapter` rows -- visible only
later, in the reader, as the wrong chapter under the right number.

So walk the same path the application walks, through the provider class itself
rather than the bridge's raw endpoints: listing, chapter list, pages, and down
to the bytes of one page image, because a page list is cheap to produce and
several sources hand one out and then refuse what it points at. Then cross-check
the numbering against what MangaDex already knows about the same title. The verdict is deliberately three-valued: a source whose numbering
could not be checked at all is not the same as one that passed.

Usage: python -m app.scripts.vet_nyora_sources [--lang en] [--source ID ...]
       [--limit N] [--delay SECONDS] [--include-nsfw] [--json PATH]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
from dataclasses import dataclass, field

import httpx
from sqlalchemy import func, select

from app.core.config import get_settings
from app.database.session import async_session
from app.models.models import LogicalChapter, SourceRelease, TitleNameKey
from app.services.chapter_providers.base import SourceTitleCandidate
from app.services.chapter_providers.nyora import NyoraChapterProvider, NyoraSourceSpec
from app.services.title_index import matching_titles
from app.services.title_match import name_snapshot

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

settings = get_settings()

USABLE = "usable"
CAVEATS = "usable with caveats"
UNUSABLE = "unusable"

# Below this share of shared chapter numbers the source is numbering by
# something other than the chapter number, and merging it into the catalogue
# would file its releases under chapters they do not belong to.
NUMBERING_MATCH_THRESHOLD = 0.5


def describe(exc: Exception) -> str:
    """One line naming why a step failed, from the bridge where it says so.

    Every upstream problem reaches us as the bridge's own 502, so the status
    alone cannot tell a site that is down from one demanding an account. The
    reason is in the body it wraps around the parser's error, and that is the
    difference between a source worth retrying and one that will never work.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        try:
            detail = exc.response.json().get("detail")
        except Exception:
            detail = None
        if detail:
            return f"HTTP {exc.response.status_code}: {str(detail).strip().splitlines()[0]}"
    return str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__


@dataclass
class Report:
    source_id: str
    name: str
    language: str
    verdict: str = UNUSABLE
    listed: int = 0
    chapters: int = 0
    pages: int = 0
    image_bytes: int = 0
    # How many of the listed cards the catalogue recognised as exactly one
    # title. Reported because it is the only number that says whether the
    # numbering check had anything to choose from: a source whose listing
    # matched nothing is "unchecked" for a reason that has nothing to do with
    # the source.
    matched: int = 0
    probe_title: str | None = None
    probe_title_id: int | None = None
    numbering: str = "unchecked"
    notes: list[str] = field(default_factory=list)

    @property
    def config_line(self) -> str:
        return f"{self.source_id}@{self.language}"


async def match_listing(
    listing: list[SourceTitleCandidate],
) -> list[tuple[SourceTitleCandidate, int]]:
    """The listed cards the catalogue recognises, each with its one title.

    Through `matching_titles`, which is the catalogue's own answer to this
    question -- stored name keys, the weak-name rule, an author as a tiebreak
    -- rather than the casefold-and-collapse index this script used to build
    for itself. Two reasons, and the second is the one that mattered: the index
    was every title as a full ORM object, 1.2 GB at 166k titles and killed
    outright somewhere past 262k; and a script that decides what a name means
    by its own rules is a second opinion nobody asked for.

    Cards matching two titles or none are dropped rather than reported: a probe
    has to be one title, and an ambiguity found here is not news -- the
    catalogue has a queue for those, and the vet script is not it.

    One session for the whole listing. `matching_titles` is a handful of
    indexed lookups per card and a listing is twenty cards, so the cost is in
    opening connections, not in the queries.
    """
    matches: list[tuple[SourceTitleCandidate, int]] = []
    async with async_session() as db:
        for candidate in listing:
            found = await matching_titles(db, name_snapshot(candidate.title))
            if len(found) == 1:
                matches.append((candidate, next(iter(found))))
    return matches


async def titles_with_mangadex(title_ids: set[int]) -> set[int]:
    """Which of these titles MangaDex already covers.

    Only such a title can settle the numbering question, so knowing this before
    picking a probe is what keeps the check from being skipped by accident.
    """
    if not title_ids:
        return set()
    async with async_session() as db:
        rows = (await db.execute(
            select(LogicalChapter.title_id)
            .join(SourceRelease, SourceRelease.logical_chapter_id == LogicalChapter.id)
            .where(LogicalChapter.title_id.in_(title_ids), SourceRelease.source_key == "mangadex")
            .distinct()
        )).scalars().all()
    return set(rows)


async def mangadex_chapter_numbers(title_id: int) -> set[str]:
    async with async_session() as db:
        rows = (await db.execute(
            select(LogicalChapter.chapter_number)
            .join(SourceRelease, SourceRelease.logical_chapter_id == LogicalChapter.id)
            .where(LogicalChapter.title_id == title_id, SourceRelease.source_key == "mangadex")
        )).scalars().all()
    return set(rows)


async def vet_source(
    entry: dict,
    client: httpx.AsyncClient,
    args: argparse.Namespace,
) -> Report:
    report = Report(
        source_id=entry["id"],
        name=entry.get("name") or entry["id"],
        language=entry.get("lang") or "",
    )

    try:
        spec = NyoraSourceSpec.parse(report.config_line)
    except ValueError as exc:
        report.notes.append(str(exc))
        return report

    if not entry.get("is_installed") and not args.skip_install:
        try:
            response = await client.post(f"/sources/{report.source_id}/install", timeout=180.0)
            response.raise_for_status()
        except Exception as exc:
            report.notes.append(f"install failed: {describe(exc)}")
            return report

    provider = NyoraChapterProvider(
        spec,
        base_url=settings.NYORA_BRIDGE_URL,
        public_url=settings.NYORA_IMAGE_PUBLIC_URL,
        timeout=settings.NYORA_BRIDGE_TIMEOUT_SECONDS,
        client=client,
    )

    try:
        listing = await provider.list_popular(page=1)
    except Exception as exc:
        report.notes.append(f"listing failed: {describe(exc)}")
        return report
    report.listed = len(listing)
    if not listing:
        report.notes.append("listing returned nothing")
        return report

    # Probe with a title MangaDex also covers, not merely one the catalogue
    # recognises: taking the first unique match instead leaves the numbering
    # unverified whenever that title happens to have no MangaDex releases, which
    # quietly turns the one check worth running into an "unchecked" verdict.
    matches = await match_listing(listing)
    report.matched = len(matches)
    comparable = await titles_with_mangadex({title_id for _, title_id in matches})
    probe, probe_title_id = next(
        ((candidate, title_id) for candidate, title_id in matches if title_id in comparable),
        matches[0] if matches else (listing[0], None),
    )
    report.probe_title = probe.title
    report.probe_title_id = probe_title_id

    try:
        batch = await provider.get_chapters(
            probe.source_id, languages=frozenset({spec.language}), limit=2000
        )
    except Exception as exc:
        report.notes.append(f"chapter list failed: {describe(exc)}")
        return report
    report.chapters = batch.total
    if not batch.items:
        report.notes.append("no chapters for the probed title")
        return report

    try:
        pages = await provider.get_pages(batch.items[0].source_id)
    except Exception as exc:
        report.notes.append(f"pages failed: {describe(exc)}")
        return report
    report.pages = len(pages.pages)
    if not pages.pages:
        report.notes.append("chapter has no pages")
        return report

    # A page list is not a page. Several sources hand out image urls and then
    # refuse the bytes -- an account wall, a referer check -- which reads as a
    # working source right up until a reader opens a chapter and gets nothing.
    # The urls are addressed to the browser-facing proxy, so aim the same token
    # back at the bridge, which is the only side reachable from here.
    token_path = "/images/" + pages.pages[0].rsplit("/images/", 1)[-1]
    try:
        image = await client.get(f"{settings.NYORA_BRIDGE_URL}{token_path}", timeout=120.0)
        image.raise_for_status()
    except Exception as exc:
        report.notes.append(f"page image failed: {describe(exc)}")
        return report
    if not image.content:
        report.notes.append("page image came back empty")
        return report
    report.image_bytes = len(image.content)

    if probe_title_id is None:
        report.notes.append("no catalogue title matched, numbering unverified")
        report.verdict = CAVEATS
        return report

    known = await mangadex_chapter_numbers(probe_title_id)
    if not known:
        report.notes.append("probed title has no MangaDex releases to compare against")
        report.verdict = CAVEATS
        return report

    source_numbers = {chapter.chapter_number for chapter in batch.items}
    shared = len(source_numbers & known) / min(len(source_numbers), len(known))
    report.numbering = f"{shared:.0%} of {len(source_numbers)} numbers shared with MangaDex"
    if shared < NUMBERING_MATCH_THRESHOLD:
        report.notes.append(
            "numbering does not line up with MangaDex; releases would merge into wrong chapters"
        )
        report.verdict = CAVEATS
        return report

    report.verdict = USABLE
    return report


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lang", action="append", dest="langs", help="Only sources in these languages")
    parser.add_argument("--source", action="append", dest="sources", help="Only these Nyora source ids")
    parser.add_argument("--limit", type=int, help="Stop after this many sources")
    parser.add_argument("--delay", type=float, default=0.25, help="Seconds between sources")
    parser.add_argument("--include-nsfw", action="store_true", help="Do not skip adult sources")
    parser.add_argument("--skip-install", action="store_true", help="Never install a parser, only test installed ones")
    parser.add_argument("--json", dest="json_path", help="Write the full report to this file")
    args = parser.parse_args()

    async with httpx.AsyncClient(
        base_url=settings.NYORA_BRIDGE_URL,
        timeout=settings.NYORA_BRIDGE_TIMEOUT_SECONDS,
    ) as client:
        catalogue = (await client.get("/sources", timeout=120.0)).json()["items"]
        candidates = [
            entry for entry in catalogue
            if not entry.get("is_obsolete")
            and (args.include_nsfw or not entry.get("is_nsfw"))
            and (not args.langs or entry.get("lang") in args.langs)
            and (not args.sources or entry.get("id") in args.sources)
        ]
        if args.limit:
            candidates = candidates[: args.limit]
        logger.info("Vetting %s of %s catalogued sources", len(candidates), len(catalogue))

        # Not an index this script built, but the one it is about to read. A
        # count of zero here is the whole explanation for a run in which every
        # source matched nothing: the keys are written by a background job, and
        # a database that has never drained its queue recognises no names at
        # all.
        async with async_session() as db:
            stored = await db.scalar(select(func.count()).select_from(TitleNameKey))
        logger.info("Catalogue name keys on hand: %s", stored)

        reports: list[Report] = []
        for position, entry in enumerate(candidates, start=1):
            report = await vet_source(entry, client, args)
            reports.append(report)
            logger.info(
                "[%s/%s] %s (%s): %s -- listing=%s matched=%s chapters=%s pages=%s image=%sB; %s",
                position, len(candidates), report.source_id, report.language,
                report.verdict, report.listed, report.matched, report.chapters,
                report.pages, report.image_bytes,
                "; ".join(report.notes) or report.numbering,
            )
            if args.delay:
                await asyncio.sleep(args.delay)

    for verdict in (USABLE, CAVEATS, UNUSABLE):
        chosen = [report for report in reports if report.verdict == verdict]
        print(f"\n=== {verdict}: {len(chosen)} ===")
        for report in sorted(chosen, key=lambda item: item.source_id):
            detail = "; ".join(report.notes) or report.numbering
            print(f"  {report.config_line:<34} {report.name:<26} {detail}")

    ready = [report.config_line for report in reports if report.verdict == USABLE]
    if ready:
        print("\nNYORA_SOURCES additions:")
        print(json.dumps(ready, ensure_ascii=False))

    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as handle:
            json.dump([report.__dict__ for report in reports], handle, ensure_ascii=False, indent=1)
        logger.info("Wrote %s", args.json_path)


if __name__ == "__main__":
    asyncio.run(main())
