import gzip
import json

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import (
    Base, MwxCatalogCandidate, MwxCatalogCursor, SourceTitleMapping, Title,
)
from app.scripts import migrate_remanga_seed


def snapshot(title: str) -> dict:
    return {
        "external_title_id": None,
        "language": "ru",
        "title": title,
        "localized_title": title,
        "localized_titles": {"ru": title},
        "alt_titles": [],
        "description": "",
        "cover_image": "https://remanga.org/media/titles/cover.jpg",
        "status": "ongoing",
        "is_adult": False,
        "languages": ["ru"],
        "type": "manhwa",
        "year": 2026,
        "chapter_count_hint": None,
        "authors": [],
        "credits": [],
        "genres": [],
    }


def write_bundle(path) -> None:
    rows = [
        {
            "type": "header", "version": 1, "source_key": "mwx-remanga",
            "next_page": 1841, "exhausted": True,
        },
        {
            "type": "mapping", "local_title_id": 10,
            "source_title_id": "https://remanga.org/manga/existing",
            "confirmed": True, "snapshot": snapshot("Existing work"),
            "anchors": [["mangadex", "existing-md"]],
        },
        {
            "type": "mapping", "local_title_id": 11,
            "source_title_id": "https://remanga.org/manga/new",
            "confirmed": True, "snapshot": snapshot("A unique new work"),
            "anchors": [],
        },
        {
            "type": "candidate", "local_title_id": 10,
            "source_title_id": "https://remanga.org/manga/existing",
            "catalog_title": "Existing work", "cover_image": None,
            "state": "imported", "attempts": 0, "error": None,
            "snapshot": None, "group_key": None,
        },
        {
            "type": "candidate", "local_title_id": 11,
            "source_title_id": "https://remanga.org/manga/new",
            "catalog_title": "A unique new work", "cover_image": None,
            "state": "imported", "attempts": 0, "error": None,
            "snapshot": None, "group_key": None,
        },
    ]
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")


@pytest.mark.asyncio
async def test_import_maps_anchors_and_allocates_new_production_ids(tmp_path, monkeypatch):
    engine = create_async_engine(
        "sqlite+aiosqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with sessions() as db:
        existing = Title(mangadex_id="existing-md", title="Existing work")
        db.add(existing)
        await db.flush()
        db.add(SourceTitleMapping(
            title_id=existing.id, source_key="mangadex",
            source_title_id="existing-md",
        ))
        await db.commit()
        existing_id = existing.id

    monkeypatch.setattr(migrate_remanga_seed, "async_session", sessions)
    bundle = tmp_path / "remanga.jsonl.gz"
    write_bundle(bundle)
    report = await migrate_remanga_seed.import_bundle(bundle, batch_size=1)

    async with sessions() as db:
        mappings = (await db.execute(select(SourceTitleMapping).where(
            SourceTitleMapping.source_key == "mwx-remanga"
        ).order_by(SourceTitleMapping.source_title_id))).scalars().all()
        assert len(mappings) == 2
        assert next(row for row in mappings if row.source_title_id.endswith("existing")).title_id == existing_id
        assert next(row for row in mappings if row.source_title_id.endswith("new")).title_id != existing_id
        assert await db.scalar(select(func.count(MwxCatalogCandidate.id))) == 2
        cursor = await db.get(MwxCatalogCursor, "mwx-remanga")
        assert (cursor.next_page, cursor.exhausted) == (1841, True)

    assert report == {
        "created": 1, "mapped": 1, "existing": 0,
        "conflicts": 0, "candidates": 2,
    }
    await engine.dispose()
