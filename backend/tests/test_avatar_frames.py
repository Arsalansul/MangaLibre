import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import AvatarFrame, Base, User, UserAvatarFrame, WalletBalance, WalletEntry, WalletOperation
from app.services.avatar_frames import AlreadyOwnedError, InsufficientBalanceError, UnknownFrameError, equip_frame, frame_shop, purchase_frame, seed_avatar_frames


async def database():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    await seed_avatar_frames(db)
    await db.commit()
    return engine, db


@pytest.mark.asyncio
async def test_seed_is_idempotent_and_does_not_overwrite_catalogue_edits():
    engine, db = await database()
    try:
        silver = await db.get(AvatarFrame, "silver-imprint")
        silver.price = 640
        await db.commit()
        assert await seed_avatar_frames(db) == 0
        await db.commit()
        assert (await db.get(AvatarFrame, "silver-imprint")).price == 640
    finally:
        await db.close(); await engine.dispose()


@pytest.mark.asyncio
async def test_shop_reads_database_catalogue_and_hides_unavailable_unowned_frames():
    engine, db = await database()
    try:
        user = User(username="catalogue", email="catalogue@example.com", hashed_password="unused")
        db.add(user); await db.flush(); db.add(WalletBalance(user_id=user.id))
        silver = await db.get(AvatarFrame, "silver-imprint")
        silver.price = 640
        (await db.get(AvatarFrame, "ex-libris")).status = "draft"
        await db.commit()
        shop = await frame_shop(db, user.id)
        assert [(item["slug"], item["price"]) for item in shop["items"]] == [
            ("binding", 100),
            ("silver-imprint", 640),
            ("crimson-eclipse", 900),
            ("golden-chapter", 1200),
            ("moonlit-archive", 1600),
            ("living-ink", 2000),
        ]
        assert next(item for item in shop["items"] if item["slug"] == "silver-imprint")["rarity"] == "rare"
    finally:
        await db.close(); await engine.dispose()


@pytest.mark.asyncio
async def test_archived_frame_stays_available_to_owner_but_cannot_be_purchased():
    engine, db = await database()
    try:
        owner = User(username="owner", email="owner@example.com", hashed_password="unused")
        buyer = User(username="buyer", email="buyer@example.com", hashed_password="unused")
        db.add_all([owner, buyer]); await db.flush()
        db.add_all([
            WalletBalance(user_id=owner.id, bonus_balance=300),
            WalletBalance(user_id=buyer.id, bonus_balance=300),
        ])
        await db.commit()
        await purchase_frame(db, owner.id, "ex-libris")
        await db.commit()
        (await db.get(AvatarFrame, "ex-libris")).status = "archived"
        owner.active_avatar_frame = None
        await db.commit()

        shop = await frame_shop(db, owner.id)
        assert next(item for item in shop["items"] if item["slug"] == "ex-libris")["owned"]
        assert (await equip_frame(db, owner.id, "ex-libris"))["active_frame"] == "ex-libris"
        with pytest.raises(UnknownFrameError):
            await purchase_frame(db, buyer.id, "ex-libris")
    finally:
        await db.close(); await engine.dispose()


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
