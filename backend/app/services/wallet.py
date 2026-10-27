"""Libra wallet and reading-reward application service.

Routes do not write balances directly. Keeping the user lock, claim, ledger
postings and balance projection here makes the same rules reusable by a future
shop, admin diagnostics and payment integration.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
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
from app.services.content_moderation import public_title_clause


@dataclass(frozen=True)
class ReadingRewardResult:
    awarded: bool
    amount: int
    balance: int
    daily_earned: int
    daily_remaining: int
    reason: str


def total_balance(balance: WalletBalance | None) -> int:
    if balance is None:
        return 0
    return balance.earned_balance + balance.purchased_balance + balance.bonus_balance


async def get_balance(db: AsyncSession, user_id: int) -> WalletBalance | None:
    return await db.get(WalletBalance, user_id)


async def list_operations(
    db: AsyncSession, user_id: int, *, offset: int, limit: int
) -> tuple[int, list[WalletOperation]]:
    """Return one page of user-visible operations, never individual entries."""
    total = await db.scalar(
        select(func.count(WalletOperation.id)).where(
            WalletOperation.user_id == user_id
        )
    )
    operations = (
        await db.scalars(
            select(WalletOperation)
            .options(selectinload(WalletOperation.entries))
            .where(WalletOperation.user_id == user_id)
            .order_by(WalletOperation.created_at.desc(), WalletOperation.id.desc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return int(total or 0), list(operations)


async def grant_admin_bonus(
    db: AsyncSession, *, user_id: int, amount: int, reason: str, admin_id: int
) -> WalletOperation:
    """Credit a support bonus and append its immutable audit record."""
    moment = datetime.now(timezone.utc)
    user = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise LookupError("user_not_found")
    balance = await db.get(WalletBalance, user_id)
    if balance is None:
        balance = WalletBalance(user_id=user_id)
        db.add(balance)
        await db.flush()
    balance.bonus_balance += amount
    balance.updated_at = moment
    operation = WalletOperation(
        user_id=user_id,
        kind="adjustment",
        idempotency_key=f"admin-bonus:{user_id}:{uuid4().hex}",
        reference_type="admin_bonus",
        reference_id=str(admin_id),
        details={"reason": reason, "admin_id": admin_id},
        balance_after=total_balance(balance),
        created_at=moment,
    )
    operation.entries.append(WalletEntry(bucket="bonus", amount=amount, created_at=moment))
    db.add(operation)
    await db.flush()
    return operation


async def daily_earned(
    db: AsyncSession, user_id: int, reward_date
) -> int:
    day_start = datetime.combine(reward_date, time.min, tzinfo=timezone.utc)
    day_end = day_start + timedelta(days=1)
    value = await db.scalar(
        select(func.coalesce(func.sum(WalletEntry.amount), 0))
        .join(WalletOperation, WalletOperation.id == WalletEntry.operation_id)
        .where(
            WalletOperation.user_id == user_id,
            WalletOperation.kind == "reading_reward",
            WalletOperation.created_at >= day_start,
            WalletOperation.created_at < day_end,
        )
    )
    return int(value or 0)


async def claim_reading_reward(
    db: AsyncSession,
    *,
    user_id: int,
    logical_chapter_id: int,
    now: datetime | None = None,
) -> ReadingRewardResult:
    """Record one completion and, when eligible, award earned Libra.

    The user row is the lock that exists before a wallet does. It serializes
    both duplicate claims and different chapters racing for the last daily
    allowance. The caller owns the transaction and commits the result.
    """
    settings = get_settings()
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    reward_date = moment.date()

    if not settings.LIBRA_REWARDS_ENABLED:
        balance = await get_balance(db, user_id)
        earned_today = await daily_earned(db, user_id, reward_date)
        return ReadingRewardResult(
            False,
            0,
            total_balance(balance),
            earned_today,
            max(0, settings.LIBRA_DAILY_REWARD_LIMIT - earned_today),
            "disabled",
        )

    chapter = await db.scalar(
        select(LogicalChapter)
        .join(Title, Title.id == LogicalChapter.title_id)
        .where(LogicalChapter.id == logical_chapter_id, public_title_clause())
        .options(selectinload(LogicalChapter.title))
    )
    if chapter is None:
        raise LookupError("chapter_not_found")

    # Lock a guaranteed row before checking or creating any wallet state.
    await db.scalar(select(User.id).where(User.id == user_id).with_for_update())

    balance = await db.get(WalletBalance, user_id)
    if balance is None:
        balance = WalletBalance(user_id=user_id)
        db.add(balance)
        await db.flush()

    earned_today = await daily_earned(db, user_id, reward_date)
    remaining = max(0, settings.LIBRA_DAILY_REWARD_LIMIT - earned_today)
    current_total = total_balance(balance)

    existing = await db.scalar(
        select(ReadingRewardClaim).where(
            ReadingRewardClaim.user_id == user_id,
            ReadingRewardClaim.logical_chapter_id == logical_chapter_id,
        )
    )
    if existing is not None:
        return ReadingRewardResult(
            False, 0, current_total, earned_today, remaining, "already_claimed"
        )

    progress = await db.scalar(
        select(UserReadProgress).where(
            UserReadProgress.user_id == user_id,
            UserReadProgress.logical_chapter_id == logical_chapter_id,
        )
    )
    rollout_start = settings.libra_rewards_started_at
    progress_at = progress.read_at if progress is not None else None
    if progress_at is not None and progress_at.tzinfo is None:
        progress_at = progress_at.replace(tzinfo=timezone.utc)
    if rollout_start is not None and rollout_start.tzinfo is None:
        rollout_start = rollout_start.replace(tzinfo=timezone.utc)
    if progress_at is None or rollout_start is None or progress_at < rollout_start:
        db.add(ReadingRewardClaim(
            user_id=user_id,
            logical_chapter_id=logical_chapter_id,
            reward_program_version=settings.LIBRA_REWARD_PROGRAM_VERSION,
            reward_date=reward_date,
            amount=0,
        ))
        await db.flush()
        return ReadingRewardResult(
            False, 0, current_total, earned_today, remaining, "ineligible"
        )

    amount = settings.LIBRA_READING_REWARD_AMOUNT if remaining >= settings.LIBRA_READING_REWARD_AMOUNT else 0
    claim = ReadingRewardClaim(
        user_id=user_id,
        logical_chapter_id=logical_chapter_id,
        reward_program_version=settings.LIBRA_REWARD_PROGRAM_VERSION,
        reward_date=reward_date,
        amount=amount,
    )
    db.add(claim)

    if amount == 0:
        await db.flush()
        return ReadingRewardResult(
            False, 0, current_total, earned_today, remaining, "daily_limit"
        )

    balance.earned_balance += amount
    balance.updated_at = moment
    new_total = total_balance(balance)
    operation = WalletOperation(
        user_id=user_id,
        kind="reading_reward",
        idempotency_key=f"reading:{user_id}:{logical_chapter_id}",
        reference_type="logical_chapter",
        reference_id=str(logical_chapter_id),
        details={
            "title_id": chapter.title_id,
            "title": chapter.title.title if chapter.title else "",
            "chapter_number": chapter.chapter_number,
        },
        balance_after=new_total,
        created_at=moment,
    )
    operation.entries.append(
        WalletEntry(bucket="earned", amount=amount, created_at=moment)
    )
    db.add(operation)
    await db.flush()
    claim.operation_id = operation.id

    new_daily = earned_today + amount
    return ReadingRewardResult(
        True,
        amount,
        new_total,
        new_daily,
        max(0, settings.LIBRA_DAILY_REWARD_LIMIT - new_daily),
        "awarded",
    )
