"""Authenticated avatar uploads for the personal profile."""
from __future__ import annotations

import hashlib
import io
import re
import warnings

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.users import _user_response
from app.core.auth import get_current_user
from app.database.session import get_db
from app.models.models import User
from app.schemas.schemas import UserResponse
from app.services.storage import LocalDiskStorage, StorageBackend, absolute_media_url, get_storage

router = APIRouter()

MAX_AVATAR_BYTES = 5 * 1024 * 1024
MAX_AVATAR_PIXELS = 20_000_000
MAX_AVATAR_SIDE = 1024
STORED_AVATAR_FILENAME = re.compile(r"^[0-9a-f]{16}\.webp$")


def user_avatar_key(user_id: int, filename: str) -> str:
    return f"users/{user_id}/avatar-{filename}"


def _avatar_url(storage: StorageBackend, user_id: int, key: str, filename: str) -> str:
    if isinstance(storage, LocalDiskStorage):
        return f"/api/uploads/users/{user_id}/avatar/{filename}"
    return storage.public_url(key, content_hash=filename.split(".")[0], page_id=0)


def _previous_avatar_key(user: User) -> str | None:
    filename = (user.avatar or "").rsplit("/", 1)[-1]
    if not STORED_AVATAR_FILENAME.fullmatch(filename):
        return None
    return user_avatar_key(user.id, filename)


def _prepare_avatar(data: bytes) -> tuple[bytes, str]:
    """Decode and rewrite the image to strip metadata and trailing payloads."""
    if not data:
        raise HTTPException(status_code=400, detail="Файл пуст")
    if len(data) > MAX_AVATAR_BYTES:
        raise HTTPException(status_code=400, detail="Изображение больше 5 МБ")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as source:
                if source.width <= 0 or source.height <= 0 or source.width * source.height > MAX_AVATAR_PIXELS:
                    raise HTTPException(status_code=400, detail="Слишком большое разрешение изображения")
                source.seek(0)
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail((MAX_AVATAR_SIDE, MAX_AVATAR_SIDE), Image.Resampling.LANCZOS)
                output = io.BytesIO()
                image.save(output, "WEBP", quality=88, method=6)
    except HTTPException:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning, UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise HTTPException(status_code=400, detail="Не удалось прочитать изображение") from exc
    sanitized = output.getvalue()
    filename = f"{hashlib.sha256(sanitized).hexdigest()[:16]}.webp"
    return sanitized, filename


async def _response(db: AsyncSession, user: User, storage: StorageBackend) -> UserResponse:
    response = await _user_response(db, user)
    response.avatar = absolute_media_url(response.avatar, storage)
    return response


@router.post("/me/avatar", response_model=UserResponse)
async def upload_avatar(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    data = await file.read(MAX_AVATAR_BYTES + 1)
    sanitized, filename = _prepare_avatar(data)
    key = user_avatar_key(current_user.id, filename)
    await storage.put(key, sanitized, "image/webp")

    previous = _previous_avatar_key(current_user)
    current_user.avatar = _avatar_url(storage, current_user.id, key, filename)
    try:
        await db.commit()
    except Exception:
        await storage.delete([key])
        raise
    if previous and previous != key:
        await storage.delete([previous])
    return await _response(db, current_user, storage)


@router.delete("/me/avatar", response_model=UserResponse)
async def remove_avatar(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    previous = _previous_avatar_key(current_user)
    current_user.avatar = None
    await db.commit()
    if previous:
        await storage.delete([previous])
    return await _response(db, current_user, storage)
