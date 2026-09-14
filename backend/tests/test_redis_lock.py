from unittest.mock import AsyncMock

import pytest

from app.services.redis_lock import RedisLockManager


@pytest.mark.asyncio
async def test_lock_reports_contention_without_releasing_foreign_lock():
    manager = RedisLockManager()
    redis = AsyncMock()
    redis.set.return_value = None
    manager._get_redis = AsyncMock(return_value=redis)

    async with manager.lock("catalog-sync", ttl=30) as acquired:
        assert acquired is False

    redis.eval.assert_not_awaited()


@pytest.mark.asyncio
async def test_lock_releases_with_ownership_token():
    manager = RedisLockManager()
    redis = AsyncMock()
    redis.set.return_value = True
    manager._get_redis = AsyncMock(return_value=redis)

    async with manager.lock("catalog-sync", ttl=30) as acquired:
        assert acquired is True

    redis.set.assert_awaited_once()
    set_args = redis.set.await_args
    assert set_args.args[0] == "webmanga:lock:catalog-sync"
    assert set_args.kwargs == {"nx": True, "ex": 30}
    token = set_args.args[1]
    release_args = redis.eval.await_args_list[-1].args
    assert release_args[1:] == (1, "webmanga:lock:catalog-sync", token)


@pytest.mark.asyncio
async def test_lock_fails_open_when_redis_is_unavailable():
    manager = RedisLockManager()
    manager._get_redis = AsyncMock(side_effect=ConnectionError("redis down"))

    async with manager.lock("catalog-sync") as acquired:
        assert acquired is True


@pytest.mark.asyncio
async def test_a_claim_is_shortened_rather_than_dropped():
    """A pass that came to nothing must not hold the slot for the whole interval.

    `lt` is the whole point: a caller passing a longer ttl by mistake cannot
    turn this into a way of extending a claim it does not own.
    """
    manager = RedisLockManager()
    redis = AsyncMock()
    manager._get_redis = AsyncMock(return_value=redis)

    await manager.shorten("mwx-chapter-refresh:7", 60)

    redis.expire.assert_awaited_once_with("webmanga:claim:mwx-chapter-refresh:7", 60, lt=True)
    redis.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_shortening_a_claim_fails_open_when_redis_is_unavailable():
    """The worst case is waiting out the original interval, which is today."""
    manager = RedisLockManager()
    manager._get_redis = AsyncMock(side_effect=ConnectionError("redis down"))

    await manager.shorten("mwx-chapter-refresh:7", 60)
