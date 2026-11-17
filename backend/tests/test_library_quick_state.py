import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.library import delete_library_title_route, get_library_state, put_library_title
from app.models.models import Base, Title, User, UserLibrary
from app.schemas.schemas import LibraryStatusUpdate


@pytest.mark.asyncio
async def test_quick_library_state_is_scoped_idempotent_and_preserves_fields():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as db:
            first = User(username="quick.reader", email="quick@example.com", hashed_password="unused")
            second = User(username="other.reader", email="other@example.com", hashed_password="unused")
            title = Title(mangadex_id="quick-title", title="Quick Manga", type="manga")
            db.add_all([first, second, title])
            await db.commit()
            db.add(UserLibrary(user_id=second.id, title_id=title.id, status="reading"))
            await db.commit()

            created = await put_library_title(title.id, LibraryStatusUpdate(status="plan_to_read"), first, db)
            assert (created.title_id, created.status) == (title.id, "plan_to_read")
            created.score, created.notes, created.reading_language = 9, "keep", "en"
            await db.commit()

            changed = await put_library_title(title.id, LibraryStatusUpdate(status="reading"), first, db)
            assert (changed.score, changed.notes, changed.reading_language) == (9, "keep", "en")
            assert changed.awareness_initialized is False
            rows = await get_library_state(first, db)
            assert [(row.id, row.title_id, row.status) for row in rows] == [(created.id, title.id, "reading")]
            assert len((await db.execute(select(UserLibrary).where(UserLibrary.user_id == first.id))).scalars().all()) == 1

            await delete_library_title_route(title.id, first, db)
            await delete_library_title_route(title.id, first, db)
            assert await get_library_state(first, db) == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_quick_library_put_rejects_missing_title():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as db:
            user = User(username="missing.reader", email="missing@example.com", hashed_password="unused")
            db.add(user)
            await db.commit()
            with pytest.raises(HTTPException) as error:
                await put_library_title(999_999, LibraryStatusUpdate(status="reading"), user, db)
            assert error.value.status_code == 404
    finally:
        await engine.dispose()


def test_user_library_has_one_row_per_user_and_title():
    constraints = {constraint.name for constraint in UserLibrary.__table__.constraints}
    assert "uq_user_library_user_title" in constraints
