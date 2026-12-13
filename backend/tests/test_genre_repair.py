import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.models import Base, Genre, SourceTitleMapping, Title, TitleGenre
from app.services.genre_repair import candidates, restore


@pytest.mark.asyncio
@pytest.mark.parametrize("rating", ["safe", "explicit"])
async def test_repair_preview_commit_repeat_and_identity_guard(rating):
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            title = Title(title="Editorial name", mangadex_id="local-repair-test",
                          content_rating="safe", moderation_status="public")
            db.add_all([title, Genre(name="Action", slug="action")])
            await db.flush()
            mapping = SourceTitleMapping(title_id=title.id, source_key="mwx-weebcentral",
                                         source_title_id="https://example.test/a",
                                         metadata_snapshot={"description": "Preserve me", "genres": []})
            db.add(mapping)
            await db.commit()
            mid, tid = mapping.id, title.id
        snapshot = {"genres": ["Action", "Action", "Unknown label"], "content_rating": rating}
        async with sessions() as db:
            assert len(await candidates(db, "mwx-weebcentral")) == 1
            assert (await restore(db, mid, "mwx-weebcentral", "https://example.test/a", {"genres": []}))["status"] == "no_known_genres"
            assert (await restore(db, mid, "mwx-weebcentral", "changed", snapshot))["status"] == "mapping_changed"
            result = await restore(db, mid, "mwx-weebcentral", "https://example.test/a", snapshot)
            assert result["added"] == 1
            assert result["public_after"] is (rating == "safe")
            assert result["moderation_status"] == ("public" if rating == "safe" else "quarantined")
            await db.rollback()
        async with sessions() as db:
            assert await db.scalar(select(func.count()).select_from(TitleGenre)) == 0
            assert (await restore(db, mid, "mwx-weebcentral", "https://example.test/a", snapshot))["added"] == 1
            await db.commit()
        async with sessions() as db:
            assert await candidates(db, "mwx-weebcentral") == []
            assert (await restore(db, mid, "mwx-weebcentral", "https://example.test/a", snapshot))["status"] == "no_longer_eligible"
            assert await db.scalar(select(func.count()).select_from(TitleGenre)) == 1
            assert (await db.get(Title, tid)).title == "Editorial name"
            assert (await db.get(SourceTitleMapping, mid)).metadata_snapshot["description"] == "Preserve me"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_repair_rejects_disabled_sources():
    with pytest.raises(ValueError):
        await candidates(None, "mwx-hentai2read")
