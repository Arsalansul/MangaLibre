import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

from redis import asyncio as aioredis

from app.core.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

_RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""

_RENEW_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('expire', KEYS[1], ARGV[2])
end
return 0
"""


class RedisLockManager:
    """Best-effort distributed locks for background jobs.

    Redis outages must not disable synchronization entirely, so acquisition is
    fail-open. Ownership tokens ensure one process cannot release another
    process's lock after a TTL expiry.
    """

    def __init__(self) -> None:
        self._redis: Optional[aioredis.Redis] = None

    async def _get_redis(self) -> aioredis.Redis:
        if self._redis is None:
            self._redis = aioredis.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
            )
        return self._redis

    async def _renew(self, key: str, token: str, ttl: int) -> None:
        try:
            while True:
                await asyncio.sleep(max(ttl // 3, 1))
                redis = await self._get_redis()
                renewed = await redis.eval(_RENEW_SCRIPT, 1, key, token, ttl)
                if not renewed:
                    return
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Redis lock renewal failed for %s: %s", key, exc)

    @asynccontextmanager
    async def lock(self, name: str, ttl: int = 300) -> AsyncIterator[bool]:
        key = f"webmanga:lock:{name}"
        token = uuid.uuid4().hex
        acquired = False
        renew_task: Optional[asyncio.Task] = None

        try:
            redis = await self._get_redis()
            acquired = bool(await redis.set(key, token, nx=True, ex=ttl))
        except Exception as exc:
            logger.warning("Redis lock unavailable for %s; running job without lock: %s", key, exc)
            yield True
            return

        if not acquired:
            yield False
            return

        renew_task = asyncio.create_task(self._renew(key, token, ttl))
        try:
            yield True
        finally:
            renew_task.cancel()
            try:
                await renew_task
            except asyncio.CancelledError:
                pass
            try:
                redis = await self._get_redis()
                await redis.eval(_RELEASE_SCRIPT, 1, key, token)
            except Exception as exc:
                logger.warning("Redis lock release failed for %s: %s", key, exc)

    async def claim(self, name: str, ttl: int) -> bool:
        """Take a slot that is never given back, so the next claim waits out `ttl`.

        A lock says "nobody else while I work"; this says "nobody again for a
        while", which is what a refresh nobody asked for needs. Fail-open like
        the lock: a Redis outage must not stop work from happening at all.
        """
        try:
            redis = await self._get_redis()
            return bool(await redis.set(f"webmanga:claim:{name}", "1", nx=True, ex=ttl))
        except Exception as exc:
            logger.warning("Redis claim unavailable for %s; proceeding: %s", name, exc)
            return True

    async def shorten(self, name: str, ttl: int) -> None:
        """Cut a claim short after the work it was covering came to nothing.

        `claim` deliberately holds its slot for the whole interval, which is
        right for a refresh that succeeded and wrong for one that did not: a
        single SSL reset or unparsable chapter number would otherwise silence
        every later visit for the rest of the interval, with no row written and
        nothing in the log to say why. Shortened rather than deleted, so a
        popular title cannot turn a failing source into one request per visitor.

        `lt=True` makes this shorten-only: a caller passing a longer ttl by
        mistake cannot extend a claim through the back door.
        """
        try:
            redis = await self._get_redis()
            await redis.expire(f"webmanga:claim:{name}", ttl, lt=True)
        except Exception as exc:
            # Same fail-open reasoning as claim(): the worst case is that the
            # retry waits out the original interval, which is today's behaviour.
            logger.warning("Redis claim %s could not be shortened: %s", name, exc)

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None


redis_lock_manager = RedisLockManager()
