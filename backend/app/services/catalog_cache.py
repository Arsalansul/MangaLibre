"""Redis cache for the two catalogue answers that do not fit in a page.

The filtered total and the vocabulary listing are both whole-table work that
nothing about a single page of results makes cheaper. The total is recomputed
for every page of an infinite scroll even though it cannot change between
them, and the vocabulary listing counts every one of the four hundred and
seventy thousand rows in ``title_genres`` to put a number beside each option --
once per catalogue page load, and again for every keystroke of a live result
count.

Both answers are allowed to be a few minutes stale: a catalogue that gained a
title reads the same to a reader either way. Nothing here is a correctness
boundary, so it is fail-open like the rest of the Redis use in this build -- an
outage and a miss have to look the same to the caller.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Awaitable, Callable, Optional

from redis import asyncio as aioredis

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class CatalogCache:
    def __init__(self) -> None:
        self._redis: Optional[aioredis.Redis] = None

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

    async def get_or_compute(
        self,
        key: str,
        ttl: int,
        compute: Callable[[], Awaitable[Any]],
    ) -> Any:
        full_key = f"webmanga:catalog:{key}"
        try:
            cached = await (await self._get_redis()).get(full_key)
            if cached is not None:
                return json.loads(cached)
        except json.JSONDecodeError:
            logger.warning("Ignoring invalid JSON under %s", full_key)
        except Exception as exc:
            logger.warning("Catalogue cache unavailable for %s: %s", full_key, exc)

        value = await compute()
        try:
            await (await self._get_redis()).set(full_key, json.dumps(value), ex=ttl)
        except Exception as exc:
            logger.warning("Could not cache %s: %s", full_key, exc)
        return value

    async def get(self, key: str) -> tuple[bool, Any | None]:
        """Read a derived catalogue value without making a request compute it."""
        full_key = f"webmanga:catalog:{key}"
        try:
            cached = await (await self._get_redis()).get(full_key)
            return True, None if cached is None else json.loads(cached)
        except json.JSONDecodeError:
            logger.warning("Ignoring invalid JSON under %s", full_key)
        except Exception as exc:
            logger.warning("Catalogue cache unavailable for %s: %s", full_key, exc)
        return False, None

    async def set(self, key: str, value: Any, *, ttl: int | None = None) -> bool:
        """Atomically replace a derived value, keeping the old one on failure."""
        full_key = f"webmanga:catalog:{key}"
        try:
            await (await self._get_redis()).set(
                full_key,
                json.dumps(value),
                ex=ttl,
            )
            return True
        except Exception as exc:
            logger.warning("Could not cache %s: %s", full_key, exc)
            return False

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None


catalog_cache = CatalogCache()
