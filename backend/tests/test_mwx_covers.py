"""The MWX cover route, called directly the way the rest of this suite does it.

The interesting behaviour is which mapping is chosen and what the response
promises about freshness; neither shows better through a request round trip,
and the route needs a database session.
"""
import asyncio
from io import BytesIO

import pytest
from fastapi import FastAPI, HTTPException
from PIL import Image
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import mwx as api
from app.core.config import Settings
from app.models.models import Base, SourceTitleMapping, Title
from app.services.chapter_providers.base import SourceLimits
from app.services.chapter_providers.mwx import MwxChapterProvider

SPEC = {"parser": "yagami", "name": "Yagami", "language": "ru", "html_hosts": ["read.yagami.me"],
        "image_hosts": ["read.yagami.me"], "enabled": True}


def png():
    out = BytesIO()
    Image.new("RGB", (2, 3)).save(out, format="PNG")
    return out.getvalue()


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _title(db, *, snapshots):
    title = Title(mangadex_id="md-cover", title="Title", alt_titles=[])
    db.add(title)
    await db.flush()
    for source_key, snapshot in snapshots:
        db.add(SourceTitleMapping(
            title_id=title.id, source_key=source_key,
            source_title_id=f"https://read.yagami.me/{source_key}",
            metadata_snapshot=snapshot,
        ))
    await db.commit()
    return title


@pytest.mark.asyncio
async def test_cover_route_skips_a_mapping_with_no_cover(monkeypatch):
    engine, factory = await _factory()
    provider = MwxChapterProvider(SPEC)
    provider.limits = SourceLimits.create(html=2, image=2)
    monkeypatch.setattr(api, "_image_slots", asyncio.Semaphore(8))
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: provider)
    asked = []

    async def fetch_cover(url, title_url):
        asked.append(url)
        return png(), url, "image/png"

    monkeypatch.setattr(provider, "fetch_cover", fetch_cover)
    try:
        async with factory() as db:
            title = await _title(db, snapshots=[
                ("mwx-mangapoisk", {}),
                ("mwx-yagami", {"cover_image": "https://read.yagami.me/cover.png"}),
            ])
            response = await api.mwx_cover(title.id, db=db)
        assert response.body == png()
        assert asked == ["https://read.yagami.me/cover.png"]
        # Pinned deliberately: nginx is told to ignore this header and hold the
        # body for a week instead (nginx/includes/app.conf), because a refresh
        # pass can replace the cover behind this unchanged path. Anyone raising
        # it here has to read that block first.
        assert response.headers["cache-control"] == "public, max-age=3600"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_cover_route_is_404_when_no_source_has_one():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            title = await _title(db, snapshots=[("mwx-yagami", {})])
            with pytest.raises(HTTPException) as failure:
                await api.mwx_cover(title.id, db=db)
        assert failure.value.status_code == 404
    finally:
        await engine.dispose()


def test_thread_pool_must_outsize_the_image_ceiling():
    with pytest.raises(ValueError, match="BLOCKING_THREAD_POOL_SIZE"):
        Settings(BLOCKING_THREAD_POOL_SIZE=32, MWX_IMAGE_CONCURRENCY=32)
