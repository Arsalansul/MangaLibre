"""Compatibility coverage for the guarded Libra package rename."""

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import init_db
from app.models.models import Base, LibraPackage


@pytest.mark.asyncio
async def test_default_package_names_are_renamed_without_overwriting_custom_names():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async with sessions() as db:
        db.add_all([
            LibraPackage(slug="folio", name_ru="Первый том", name_en="First volume", libra_amount=300, price_kopecks=9900),
            LibraPackage(slug="shelf", name_ru="Свой пакет", name_en="Custom bundle", libra_amount=800, price_kopecks=19900),
            LibraPackage(slug="library", name_ru="Личная библиотека", name_en="Personal library", libra_amount=1800, price_kopecks=39900),
        ])
        await db.commit()

        for _ in range(2):
            for statement in init_db.BACKFILL_LIBRA_PACKAGE_NAMES:
                await db.execute(text(statement))
            await db.commit()

        packages = {item.slug: item for item in await db.scalars(select(LibraPackage))}

    assert packages["folio"].name_ru == "Пакет 300 Либр"
    assert packages["folio"].name_en == "300 Libra bundle"
    assert packages["shelf"].name_ru == "Свой пакет"
    assert packages["shelf"].name_en == "Custom bundle"
    assert packages["library"].name_ru == "Пакет 1 800 Либр"
    assert packages["library"].name_en == "1,800 Libra bundle"
    await engine.dispose()
