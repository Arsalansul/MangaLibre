"""The archive half and the row half, which no longer meet.

`ingest_chapter_archive` used to do both: unpack, put every page in the bucket,
write the rows, all on the caller's session. That is why a chapter upload held
a pooled connection for the whole trip to storage. It is now
`store_chapter_pages`, which takes no session, and `record_chapter_pages`,
which takes no storage -- and most of the tests below need neither a database
nor a release, because the rules they pin are about the archive.
"""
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
    natural_key,
    record_chapter_pages,
    storage_key,
    store_chapter_pages,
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


async def _store(archive: bytes, storage, **settings):
    """Every call here uses one prefix; only the row half cares which."""
    return await store_chapter_pages(
        archive, "upload-1", storage=storage, settings=_settings(**settings)
    )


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


def test_every_page_of_one_upload_lands_under_one_prefix():
    """The prefix is the whole reason this function is not private.

    `upload_chapter` has no release id when it calls it -- that is what lets
    the bytes be written outside a transaction -- so it passes the uuid it is
    about to store instead. `add_release_pages` passes the release's own id.
    What must never happen is one chapter split across two prefixes.
    """
    keys = [storage_key("abc", position, "f" * 64, "p.PNG") for position in (0, 11)]

    assert keys == ["pages/abc/0000-ffffffffffffffff.png",
                    "pages/abc/0011-ffffffffffffffff.png"]


@pytest.mark.asyncio
async def test_pages_are_stored_in_natural_order():
    storage = _RecordingStorage()
    # Written to the archive in the order a naive uploader would sort them.
    archive = _archive({
        "chapter/10.png": _image(size=(10, 20)),
        "chapter/1.png": _image(size=(1, 2)),
        "chapter/2.png": _image(size=(2, 4)),
    })

    stored = await _store(archive, storage)

    assert [page.position for page in stored] == [0, 1, 2]
    assert [(page.width, page.height) for page in stored] == [(1, 2), (2, 4), (10, 20)]
    assert all(page.content_type == "image/png" for page in stored)
    assert set(storage.objects) == {page.storage_key for page in stored}


@pytest.mark.asyncio
async def test_the_rows_repeat_what_was_stored_and_count_it():
    """The row half, and the only test here that needs a database at all."""
    engine, db, release = await _release()
    storage = _RecordingStorage()
    archive = _archive({"1.png": _image(), "2.png": _image(size=(8, 8))})

    stored = await _store(archive, storage)
    pages = await record_chapter_pages(db, release, stored)
    await db.commit()

    assert release.pages_count == 2
    assert [page.storage_key for page in pages] == [p.storage_key for p in stored]
    rows = (await db.execute(
        select(ChapterPage).order_by(ChapterPage.position)
    )).scalars().all()
    assert [(row.position, row.storage_key, row.byte_size) for row in rows] == [
        (page.position, page.storage_key, page.byte_size) for page in stored
    ]
    await db.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_the_rows_are_flushed_rather_than_committed():
    """What lets the caller's error path undo a half-written chapter.

    `upload_chapter` creates the logical chapter, the release and these rows
    in one transaction and rolls all of it back when the insert loses a race
    for the chapter number. A commit in here would leave pages behind,
    pointing at a release that no longer exists.
    """
    engine, db, release = await _release()
    storage = _RecordingStorage()

    stored = await _store(_archive({"1.png": _image()}), storage)
    await record_chapter_pages(db, release, stored)
    await db.rollback()

    assert (await db.execute(select(ChapterPage))).scalars().all() == []
    await db.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_an_entry_escaping_the_archive_is_rejected():
    storage = _RecordingStorage()
    archive = _archive({"../../etc/evil.png": _image(), "1.png": _image()})

    with pytest.raises(UploadRejected, match="за пределы архива"):
        await _store(archive, storage)

    # Nothing is written before the whole archive has been vetted.
    assert storage.objects == {}


@pytest.mark.asyncio
async def test_an_unexpected_member_is_rejected():
    storage = _RecordingStorage()
    archive = _archive({"1.png": _image(), "payload.exe": b"MZ"})

    with pytest.raises(UploadRejected, match="не изображение"):
        await _store(archive, storage)

    assert storage.objects == {}


@pytest.mark.asyncio
async def test_cbz_metadata_is_skipped_rather_than_rejected():
    """The shape a real .cbz arrives in, so it must not fail the upload."""
    storage = _RecordingStorage()
    archive = _archive(
        {"1.png": _image(), "ComicInfo.xml": b"<ComicInfo/>", "credits.txt": b"team"}
    )

    stored = await _store(archive, storage)

    assert len(stored) == 1
    assert len(storage.objects) == 1


@pytest.mark.asyncio
async def test_a_file_pillow_refuses_fails_the_upload():
    storage = _RecordingStorage()
    # The extension says image; the bytes do not.
    archive = _archive({"1.png": _image(), "2.png": b"NOT-A-PNG" * 20})

    with pytest.raises(UploadRejected, match="прочитать изображение"):
        await _store(archive, storage)


@pytest.mark.asyncio
async def test_macos_forks_and_dotfiles_are_ignored_rather_than_rejected():
    storage = _RecordingStorage()
    archive = _archive({
        "__MACOSX/._1.png": b"resource fork",
        ".DS_Store": b"finder junk",
        "1.png": _image(),
    })

    stored = await _store(archive, storage)

    assert len(stored) == 1


@pytest.mark.asyncio
async def test_an_archive_that_expands_too_far_is_refused_before_extraction():
    storage = _RecordingStorage()
    # Highly compressible, so the archive itself stays small while the declared
    # uncompressed size is far past the limit.
    archive = _archive({"1.png": _image(), "2.png": b"\0" * 2_000_000})

    with pytest.raises(UploadRejected, match="распаковывается"):
        await _store(archive, storage, MAX_UPLOAD_ARCHIVE_BYTES=100_000)

    assert storage.objects == {}


@pytest.mark.asyncio
async def test_too_many_pages_and_empty_archives_are_refused():
    storage = _RecordingStorage()

    with pytest.raises(UploadRejected):
        await _store(
            _archive({"1.png": _image(), "2.png": _image()}), storage,
            MAX_UPLOAD_PAGES=1,
        )
    with pytest.raises(UploadRejected):
        await _store(_archive({}), storage)
    with pytest.raises(UploadRejected):
        await _store(b"not a zip at all", storage)
