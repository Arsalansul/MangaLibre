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

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None


redis_lock_manager = RedisLockManager()
