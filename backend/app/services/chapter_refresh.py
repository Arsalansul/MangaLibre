"""Ask every source a title is mapped to, for the paths a page load triggers.

Two callers used to do this, and only one of them did it properly. The title
page walked the title's mwx mappings, one claim and one verdict per source. The
reading shelf called `sync_title_chapters` with no source at all, which falls
through to the default provider -- so a title carrying five sources had exactly
one of them refreshed, and a title with no MangaDex mapping raised LookupError
on every home page load of every reader who shelved it.

The difference between the two callers is which sources they are allowed to
touch and how much they may spend. Everything else -- which failures are
terminal, who may be parked, what a claim is worth -- was learned one incident
at a time, and a second copy of this loop would start forgetting it again from
the beginning. So it lives here once and both callers pass their policy in.

The shelf is a background pass, not a reader path, although a page load starts
it: nothing it fetches reaches the response that triggered it, and its volume
follows the number of logged-in readers rather than the number of titles
anybody opened. That is why it, and not the title page, honours
BACKGROUND_SYNC_EXCLUDED_KEYS.
"""

from __future__ import annotations

import asyncio
import logging
import urllib.error
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone

import httpx
from sqlalchemy import select

from app.core.config import get_settings
from app.database.session import background_session
from app.models.models import SourceTitleMapping
from app.services.chapter_listing import registered_provider
from app.services.github_issues import report_parser_failure
from app.services.redis_lock import redis_lock_manager
from app.services.source_failures import SourceFailure, classify
from app.services.source_sweep import NEVER_SWEPT
from app.services.sync_service import SyncService
from app.services.telegram import build_message, send_bug_report
from app.vendor.mwx.engine import ParserError

logger = logging.getLogger(__name__)

# How long a chapter list may be served without asking the provider for more.
# MangaDex chapter lists are refreshed fairly often when a title is viewed.
CHAPTER_REFRESH_INTERVAL = 600
# MWX sites are slower and their chapter lists can be much larger. They are
# refreshed only for a title a reader actually opens, once per 30 minutes.
MWX_CHAPTER_REFRESH_INTERVAL = 30 * 60
# How long a pass in which every source failed keeps the title quiet before the
# next visit may try again. Long enough that a title being polled cannot turn a
# failing source into a request per visitor, short enough that a reader who
# reloads the page gets a second attempt rather than half an hour of silence.
# A source that simply had no new chapters succeeded, and keeps the full interval.
MWX_CHAPTER_RETRY_INTERVAL = 60

# Source refreshes that may be in flight at once, across the whole process.
# Below the background pool (DB_BACKGROUND_POOL_SIZE + overflow = 10), because
# `sync_title_chapters` stamps the mapping before it goes to the network and
# commits after, so each refresh holds a connection for the length of a source
# request. Without this ceiling a couple of dozen simultaneous home page loads
# take the pool whole and the sweep starts failing at checkout on
# DB_POOL_TIMEOUT. One process: several uvicorn workers multiply it.
CONCURRENT_SOURCE_REFRESHES = 4
# How long to wait for a slot before giving up on the refresh entirely. The
# claim is not taken yet at this point, so giving up blocks nothing: the next
# page load tries again.
REFRESH_SLOT_WAIT_SECONDS = 5
# Ceiling on one source request. Above MWX_OPERATION_TIMEOUT_SECONDS (60), so
# that the source's own timeout wins the race -- it can say what failed to
# answer, this can only say that something did. It does not kill the thread
# behind `asyncio.to_thread`; it hands control back, which is what matters
# here: the session closes and the connection goes back to the pool.
SOURCE_REFRESH_TIMEOUT_SECONDS = 90
# (title, source) pairs one home page load is allowed to spend, and how long
# the whole pass may take. Eight shelf cards carrying five mappings each would
# otherwise be forty source requests per load, per reader.
SHELF_REFRESH_MAX_SOURCES = 8
SHELF_REFRESH_BUDGET_SECONDS = 180

_refresh_slots = asyncio.Semaphore(CONCURRENT_SOURCE_REFRESHES)


def upstream_source_family(source_key: str) -> str | None:
    """Identify the same public site reached through Nyora and MWX."""
    for prefix in ("mwx-", "nyora-"):
        if source_key.startswith(prefix):
            return source_key.removeprefix(prefix)
    return None


def _has_parser(source_key: str) -> bool:
    """Whether a failure here can be ours, and so worth stopping the source for.

    `chapter_refresh_error` keeps the mapping out of this pass *and* out of the
    sweep until a person clears it, which is the right answer for markup our
    adapter cannot read and the wrong one for a site that was briefly down.
    MangaDex is one source key across tens of thousands of mappings, and this
    pass runs on every home page load of every reader: one hour of 403 from its
    edge would park thousands of titles and send a Telegram report for each.
    """
    return upstream_source_family(source_key) is not None


def _claim_for(title_id: int, source_key: str) -> tuple[str, int]:
    """This pair's slot and how long it lasts -- one clock across all callers.

    The default provider -- MangaDex -- was polled under this exact key by the
    title page every ten minutes before this pass existed. Keeping the key means
    a deployment mid-refresh shares the budget that is already out there rather
    than starting a second, independent one beside it.
    """
    if source_key == get_settings().CHAPTER_PROVIDER:
        return f"chapter-refresh:{title_id}", CHAPTER_REFRESH_INTERVAL
    return f"chapter-refresh:{title_id}:{source_key}", MWX_CHAPTER_REFRESH_INTERVAL


async def _due_pairs(
    title_ids: Sequence[int], skip_keys: frozenset[str]
) -> list[tuple[int, int, str, str]]:
    """Every (mapping_id, title_id, source_key, source_title_id) worth asking.

    Columns rather than entities on purpose. A Row belongs to no session, so no
    later commit or rollback can expire it and reading one after the session
    closed cannot attempt a lazy load. The alternative -- loading objects and
    copying their fields into tuples before the first rollback -- is correct
    only for as long as everybody remembers why the copy is there.

    Ordered in waves: one source from each title, titles in shelf order, and
    within a title the source asked longest ago first. A title carrying five
    mappings then cannot spend the whole budget before the second card is
    reached, and what this load did not get to, the next one does.
    """
    if not title_ids:
        return []
    async with background_session() as db:
        rows = (await db.execute(
            select(
                SourceTitleMapping.id,
                SourceTitleMapping.title_id,
                SourceTitleMapping.source_key,
                SourceTitleMapping.source_title_id,
            )
            .where(
                SourceTitleMapping.title_id.in_(title_ids),
                # Parser errors are persistent by design. A parser fix or an
                # operator action must clear this before refreshes resume.
                SourceTitleMapping.chapter_refresh_error.is_(None),
            )
            .order_by(SourceTitleMapping.chapters_refreshed_at.is_(None).desc(),
                      SourceTitleMapping.chapters_refreshed_at.asc())
        )).all()

    order = {title_id: index for index, title_id in enumerate(title_ids)}
    by_title: dict[int, list[tuple[int, int, str, str]]] = {}
    for mapping_id, title_id, source_key, source_title_id in rows:
        if source_key in NEVER_SWEPT:
            # `local` answers out of our own tables: LocalChapterProvider would
            # read the rows this pass just wrote and write them back unchanged.
            continue
        if source_key in skip_keys:
            continue
        if registered_provider(source_key) is None:
            # A source this build no longer registers. Nothing to refresh, and
            # the generic handler below would answer its LookupError with a
            # warning and a one-minute retry claim -- on every page load, for
            # as long as the mappings live, which is forever.
            continue
        by_title.setdefault(title_id, []).append(
            (mapping_id, title_id, source_key, source_title_id)
        )

    waves: list[tuple[int, int, str, str]] = []
    for depth in range(max((len(rows) for rows in by_title.values()), default=0)):
        for title_id in sorted(by_title, key=lambda key: order.get(key, len(order))):
            if depth < len(by_title[title_id]):
                waves.append(by_title[title_id][depth])
    return waves


async def _stop_source(
    mapping_id: int, title_id: int, source_key: str, source_title_id: str,
    exc: Exception, *, report_parser_failure: bool = True,
) -> None:
    """Park this pair until a person clears it, reporting parser defects only."""
    async with background_session() as db:
        mapping = await db.get(SourceTitleMapping, mapping_id)
        if mapping is None:
            return
        mapping.chapter_refresh_error = str(exc)[:2000]
        mapping.chapter_refresh_failed_at = datetime.now(timezone.utc)
        await db.commit()
    if not report_parser_failure:
        return

    provider = registered_provider(source_key)
    source_name = provider.name if provider is not None else source_key
    telegram_message = build_message(
        category="Ошибка парсера глав",
        context=f"Тайтл #{title_id} · {source_name}",
        description=(
            f"Автоматическое обновление остановлено для {source_key} / "
            f"{source_title_id}.\n{type(exc).__name__}: {exc}"
        ),
        page_url=f"/title/{title_id}?tab=chapters",
        username="system",
    )
    github_reported = await report_parser_failure(
        title_id=title_id,
        source_key=source_key,
        source_name=source_name,
        source_title_id=source_title_id,
        exc=exc,
    )
    if not github_reported:
        await send_bug_report(telegram_message)


async def _refresh_one(
    mapping_id: int, title_id: int, source_key: str, source_title_id: str
) -> None:
    """One source of one title, on a session that outlives nothing else.

    The session is opened after the slot is taken and closed before the next
    pair is considered, so a connection is never held while queuing and never
    shared between two sources. Cancellation needs no handling for it: leaving
    the `async with` closes the session, and closing rolls back.
    """
    terminal: Exception | None = None
    report_terminal = True
    succeeded = False
    try:
        async with background_session() as db:
            try:
                await asyncio.wait_for(
                    SyncService(db).sync_title_chapters(title_id, source_key),
                    timeout=SOURCE_REFRESH_TIMEOUT_SECONDS,
                )
            except ParserError as exc:
                await db.rollback()
                # MWX can wrap either urllib or httpx failures in ParserError.
                # A confirmed missing page is a stale mapping, not a broken
                # parser: park it so a reader does not keep asking for it, but
                # do not open a parser-error issue. Other deterministic parser
                # failures still need an operator-visible report.
                if classify(exc) is SourceFailure.MISSING:
                    terminal = exc
                    report_terminal = False
                elif not isinstance(
                    exc.__cause__, (urllib.error.HTTPError, urllib.error.URLError)
                ):
                    terminal = exc
                logger.warning(
                    "Chapter refresh failed for title_id=%s source=%s terminal=%s",
                    title_id, source_key, terminal is not None, exc_info=True,
                )
            except httpx.HTTPStatusError as exc:
                await db.rollback()
                status = exc.response.status_code
                # A missing or forbidden chapter endpoint is deterministic and
                # usually means the source contract changed. Retrying it every
                # minute only hammers the site. Timeouts and rate limiting
                # remain transient.
                if classify(exc) in (SourceFailure.MISSING, SourceFailure.REFUSED):
                    terminal = exc
                    report_terminal = classify(exc) is not SourceFailure.MISSING
                logger.warning(
                    "Chapter refresh HTTP failure for title_id=%s source=%s "
                    "status=%s terminal=%s",
                    title_id, source_key, status, terminal is not None, exc_info=True,
                )
            except LookupError:
                # The mapping this pass selected is gone, or the provider
                # disowned it between the read and now. Not an error.
                await db.rollback()
            except Exception:
                # A failed flush or request leaves the session unusable until
                # rollback, and the `async with` above will not do it for us
                # before the next statement on this same session.
                await db.rollback()
                logger.warning(
                    "Chapter refresh failed for title_id=%s source=%s",
                    title_id, source_key, exc_info=True,
                )
            else:
                # The stamp and the commit are `sync_title_chapters`'s own, so
                # that a title refreshed here is marked the way a viewed one is.
                succeeded = True
    finally:
        # A working source keeps its full interval; a failed one keeps only a
        # minute. Cancellation takes the same path, so a shutdown mid-refresh
        # does not leave a half-hour claim behind with no work done under it.
        if not succeeded:
            claim_key, _ = _claim_for(title_id, source_key)
            await redis_lock_manager.shorten(claim_key, MWX_CHAPTER_RETRY_INTERVAL)

    # Deliberately outside the session above: parking writes its own row, and a
    # verdict on this source must not travel in a transaction with anything the
    # failed sync had already staged.
    if terminal is not None and _has_parser(source_key):
        await _stop_source(
            mapping_id, title_id, source_key, source_title_id, terminal,
            report_parser_failure=report_terminal,
        )


async def refresh_title_sources(
    title_ids: Sequence[int],
    *,
    skip_keys: Iterable[str] = (),
    max_sources: int | None = None,
    budget_seconds: float | None = None,
    clock=None,
) -> None:
    """Refresh every source these titles are mapped to, within a budget.

    `skip_keys` is the caller's policy, not this module's: the title page owes
    a reader who asked for that title and honours nothing, the shelf is a
    background pass and honours BACKGROUND_SYNC_EXCLUDED_KEYS.
    """
    clock = clock or (lambda: asyncio.get_running_loop().time())
    deadline = None if budget_seconds is None else clock() + budget_seconds
    spent = 0
    try:
        pairs = await _due_pairs(title_ids, frozenset(skip_keys))
    except Exception:
        logger.warning(
            "Could not list the sources of title_ids=%s", list(title_ids), exc_info=True
        )
        return

    for mapping_id, title_id, source_key, source_title_id in pairs:
        if max_sources is not None and spent >= max_sources:
            break
        if deadline is not None and clock() >= deadline:
            break
        claim_key, claim_ttl = _claim_for(title_id, source_key)
        if not await redis_lock_manager.claim(claim_key, ttl=claim_ttl):
            continue
        spent += 1
        try:
            # Before the session, never after: a queue that holds connections
            # is the pool exhaustion this semaphore exists to prevent.
            await asyncio.wait_for(
                _refresh_slots.acquire(), timeout=REFRESH_SLOT_WAIT_SECONDS
            )
        except asyncio.TimeoutError:
            # The claim is already ours, so hand most of it back: nothing was
            # asked of the source and the next load should be free to try.
            await redis_lock_manager.shorten(claim_key, MWX_CHAPTER_RETRY_INTERVAL)
            logger.info(
                "Chapter refresh gave up waiting for a slot: title_id=%s source=%s",
                title_id, source_key,
            )
            break
        try:
            await _refresh_one(mapping_id, title_id, source_key, source_title_id)
        finally:
            _refresh_slots.release()
