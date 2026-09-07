"""Turning an uploaded zip/cbz into stored pages.

The archive comes from outside, so it is treated as hostile throughout: every
rule below exists because some archive in the wild breaks it. The natural-sort
rule is the one that matters to readers rather than to the server -- a chapter
whose pages read 1, 10, 11, 2 is the classic broken manga uploader.
"""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Sequence

from PIL import Image, UnidentifiedImageError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.models.models import ChapterPage, SourceRelease
from app.services.storage import StorageBackend, get_storage

# Extension and real format both have to be in here: the extension decides what
# we are willing to look at, Pillow decides what it actually is.
ALLOWED_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif"})
# A .cbz packed by any of the usual tools carries metadata beside the pages:
# ComicInfo.xml above all, plus the credits and checksum files scanlation groups
# ship with a release. Refusing the archive over those would reject the teams'
# ordinary output, so they are skipped. An extension in neither set still stops
# the upload -- an executable inside a chapter archive is worth being loud about.
SIDECAR_EXTENSIONS = frozenset(
    {".xml", ".txt", ".nfo", ".json", ".ini", ".db", ".sfv", ".url"}
)
_CONTENT_TYPES = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
    "GIF": "image/gif",
}
# Uncompressed size a zip is allowed to expand to. Ten times the accepted
# archive size is far past any real scan and far short of what a zip bomb needs.
_EXPANSION_LIMIT_FACTOR = 10
_DIGITS = re.compile(r"(\d+)")


class UploadRejected(ValueError):
    """The archive cannot be ingested. The message is shown to the uploader."""


@dataclass(frozen=True, slots=True)
class _Entry:
    name: str
    info: zipfile.ZipInfo


def natural_key(name: str) -> tuple:
    """Sort '9.jpg' before '10.jpg'.

    Page order in a cbz is the file name order and nothing else, so the sort has
    to read the digit runs as numbers. Digits and text are tagged apart so a
    name like '2-b.jpg' never compares an int against a str.
    """
    parts = _DIGITS.split(name.lower())
    return tuple(
        (1, int(part), "") if index % 2 else (0, 0, part)
        for index, part in enumerate(parts)
    )


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return (info.external_attr >> 16) & 0o170000 == 0o120000


def _is_ignorable(name: str) -> bool:
    """Archive housekeeping, not a page: macOS resource forks and dotfiles."""
    parts = PurePosixPath(name).parts
    return "__MACOSX" in parts or any(part.startswith(".") for part in parts)


def _escapes_archive(name: str) -> bool:
    if name.startswith("/") or name.startswith("\\") or re.match(r"^[a-zA-Z]:[\\/]", name):
        return True
    normalised = name.replace("\\", "/")
    return any(part == ".." for part in PurePosixPath(normalised).parts)


def _collect_entries(archive: zipfile.ZipFile, settings: Settings) -> list[_Entry]:
    total_expanded = 0
    entries: list[_Entry] = []
    for info in archive.infolist():
        name = info.filename
        if _escapes_archive(name):
            raise UploadRejected(f"Файл «{name}» выходит за пределы архива")
        if _is_symlink(info):
            raise UploadRejected(f"«{name}» — символическая ссылка, а не страница")
        # Counted before anything is read, including for entries we skip: the
        # point is to refuse the archive before decompressing a single byte.
        total_expanded += info.file_size
        if info.is_dir() or _is_ignorable(name):
            continue
        suffix = PurePosixPath(name).suffix.lower()
        if suffix in SIDECAR_EXTENSIONS:
            continue
        if suffix not in ALLOWED_EXTENSIONS:
            raise UploadRejected(f"«{name}» — не изображение поддерживаемого формата")
        if info.file_size > settings.MAX_UPLOAD_PAGE_BYTES:
            raise UploadRejected(
                f"Страница «{name}» больше "
                f"{settings.MAX_UPLOAD_PAGE_BYTES // (1024 * 1024)} МБ"
            )
        entries.append(_Entry(name=name, info=info))

    if total_expanded > settings.MAX_UPLOAD_ARCHIVE_BYTES * _EXPANSION_LIMIT_FACTOR:
        raise UploadRejected("Архив распаковывается в подозрительно большой объём данных")
    if not entries:
        raise UploadRejected("В архиве нет страниц")
    if len(entries) > settings.MAX_UPLOAD_PAGES:
        raise UploadRejected(f"В архиве больше {settings.MAX_UPLOAD_PAGES} страниц")

    entries.sort(key=lambda entry: natural_key(entry.name))
    return entries


def _inspect(name: str, data: bytes) -> tuple[str, int, int]:
    """Believe Pillow, not the file extension."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            image_format = image.format or ""
            width, height = image.size
            # Reads the rest of the container; a truncated scan fails here
            # rather than in the reader's browser.
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise UploadRejected(f"Не удалось прочитать изображение «{name}»") from exc
    content_type = _CONTENT_TYPES.get(image_format)
    if content_type is None or not width or not height:
        raise UploadRejected(f"«{name}» — не изображение поддерживаемого формата")
    return content_type, width, height


def _storage_key(release_id: int, position: int, content_hash: str, name: str) -> str:
    suffix = PurePosixPath(name).suffix.lower()
    return f"pages/{release_id}/{position:04d}-{content_hash[:16]}{suffix}"


async def ingest_chapter_archive(
    db: AsyncSession,
    release: SourceRelease,
    archive_bytes: bytes,
    *,
    storage: StorageBackend | None = None,
    settings: Settings | None = None,
) -> list[ChapterPage]:
    """Store every page of `archive_bytes` and add its rows to `release`.

    Rows are flushed, never committed: the caller creates the release, its
    logical chapter and its mapping in the same transaction and owns the commit.
    Objects are written to storage before any row exists, so an interrupted
    upload leaves unreferenced bytes rather than rows pointing at nothing --
    orphaned objects cost disk, orphaned rows serve broken pages.
    """
    settings = settings or get_settings()
    storage = storage or get_storage()

    if len(archive_bytes) > settings.MAX_UPLOAD_ARCHIVE_BYTES:
        raise UploadRejected(
            f"Архив больше {settings.MAX_UPLOAD_ARCHIVE_BYTES // (1024 * 1024)} МБ"
        )

    try:
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zip_file:
            entries = _collect_entries(zip_file, settings)
            payloads = _read_all(zip_file, entries, settings)
    except zipfile.BadZipFile as exc:
        raise UploadRejected("Файл не является zip/cbz-архивом") from exc

    if release.id is None:
        await db.flush()

    pages: list[ChapterPage] = []
    for position, (entry, data) in enumerate(payloads):
        content_type, width, height = _inspect(entry.name, data)
        content_hash = hashlib.sha256(data).hexdigest()
        key = _storage_key(release.id, position, content_hash, entry.name)
        await storage.put(key, data, content_type)
        pages.append(ChapterPage(
            release_id=release.id,
            position=position,
            storage_key=key,
            content_hash=content_hash,
            content_type=content_type,
            byte_size=len(data),
            width=width,
            height=height,
        ))

    db.add_all(pages)
    release.pages_count = len(pages)
    await db.flush()
    return pages


def _read_all(
    zip_file: zipfile.ZipFile,
    entries: Sequence[_Entry],
    settings: Settings,
) -> list[tuple[_Entry, bytes]]:
    """Decompress, holding each entry to the size its header promised.

    The declared sizes were already summed against the expansion limit, so an
    entry that turns out larger than its header claimed is a lying archive.
    """
    payloads: list[tuple[_Entry, bytes]] = []
    for entry in entries:
        try:
            with zip_file.open(entry.info) as member:
                data = member.read(settings.MAX_UPLOAD_PAGE_BYTES + 1)
        except (RuntimeError, zipfile.BadZipFile, OSError) as exc:
            # RuntimeError is what zipfile raises for an encrypted member.
            raise UploadRejected(f"Не удалось распаковать «{entry.name}»") from exc
        if len(data) > settings.MAX_UPLOAD_PAGE_BYTES:
            raise UploadRejected(
                f"Страница «{entry.name}» больше "
                f"{settings.MAX_UPLOAD_PAGE_BYTES // (1024 * 1024)} МБ"
            )
        payloads.append((entry, data))
    return payloads
