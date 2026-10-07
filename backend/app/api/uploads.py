"""Serving the bytes this site stores itself.

Only the local-disk backend needs these routes: an S3 bucket hands out its own
URLs and never sends a reader here. The hash in the path is the whole point --
it makes the address change with the bytes, which is what lets the response be
cached forever, unlike every borrowed page image on this site.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Response

from app.api.teams import STORED_IMAGE_FILENAME, team_image_key, title_cover_key
from app.api.profile_avatar import STORED_AVATAR_FILENAME, user_avatar_key
from app.database.session import async_session
from app.models.models import ChapterPage
from app.services.storage import IMMUTABLE_CACHE_CONTROL, LocalDiskStorage, StorageBackend, get_storage

router = APIRouter()

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_STORED_IMAGE_TYPES = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}


def _local(storage: StorageBackend) -> LocalDiskStorage:
    if not isinstance(storage, LocalDiskStorage):
        raise HTTPException(status_code=404, detail="Not found")
    return storage


async def _serve(storage: LocalDiskStorage, key: str, content_type: str) -> Response:
    try:
        data = await storage.read(key)
    except (FileNotFoundError, IsADirectoryError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Not found") from exc
    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": IMMUTABLE_CACHE_CONTROL},
    )


@router.get("/pages/{page_id}/{content_hash}")
async def get_page_bytes(
    page_id: int,
    content_hash: str,
    storage: StorageBackend = Depends(get_storage),
):
    """One row, then the file -- and not the two at once.

    No `Depends(get_db)`, for the reason `get_source_release_pages` has none
    (app/api/catalog.py): a session holds its pooled connection from its first
    query until the transaction ends, so reading the row through a
    request-scoped session would keep that connection for the whole disk read
    as well. This is the busiest route in the file -- every page of every
    chapter a team uploaded here -- and the one a reader is waiting on, so it
    is also where holding a slot costs the most. Nothing else in the request
    touches the database, which is what makes the short read possible.
    """
    disk = _local(storage)
    if not _HEX64.match(content_hash):
        raise HTTPException(status_code=404, detail="Not found")
    async with async_session() as db:
        page = await db.get(ChapterPage, page_id)
        # A stale hash must never be answered with the current bytes: the path
        # is the cache key, so doing that would pin the wrong image at that
        # address forever.
        if page is None or page.content_hash != content_hash:
            raise HTTPException(status_code=404, detail="Not found")
        key, content_type = page.storage_key, page.content_type
    return await _serve(disk, key, content_type)


@router.get("/teams/{team_id}/{kind}/{filename}")
async def get_team_image_bytes(
    team_id: int,
    kind: str,
    filename: str,
    storage: StorageBackend = Depends(get_storage),
):
    """Avatars and banners, addressed the same content-hash way pages are."""
    disk = _local(storage)
    if kind not in ("avatar", "banner") or not STORED_IMAGE_FILENAME.match(filename):
        raise HTTPException(status_code=404, detail="Not found")
    content_type = _STORED_IMAGE_TYPES[f".{filename.rsplit('.', 1)[1]}"]
    return await _serve(disk, team_image_key(team_id, kind, filename), content_type)


@router.get("/users/{user_id}/avatar/{filename}")
async def get_user_avatar_bytes(
    user_id: int,
    filename: str,
    storage: StorageBackend = Depends(get_storage),
):
    disk = _local(storage)
    if not STORED_AVATAR_FILENAME.fullmatch(filename):
        raise HTTPException(status_code=404, detail="Not found")
    return await _serve(disk, user_avatar_key(user_id, filename), "image/webp")


@router.get("/titles/{title_id}/cover/{filename}")
async def get_title_cover_bytes(
    title_id: int,
    filename: str,
    storage: StorageBackend = Depends(get_storage),
):
    """The cover of a title a team brought in, mirrored here rather than hotlinked."""
    disk = _local(storage)
    if not STORED_IMAGE_FILENAME.match(filename):
        raise HTTPException(status_code=404, detail="Not found")
    content_type = _STORED_IMAGE_TYPES[f".{filename.rsplit('.', 1)[1]}"]
    return await _serve(disk, title_cover_key(title_id, filename), content_type)
