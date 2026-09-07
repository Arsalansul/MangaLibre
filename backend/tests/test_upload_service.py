import io
import zipfile

import pytest
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.models.models import Base, ChapterPage, LogicalChapter, SourceRelease, Title
from app.services.upload_service import (
    UploadRejected,
    ingest_chapter_archive,
    natural_key,
)


class _RecordingStorage:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    async def put(self, key, data, content_type):
        self.objects[key] = data

    async def delete(self, keys):
        for key in keys:
            self.objects.pop(key, None)

    def public_url(self, key, *, content_hash, page_id):
        return f"https://example.org/api/uploads/pages/{page_id}/{content_hash}"


def _image(fmt="PNG", size=(4, 6)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size).save(buffer, fmt)
    return buffer.getvalue()


def _archive(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    # Deflated, like every real cbz: a stored archive could never be a zip bomb.
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for name, data in members.items():
            zip_file.writestr(name, data)
    return buffer.getvalue()


def _settings(**overrides) -> Settings:
    return Settings(SECRET_KEY="test-only", **overrides)


async def _release():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    db = factory()
    title = Title(mangadex_id="title", title="Title")
    db.add(title)
    await db.flush()
    logical = LogicalChapter(title_id=title.id, chapter_number="1")
    db.add(logical)
    await db.flush()
    release = SourceRelease(
        logical_chapter_id=logical.id,
        source_key="local",
        source_chapter_id="upload-1",
        language="ru",
    )
    db.add(release)
    await db.flush()
    return engine, db, release


def test_natural_sort_puts_page_10_after_page_9():
    names = ["10.jpg", "1.jpg", "9.jpg", "2.jpg", "cover.jpg"]

    assert sorted(names, key=natural_key) == [
        "1.jpg", "2.jpg", "9.jpg", "10.jpg", "cover.jpg",
    ]


@pytest.mark.asyncio
async def test_pages_are_stored_in_natural_order():
    engine, db, release = await _release()
    storage = _RecordingStorage()
    # Written to the archive in the order a naive uploader would sort them.
    archive = _archive({
        "chapter/10.png": _image(size=(10, 20)),
        "chapter/1.png": _image(size=(1, 2)),
        "chapter/2.png": _image(size=(2, 4)),
    })

    pages = await ingest_chapter_archive(
        db, release, archive, storage=storage, settings=_settings()
    )
    await db.commit()

    assert [page.position for page in pages] == [0, 1, 2]
    assert [(page.width, page.height) for page in pages] == [(1, 2), (2, 4), (10, 20)]
    assert release.pages_count == 3
    assert all(page.content_type == "image/png" for page in pages)
    assert set(storage.objects) == {page.storage_key for page in pages}

    stored = (await db.execute(
        select(ChapterPage).order_by(ChapterPage.position)
    )).scalars().all()
    assert [page.storage_key for page in stored] == [page.storage_key for page in pages]
    await db.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_an_entry_escaping_the_archive_is_rejected():
    engine, db, release = await _release()
    storage = _RecordingStorage()
    archive = _archive({"../../etc/evil.png": _image(), "1.png": _image()})

    with pytest.raises(UploadRejected, match="за пределы архива"):
        await ingest_chapter_archive(db, release, archive, storage=storage, settings=_settings())

    # Nothing is written before the whole archive has been vetted.
    assert storage.objects == {}
    await db.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_an_unexpected_member_is_rejected():
    engine, db, release = await _release()
    storage = _RecordingStorage()
    archive = _archive({"1.png": _image(), "payload.exe": b"MZ"})

    with pytest.raises(UploadRejected, match="не изображение"):
        await ingest_chapter_archive(db, release, archive, storage=storage, settings=_settings())

    assert storage.objects == {}
    await db.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_cbz_metadata_is_skipped_rather_than_rejected():
    """The shape a real .cbz arrives in, so it must not fail the upload."""
    engine, db, release = await _release()
    storage = _RecordingStorage()
    archive = _archive(
        {"1.png": _image(), "ComicInfo.xml": b"<ComicInfo/>", "credits.txt": b"team"}
    )

    pages = await ingest_chapter_archive(db, release, archive, storage=storage, settings=_settings())

    assert len(pages) == 1
    assert len(storage.objects) == 1
    await db.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_a_file_pillow_refuses_fails_the_upload():
    engine, db, release = await _release()
    storage = _RecordingStorage()
    # The extension says image; the bytes do not.
    archive = _archive({"1.png": _image(), "2.png": b"NOT-A-PNG" * 20})

    with pytest.raises(UploadRejected, match="прочитать изображение"):
        await ingest_chapter_archive(db, release, archive, storage=storage, settings=_settings())

    await db.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_macos_forks_and_dotfiles_are_ignored_rather_than_rejected():
    engine, db, release = await _release()
    storage = _RecordingStorage()
    archive = _archive({
        "__MACOSX/._1.png": b"resource fork",
        ".DS_Store": b"finder junk",
        "1.png": _image(),
    })

    pages = await ingest_chapter_archive(
        db, release, archive, storage=storage, settings=_settings()
    )

    assert len(pages) == 1
    await db.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_an_archive_that_expands_too_far_is_refused_before_extraction():
    engine, db, release = await _release()
    storage = _RecordingStorage()
    # Highly compressible, so the archive itself stays small while the declared
    # uncompressed size is far past the limit.
    archive = _archive({"1.png": _image(), "2.png": b"\0" * 2_000_000})

    with pytest.raises(UploadRejected, match="распаковывается"):
        await ingest_chapter_archive(
            db, release, archive, storage=storage,
            settings=_settings(MAX_UPLOAD_ARCHIVE_BYTES=100_000),
        )

    assert storage.objects == {}
    await db.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_too_many_pages_and_empty_archives_are_refused():
    engine, db, release = await _release()
    storage = _RecordingStorage()

    with pytest.raises(UploadRejected):
        await ingest_chapter_archive(
            db, release, _archive({"1.png": _image(), "2.png": _image()}),
            storage=storage, settings=_settings(MAX_UPLOAD_PAGES=1),
        )
    with pytest.raises(UploadRejected):
        await ingest_chapter_archive(
            db, release, _archive({}), storage=storage, settings=_settings()
        )
    with pytest.raises(UploadRejected):
        await ingest_chapter_archive(
            db, release, b"not a zip at all", storage=storage, settings=_settings()
        )

    await db.close()
    await engine.dispose()
