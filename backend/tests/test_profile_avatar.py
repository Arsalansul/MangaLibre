import io

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import profile_avatar as avatar_api
from app.api.profile_avatar import remove_avatar, upload_avatar
from app.api.uploads import get_user_avatar_bytes
from app.models.models import Base, User
from app.services.storage import IMMUTABLE_CACHE_CONTROL, LocalDiskStorage


def _image(image_format: str = "PNG", size: tuple[int, int] = (40, 60)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (80, 120, 160)).save(buffer, image_format)
    return buffer.getvalue()


def _upload(data: bytes, filename: str = "avatar.png") -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=filename, size=len(data))


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.mark.asyncio
async def test_avatar_is_sanitized_stored_and_served(tmp_path) -> None:
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://reader.example")
    try:
        async with factory() as db:
            user = User(username="reader", email="reader@example.com", hashed_password="x")
            db.add(user)
            await db.commit()

            source = _image() + b"untrusted trailing payload"
            response = await upload_avatar(_upload(source, "../../avatar.exe"), user, db, storage)

            assert response.avatar.startswith(
                f"https://reader.example/api/uploads/users/{user.id}/avatar/"
            )
            assert response.avatar.endswith(".webp")
            filename = response.avatar.rsplit("/", 1)[-1]
            served = await get_user_avatar_bytes(user.id, filename, storage)
            assert served.media_type == "image/webp"
            assert served.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
            assert b"untrusted trailing payload" not in served.body
            with Image.open(io.BytesIO(served.body)) as stored:
                assert stored.format == "WEBP"
                assert stored.size == (40, 60)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_replacing_and_removing_avatar_reclaims_old_object(tmp_path) -> None:
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="http://localhost:8000")
    try:
        async with factory() as db:
            user = User(username="reader", email="reader@example.com", hashed_password="x")
            db.add(user)
            await db.commit()

            first = await upload_avatar(_upload(_image(size=(20, 30))), user, db, storage)
            first_name = first.avatar.rsplit("/", 1)[-1]
            first_path = storage.path_for(avatar_api.user_avatar_key(user.id, first_name))
            assert first_path.exists()

            second = await upload_avatar(_upload(_image(size=(31, 20))), user, db, storage)
            second_name = second.avatar.rsplit("/", 1)[-1]
            second_path = storage.path_for(avatar_api.user_avatar_key(user.id, second_name))
            assert not first_path.exists()
            assert second_path.exists()

            removed = await remove_avatar(user, db, storage)
            assert removed.avatar is None
            assert user.avatar is None
            assert not second_path.exists()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("data", [b"", b"not an image", b"x" * (avatar_api.MAX_AVATAR_BYTES + 1)])
async def test_invalid_avatar_is_rejected_without_mutating_user(tmp_path, data: bytes) -> None:
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="http://localhost:8000")
    try:
        async with factory() as db:
            user = User(username="reader", email="reader@example.com", hashed_password="x")
            db.add(user)
            await db.commit()
            with pytest.raises(HTTPException) as error:
                await upload_avatar(_upload(data), user, db, storage)
            assert error.value.status_code == 400
            assert user.avatar is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_avatar_pixel_limit_is_enforced(tmp_path, monkeypatch) -> None:
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="http://localhost:8000")
    monkeypatch.setattr(avatar_api, "MAX_AVATAR_PIXELS", 100)
    try:
        async with factory() as db:
            user = User(username="reader", email="reader@example.com", hashed_password="x")
            db.add(user)
            await db.commit()
            with pytest.raises(HTTPException) as error:
                await upload_avatar(_upload(_image(size=(11, 10))), user, db, storage)
            assert error.value.detail == "Слишком большое разрешение изображения"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_avatar_serve_route_rejects_uncontrolled_filename(tmp_path) -> None:
    storage = LocalDiskStorage(tmp_path, public_origin="http://localhost:8000")
    with pytest.raises(HTTPException) as error:
        await get_user_avatar_bytes(1, "../../secret.webp", storage)
    assert error.value.status_code == 404
