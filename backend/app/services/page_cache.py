"""Redis cache for the page list of one chapter.

Opening a chapter calls `provider.get_pages()`, and for every source except this
site's own uploads that means parsing the source live -- once per reader, every
time the chapter is opened. The list is a few hundred bytes of URLs, so caching
it holds no image data and removes the slowest step of opening a chapter.

The TTL has to stay under the lifetime of the links inside the list, or a
cached answer hands the reader URLs that are already dead. Every list now
holds paths on this API rather than source URLs, so the shortest-lived thing
in one is an MWX page token, signed for an hour; MangaDex used to set the
real bound with a fifteen-minute At-Home base URL, and no longer appears here
at all because /api/mangadex/images/ looks that node up per request. The
default of ten minutes clears what is left with room to spare.

Fail-open throughout, like the rest of the Redis use here: a Redis outage and a
cache miss have to look the same to the caller.

One walk per chapter at a time, and what the walk shares is the fetch *and* the
write. `get_source_release_pages` bounds a reader at twelve seconds while an
MWX walk runs to ninety in a thread `run_blocking` already shields, so a write
that sat in the reader's own coroutine was thrown away exactly when it was most
expensive to have earned.
"""
from __future__ import annotations

import json
import logging
from typing import Awaitable, Callable, Optional

from redis import asyncio as aioredis

from app.core.config import get_settings
from app.services.chapter_providers.base import ChapterPages
from app.services.single_flight import SingleFlight

logger = logging.getLogger(__name__)


class PageListCache:
    def __init__(self) -> None:
        self._redis: Optional[aioredis.Redis] = None
        # Keyed by the same string the answer is cached under, so a walk and
        # its entry can never disagree about which chapter they are for.
        # On the instance for the reason single_flight.py gives.
        self._walks: SingleFlight[ChapterPages] = SingleFlight()

    async def _get_redis(self) -> aioredis.Redis:
        if self._redis is None:
            settings = get_settings()
            self._redis = aioredis.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
            )
        return self._redis

    @staticmethod
    def _key(source_key: str, source_chapter_id: str) -> str:
        # The source is part of the key: two providers can hand out the same
        # chapter id, and their page URLs have nothing in common.
        #
        # v2 retires every list written before MangaDex pages moved behind
        # this origin. Those hold absolute mangadex.network URLs whose node
        # has since expired, and a deploy must not serve them for the ten
        # minutes they have left. Bumping the version costs one cold fetch
        # per chapter and needs no FLUSHALL, which would take the catalogue
        # and rate-limit state with it.
        return f"webmanga:pages:v2:{source_key}:{source_chapter_id}"

    async def get_or_fetch(
        self,
        source_key: str,
        source_chapter_id: str,
        fetch: Callable[[], Awaitable[ChapterPages]],
    ) -> ChapterPages:
        key = self._key(source_key, source_chapter_id)
        # The hit stays outside the walk: a warm chapter never touches the
        # dict, and a reader arriving mid-walk joins it rather than starting a
        # second one. Whose `fetch` runs does not matter -- the key names the
        # source, and the source is what decides the callable.
        cached = await self._cached(key, source_chapter_id)
        if cached is not None:
            return cached
        return await self._walks.run(key, lambda: self._store(key, fetch))

    async def _cached(
        self, key: str, source_chapter_id: str
    ) -> Optional[ChapterPages]:
        try:
            redis = await self._get_redis()
            cached = await redis.get(key)
            if cached:
                pages = json.loads(cached)
                if isinstance(pages, list) and all(
                    isinstance(page, str) for page in pages
                ):
                    return ChapterPages(
                        source_chapter_id=source_chapter_id, pages=tuple(pages)
                    )
                logger.warning("Ignoring malformed page list cached under %s", key)
        except (json.JSONDecodeError, TypeError):
            logger.warning("Ignoring invalid JSON in page list cache key %s", key)
        except Exception as exc:
            logger.warning("Page list cache unavailable for %s: %s", key, exc)
        return None

    async def _store(
        self, key: str, fetch: Callable[[], Awaitable[ChapterPages]]
    ) -> ChapterPages:
        """Walk and write in one task, so neither ends with its caller.

        The write used to follow `await fetch()` in the reader's own coroutine.
        A reader is bounded at twelve seconds and an MWX walk runs to ninety in
        a thread nothing can cancel, so the walk finished, the write never ran,
        and the retry paid for the whole walk again -- for unicomics, up to
        five hundred sequential fetches.
        """
        chapter_pages = await fetch()
        # An empty list is a source that answered with nothing, which is a
        # failure rather than a result. Caching it would hold the chapter shut
        # for the whole TTL.
        if chapter_pages.pages:
            try:
                redis = await self._get_redis()
                await redis.set(
                    key,
                    json.dumps(list(chapter_pages.pages)),
                    ex=get_settings().PAGE_LIST_CACHE_TTL,
                )
            except Exception as exc:
                logger.warning("Could not cache page list under %s: %s", key, exc)
        return chapter_pages

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None


page_list_cache = PageListCache()
