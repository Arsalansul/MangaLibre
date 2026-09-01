from datetime import timedelta

import pytest
from pydantic import ValidationError

from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.schemas.schemas import UserCreate, UserUpdate


def test_user_registration_normalizes_identity() -> None:
    data = UserCreate(username="  Reader_1  ", email="READER@Example.COM", password="correct horse")
    assert data.username == "Reader_1"
    assert data.email == "reader@example.com"


@pytest.mark.parametrize("username", ["ab", "reader name", "reader/one", "x" * 33])
def test_user_registration_rejects_invalid_username(username: str) -> None:
    with pytest.raises(ValidationError):
        UserCreate(username=username, email="reader@example.com", password="correct horse")


@pytest.mark.parametrize("password", ["short", " " * 8, "я" * 37, "a" * 73])
def test_user_registration_rejects_invalid_or_oversized_password(password: str) -> None:
    with pytest.raises(ValidationError):
        UserCreate(username="reader", email="reader@example.com", password=password)


def test_bcrypt_never_silently_truncates_password() -> None:
    with pytest.raises(ValueError):
        hash_password("a" * 73)
    assert not verify_password("a" * 73, hash_password("safe password"))


def test_password_hash_round_trip() -> None:
    hashed = hash_password("correct horse")
    assert verify_password("correct horse", hashed)
    assert not verify_password("wrong password", hashed)


def test_access_and_refresh_tokens_have_distinct_types_and_refresh_jti() -> None:
    access = decode_token(create_access_token("42", timedelta(minutes=5)))
    refresh = decode_token(create_refresh_token("42", timedelta(minutes=5)))
    assert access and access["type"] == "access" and access["jti"]
    assert refresh and refresh["type"] == "refresh" and refresh["jti"]
    assert access["sub"] == refresh["sub"] == "42"


def test_update_validation_matches_registration_identity_rules() -> None:
    update = UserUpdate(username=" Reader.2 ", email="NEW@Example.COM")
    assert update.username == "Reader.2"
    assert update.email == "new@example.com"
    with pytest.raises(ValidationError):
        UserUpdate(username="bad name")
