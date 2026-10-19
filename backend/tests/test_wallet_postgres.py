"""PostgreSQL-only concurrency checks for the Libra financial path.

Run explicitly against the disposable/local Compose database with
RUN_POSTGRES_WALLET_TESTS=1. The ordinary suite remains SQLite-fast, while
this test protects the SELECT FOR UPDATE invariant that SQLite cannot model.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select

from app.core.config import get_settings
from app.database.session import async_session, engine
from app.models.models import (
    LogicalChapter,
    ReadingRewardClaim,
    Title,
    User,
    UserReadProgress,
    WalletBalance,
    WalletEntry,
    WalletOperation,
)
from app.services.wallet import claim_reading_reward


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_POSTGRES_WALLET_TESTS") != "1"
    or engine.dialect.name != "postgresql",
    reason="requires an explicitly selected PostgreSQL test database",
)


async def _claim(user_id: int, chapter_id: int, moment: datetime):
    async with async_session() as db:
        result = await claim_reading_reward(
            db, user_id=user_id, logical_chapter_id=chapter_id, now=moment
        )
        await db.commit()
        return result


@pytest.mark.asyncio
async def test_concurrent_claims_are_serialized_at_idempotency_and_daily_limit(monkeypatch):
    settings = get_settings()
    moment = datetime.now(timezone.utc)
    monkeypatch.setattr(settings, "LIBRA_REWARDS_ENABLED", True)
    monkeypatch.setattr(settings, "LIBRA_REWARDS_STARTED_AT", (moment - timedelta(minutes=1)).isoformat())
    monkeypatch.setattr(settings, "LIBRA_READING_REWARD_AMOUNT", 2)
    monkeypatch.setattr(settings, "LIBRA_DAILY_REWARD_LIMIT", 20)
    suffix = uuid4().hex

    async with async_session() as db:
        user = User(
            username=f"libra-race-{suffix}",
            email=f"libra-race-{suffix}@example.com",
            hashed_password="unused",
        )
        title = Title(mangadex_id=f"libra-race-{suffix}", title="Libra Race")
        db.add_all([user, title])
        await db.flush()
        chapters = [
            LogicalChapter(title_id=title.id, chapter_number=str(index + 1))
            for index in range(3)
        ]
        db.add_all(chapters)
        await db.flush()
        db.add_all([
            UserReadProgress(
                user_id=user.id,
                logical_chapter_id=chapter.id,
                read_at=moment,
            )
            for chapter in chapters
        ])
        await db.commit()
        user_id, title_id = user.id, title.id
        chapter_ids = [chapter.id for chapter in chapters]

    try:
        duplicate = await asyncio.gather(
            _claim(user_id, chapter_ids[0], moment),
            _claim(user_id, chapter_ids[0], moment),
        )
        assert sorted(result.awarded for result in duplicate) == [False, True]

        async with async_session() as db:
            balance = await db.get(WalletBalance, user_id)
            assert balance is not None
            balance.earned_balance = 18
            operation = await db.scalar(select(WalletOperation).where(
                WalletOperation.user_id == user_id,
                WalletOperation.kind == "reading_reward",
            ))
            operation.balance_after = 18
            entry = await db.scalar(select(WalletEntry).where(
                WalletEntry.operation_id == operation.id
            ))
            entry.amount = 18
            await db.commit()

        last_slot = await asyncio.gather(
            _claim(user_id, chapter_ids[1], moment),
            _claim(user_id, chapter_ids[2], moment),
        )
        assert sorted(result.amount for result in last_slot) == [0, 2]

        async with async_session() as db:
            balance = await db.get(WalletBalance, user_id)
            assert balance is not None and balance.earned_balance == 20
            assert await db.scalar(select(func.count(WalletOperation.id)).where(
                WalletOperation.user_id == user_id
            )) == 2
            assert await db.scalar(select(func.count(ReadingRewardClaim.id)).where(
                ReadingRewardClaim.user_id == user_id
            )) == 3
    finally:
        async with async_session() as db:
            await db.execute(delete(ReadingRewardClaim).where(ReadingRewardClaim.user_id == user_id))
            await db.execute(delete(WalletOperation).where(WalletOperation.user_id == user_id))
            await db.execute(delete(WalletBalance).where(WalletBalance.user_id == user_id))
            await db.execute(delete(UserReadProgress).where(UserReadProgress.user_id == user_id))
            await db.execute(delete(User).where(User.id == user_id))
            await db.execute(delete(Title).where(Title.id == title_id))
            await db.commit()
