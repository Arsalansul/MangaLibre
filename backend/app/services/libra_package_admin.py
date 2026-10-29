from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import LibraPackage, LibraPackageAudit


class PackageAlreadyExistsError(Exception): pass
class PackageNotFoundError(Exception): pass
class StalePackageVersionError(Exception): pass


def serialize_package(item: LibraPackage) -> dict:
    return {key: getattr(item, key) for key in (
        "slug", "name_ru", "name_en", "libra_amount", "price_kopecks",
        "is_active", "sort_order", "version",
    )}


async def list_admin_packages(db: AsyncSession) -> list[dict]:
    rows = (await db.scalars(select(LibraPackage).order_by(
        LibraPackage.sort_order, LibraPackage.price_kopecks, LibraPackage.slug
    ))).all()
    return [serialize_package(row) for row in rows]


async def create_admin_package(db: AsyncSession, values: dict, *, admin_id: int) -> dict:
    if await db.get(LibraPackage, values["slug"]):
        raise PackageAlreadyExistsError
    # A newly defined real-money offer always starts hidden. Publishing is a
    # separate, versioned action through update_admin_package.
    item = LibraPackage(**values, is_active=False, version=1)
    db.add(item)
    await db.flush()
    after = serialize_package(item)
    db.add(LibraPackageAudit(package_slug=item.slug, admin_id=admin_id, action="create", before=None, after=after))
    await db.flush()
    return after


async def update_admin_package(db: AsyncSession, slug: str, values: dict, *, admin_id: int) -> dict:
    expected = values.pop("version")
    current = await db.get(LibraPackage, slug)
    if current is None:
        raise PackageNotFoundError
    before = serialize_package(current)
    result = await db.execute(
        update(LibraPackage)
        .where(LibraPackage.slug == slug, LibraPackage.version == expected)
        .values(**values, version=expected + 1, updated_at=func.now())
    )
    if result.rowcount != 1:
        raise StalePackageVersionError
    await db.flush()
    item = await db.get(LibraPackage, slug, populate_existing=True)
    after = serialize_package(item)
    db.add(LibraPackageAudit(package_slug=slug, admin_id=admin_id, action="update", before=before, after=after))
    await db.flush()
    return after
