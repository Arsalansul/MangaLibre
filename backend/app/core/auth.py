from datetime import timezone
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database.session import get_db
from app.core.security import decode_token
from app.models.models import User
from app.services.legal_consents import has_current_document_acceptances

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/users/login")
# For routes open to everyone that are simply worth more when they can name who
# asked. `auto_error=False` turns a missing or malformed Authorization header
# into None instead of a 401, so one endpoint serves a reader and a visitor.
optional_oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/users/login", auto_error=False)


def _issued_before_password_change(payload: dict, user: User) -> bool:
    changed_at = user.password_changed_at
    if changed_at is None:
        return False
    if changed_at.tzinfo is None:
        changed_at = changed_at.replace(tzinfo=timezone.utc)
    issued_at = payload.get("iat")
    return not isinstance(issued_at, (int, float)) or issued_at < changed_at.timestamp()


async def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Не удалось подтвердить учетные данные",
        headers={"WWW-Authenticate": "Bearer"},
    )

    payload = decode_token(token)
    if payload is None or payload.get("type") != "access":
        raise credentials_exception

    user_id = payload.get("sub")
    if user_id is None:
        raise credentials_exception

    try:
        parsed_user_id = int(user_id)
    except (TypeError, ValueError):
        raise credentials_exception
    result = await db.execute(select(User).where(User.id == parsed_user_id))
    user = result.scalar_one_or_none()
    if (
        user is None
        or not user.is_active
        or payload.get("session_version") != user.session_version
        or _issued_before_password_change(payload, user)
        or not await has_current_document_acceptances(db, user.id)
    ):
        raise credentials_exception

    return user


async def get_optional_user(
    token: Optional[str] = Depends(optional_oauth2_scheme),
    db: AsyncSession = Depends(get_db),
) -> Optional[User]:
    """The signed-in user, or None. Never raises on a bad token.

    Every failure collapses to None on purpose: a visitor with an expired token
    is a visitor, and refusing the request would make an anonymous endpoint fail
    for exactly the people whose session quietly ran out.
    """
    if not token:
        return None

    payload = decode_token(token)
    if payload is None or payload.get("type") != "access":
        return None

    try:
        parsed_user_id = int(payload.get("sub"))
    except (TypeError, ValueError):
        return None

    result = await db.execute(select(User).where(User.id == parsed_user_id))
    user = result.scalar_one_or_none()
    if (
        user is None
        or not user.is_active
        or payload.get("session_version") != user.session_version
        or _issued_before_password_change(payload, user)
        or not await has_current_document_acceptances(db, user.id)
    ):
        return None
    return user


async def get_current_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав",
        )
    return user
