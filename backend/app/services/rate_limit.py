"""A fixed-window request counter, kept in Redis.

Deliberately not fail-open, and that is the one thing about this module worth
reading. The rest of the Redis use here -- app/services/page_cache.py -- treats
an outage as a cache miss, because the worst a missing cache does is make a page
slow. The worst a missing rate limit does is hand an outside party an unmetered
channel into somebody's Telegram group, and a flood there is not undone by Redis
coming back. So an outage raises, the caller answers "try again later", and the
few reports lost while Redis is down are the cheaper of the two failures.
"""
from __future__ import annotations

import logging
from typing import Optional

from redis import asyncio as aioredis

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class RateLimitUnavailable(RuntimeError):
    """Redis could not be reached, so no limit could be enforced."""


class RateLimiter:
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

    async def hit(
        self,
        bucket: str,
        identity: str,
        *,
        limit: int,
        window_seconds: int,
    ) -> bool:
        """Count one attempt against `identity`. False means it is over the limit.

        The window starts at the first attempt and is not extended by the ones
        that follow: `EXPIRE ... NX` sets the TTL only where there is none. A
        sliding window would keep somebody who kept hammering blocked forever,
        which punishes a broken retry loop like a deliberate flood.
        """
        key = f"webmanga:ratelimit:{bucket}:{identity}"
        try:
            redis = await self._get_redis()
            # One round trip, and the EXPIRE cannot be lost between the two:
            # without it a crash right after the INCR leaves a key with no TTL,
            # which is an address blocked for good.
            async with redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, window_seconds, nx=True)
                count, _ = await pipe.execute()
        except Exception as exc:
            logger.warning("Rate limit for %s could not be checked: %s", bucket, exc)
            raise RateLimitUnavailable(str(exc)) from exc
        return int(count) <= limit

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None


rate_limiter = RateLimiter()
