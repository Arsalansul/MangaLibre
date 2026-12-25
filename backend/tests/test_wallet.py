from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.wallet import wallet_summary, wallet_transactions
from app.api.admin import inspect_user_wallet
from app.core.config import get_settings
from app.models.models import (
    Base,
    LogicalChapter,
    ReadingRewardClaim,
    Title,
    User,
    UserReadProgress,
    WalletBalance,
    WalletEntry,
    WalletOperation,
)
from app.services.wallet import claim_reading_reward, grant_admin_bonus
from app.schemas.schemas import AdminWalletGrantRequest


async def _database():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)()


def test_admin_wallet_grant_rejects_whitespace_reason():
    with pytest.raises(ValidationError):
        AdminWalletGrantRequest(amount=100, reason="   ")


async def _reader_with_chapters(db, count=1, read_at=None):
    user = User(username="reader", email="libra@example.com", hashed_password="unused")
    title = Title(mangadex_id="libra-title", title="Libra Story")
    db.add_all([user, title])
    await db.flush()
    chapters = [
        LogicalChapter(title_id=title.id, chapter_number=str(index + 1))
        for index in range(count)
    ]
    db.add_all(chapters)
    await db.flush()
    db.add_all([
        UserReadProgress(
            user_id=user.id,
            logical_chapter_id=chapter.id,
            read_at=read_at or datetime.now(timezone.utc),
        )
        for chapter in chapters
    ])
    await db.commit()
    return user, chapters


@pytest.mark.asyncio
async def test_first_completion_awards_once_and_is_visible_in_history(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "LIBRA_REWARDS_ENABLED", True)
    monkeypatch.setattr(settings, "LIBRA_READING_REWARD_AMOUNT", 2)
    monkeypatch.setattr(settings, "LIBRA_DAILY_REWARD_LIMIT", 20)
    monkeypatch.setattr(
        settings, "LIBRA_REWARDS_STARTED_AT", "2026-10-19T00:00:00Z"
    )
    engine, db = await _database()
    try:
        user, chapters = await _reader_with_chapters(db)
        moment = datetime(2026, 10, 19, 12, tzinfo=timezone.utc)

        first = await claim_reading_reward(
            db, user_id=user.id, logical_chapter_id=chapters[0].id, now=moment
        )
        await db.commit()
        second = await claim_reading_reward(
            db, user_id=user.id, logical_chapter_id=chapters[0].id, now=moment
        )
        await db.commit()

        assert (first.awarded, first.amount, first.balance) == (True, 2, 2)
        assert (second.awarded, second.reason, second.balance) == (
            False,
            "already_claimed",
            2,
        )
        assert await db.scalar(select(func.count(WalletOperation.id))) == 1
        assert await db.scalar(select(func.count(WalletEntry.id))) == 1
        assert await db.scalar(select(func.count(ReadingRewardClaim.id))) == 1

        summary = await wallet_summary(user, db)
        history = await wallet_transactions(0, 20, user, db)
        assert summary.balance == summary.earned == 2
        assert history.total == 1
        assert history.items[0].details["chapter_number"] == "1"
        assert history.items[0].amount == 2
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_daily_limit_records_zero_claim_and_cannot_be_deferred(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "LIBRA_REWARDS_ENABLED", True)
    monkeypatch.setattr(settings, "LIBRA_READING_REWARD_AMOUNT", 2)
    monkeypatch.setattr(settings, "LIBRA_DAILY_REWARD_LIMIT", 4)
    monkeypatch.setattr(
        settings, "LIBRA_REWARDS_STARTED_AT", "2026-10-19T00:00:00Z"
    )
    engine, db = await _database()
    try:
        user, chapters = await _reader_with_chapters(
            db, 3, read_at=datetime(2026, 10, 19, 1, tzinfo=timezone.utc)
        )
        moment = datetime(2026, 10, 19, 23, 59, tzinfo=timezone.utc)
        results = []
        for chapter in chapters:
            results.append(await claim_reading_reward(
                db, user_id=user.id, logical_chapter_id=chapter.id, now=moment
            ))
            await db.commit()

        assert [result.amount for result in results] == [2, 2, 0]
        assert results[-1].reason == "daily_limit"

        tomorrow = await claim_reading_reward(
            db,
            user_id=user.id,
            logical_chapter_id=chapters[-1].id,
            now=moment + timedelta(minutes=2),
        )
        assert tomorrow.reason == "already_claimed"
        assert tomorrow.balance == 4
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_disabled_rewards_do_not_consume_the_first_completion(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "LIBRA_REWARDS_ENABLED", False)
    engine, db = await _database()
    try:
        user, chapters = await _reader_with_chapters(db)
        disabled = await claim_reading_reward(
            db, user_id=user.id, logical_chapter_id=chapters[0].id
        )
        await db.commit()
        assert disabled.reason == "disabled"
        assert await db.scalar(select(func.count(ReadingRewardClaim.id))) == 0
        assert await db.scalar(select(func.count(WalletBalance.user_id))) == 0

        monkeypatch.setattr(settings, "LIBRA_REWARDS_ENABLED", True)
        monkeypatch.setattr(
            settings,
            "LIBRA_REWARDS_STARTED_AT",
            "2026-10-19T00:00:00Z",
        )
        enabled = await claim_reading_reward(
            db, user_id=user.id, logical_chapter_id=chapters[0].id
        )
        await db.commit()
        assert enabled.awarded is True
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_progress_before_rollout_is_permanently_ineligible(monkeypatch):
    settings = get_settings()
    rollout = datetime(2026, 10, 19, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(settings, "LIBRA_REWARDS_ENABLED", True)
    monkeypatch.setattr(settings, "LIBRA_REWARDS_STARTED_AT", rollout.isoformat())
    engine, db = await _database()
    try:
        user, chapters = await _reader_with_chapters(
            db, read_at=rollout - timedelta(seconds=1)
        )
        result = await claim_reading_reward(
            db, user_id=user.id, logical_chapter_id=chapters[0].id, now=rollout
        )
        await db.commit()

        assert result.reason == "ineligible"
        assert result.balance == 0
        assert await db.scalar(select(func.count(WalletOperation.id))) == 0
        claim = await db.scalar(select(ReadingRewardClaim))
        assert claim is not None and claim.amount == 0
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_history_paginates_operations_not_individual_entries(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "LIBRA_REWARDS_ENABLED", False)
    engine, db = await _database()
    try:
        user, _ = await _reader_with_chapters(db)
        operation = WalletOperation(
            user_id=user.id,
            kind="purchase",
            idempotency_key="purchase:test",
            reference_type="catalog_item",
            reference_id="1",
            details={},
            balance_after=3,
        )
        operation.entries.extend([
            WalletEntry(bucket="earned", amount=-2),
            WalletEntry(bucket="bonus", amount=-1),
        ])
        db.add(operation)
        await db.commit()

        history = await wallet_transactions(0, 1, user, db)
        assert history.total == len(history.items) == 1
        assert history.items[0].bucket == "mixed"
        assert history.items[0].amount == -3
        assert len(history.items[0].entries) == 2

        admin_view = await inspect_user_wallet(user.id, 0, 20, user, db)
        assert admin_view.username == user.username
        assert admin_view.history.total == 1
        assert admin_view.history.items[0].amount == -3
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_admin_wallet_returns_404_for_unknown_user():
    engine, db = await _database()
    try:
        admin = User(
            username="admin", email="admin@example.com", hashed_password="unused", is_admin=True
        )
        db.add(admin)
        await db.commit()
        with pytest.raises(HTTPException) as error:
            await inspect_user_wallet(999_999, 0, 20, admin, db)
        assert error.value.status_code == 404
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_admin_bonus_is_audited_in_bonus_bucket():
    engine, db = await _database()
    try:
        admin = User(username="admin", email="admin-bonus@example.com", hashed_password="unused", is_admin=True)
        reader = User(username="reader", email="reader-bonus@example.com", hashed_password="unused")
        db.add_all([admin, reader])
        await db.flush()
        operation = await grant_admin_bonus(
            db, user_id=reader.id, amount=500, reason="Тестирование магазина", admin_id=admin.id
        )
        await db.commit()
        balance = await db.get(WalletBalance, reader.id)
        assert balance is not None and balance.bonus_balance == 500
        assert operation.kind == "adjustment"
        assert operation.balance_after == 500
        assert operation.details == {"reason": "Тестирование магазина", "admin_id": admin.id}
        assert operation.entries[0].bucket == "bonus" and operation.entries[0].amount == 500
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_completion_counts_without_libra_and_includes_previous_claim(monkeypatch):
    from app.api.wallet import complete_chapter_for_reward
    from app.services.reading_streak import reading_streak

    engine, db = await _database()
    try:
        monkeypatch.setattr(get_settings(), "LIBRA_REWARDS_ENABLED", False)
        user, chapters = await _reader_with_chapters(db)
        today = datetime.now(timezone.utc).date()
        db.add(ReadingRewardClaim(
            user_id=user.id, logical_chapter_id=chapters[0].id,
            reward_date=today - timedelta(days=1), amount=0,
        ))
        await db.commit()
        assert (await reading_streak(db, user.id, today))["current"] == 1
        for _ in range(2):
            result = await complete_chapter_for_reward(chapters[0].id, user, db)
            assert not result.awarded
        assert (await reading_streak(db, user.id, today))["current"] == 2
        assert await db.scalar(select(func.count()).select_from(ReadingRewardClaim)) == 1
    finally:
        await db.close()
        await engine.dispose()
