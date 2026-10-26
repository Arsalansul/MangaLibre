import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, User, UserAvatarFrame, WalletBalance, WalletEntry, WalletOperation
from app.services.avatar_frames import AlreadyOwnedError, InsufficientBalanceError, equip_frame, purchase_frame


async def database():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)()


@pytest.mark.asyncio
async def test_purchase_spends_buckets_records_ownership_and_equips():
    engine, db = await database()
    try:
        user = User(username="reader", email="frames@example.com", hashed_password="unused")
        db.add(user); await db.flush()
        db.add(WalletBalance(user_id=user.id, earned_balance=80, bonus_balance=20, purchased_balance=10))
        await db.commit()
        shop = await purchase_frame(db, user.id, "binding")
        await db.commit()
        balance = await db.get(WalletBalance, user.id)
        operation = await db.scalar(select(WalletOperation))
        entries = (await db.scalars(select(WalletEntry).where(WalletEntry.operation_id == operation.id))).all()
        assert shop["active_frame"] == "binding" and shop["balance"] == 10
        assert (balance.bonus_balance, balance.earned_balance, balance.purchased_balance) == (0, 0, 10)
        assert [(entry.bucket, entry.amount) for entry in entries] == [("bonus", -20), ("earned", -80)]
        assert await db.scalar(select(UserAvatarFrame.frame_slug)) == "binding"
        with pytest.raises(AlreadyOwnedError):
            await purchase_frame(db, user.id, "binding")
    finally:
        await db.close(); await engine.dispose()


@pytest.mark.asyncio
async def test_unowned_frame_cannot_be_equipped_and_failed_purchase_spends_nothing():
    engine, db = await database()
    try:
        user = User(username="reader", email="poor@example.com", hashed_password="unused")
        db.add(user); await db.flush(); db.add(WalletBalance(user_id=user.id, earned_balance=99)); await db.commit()
        with pytest.raises(InsufficientBalanceError): await purchase_frame(db, user.id, "binding")
        with pytest.raises(PermissionError): await equip_frame(db, user.id, "binding")
        balance = await db.get(WalletBalance, user.id)
        assert balance.earned_balance == 99
        assert await db.scalar(select(WalletOperation.id)) is None
    finally:
        await db.close(); await engine.dispose()
