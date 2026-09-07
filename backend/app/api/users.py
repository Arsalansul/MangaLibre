from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timezone
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.database.session import get_db
from app.core.security import (
    decode_token,
    hash_password,
    verify_password,
    create_access_token,
    create_refresh_token,
    token_identifier_hash,
)
from app.core.auth import get_current_user
from app.models.models import RefreshSession, Team, TeamMember, User
from app.schemas.schemas import (
    RefreshTokenRequest,
    TeamMembershipResponse,
    Token,
    UserCreate,
    UserResponse,
    UserUpdate,
)

router = APIRouter()
_DUMMY_PASSWORD_HASH = hash_password("not-a-real-password")
_INVALID_LOGIN = "Неверное имя пользователя или пароль"


def _token_pair(user_id: int) -> tuple[dict, RefreshSession]:
    jti = uuid.uuid4().hex
    refresh_token = create_refresh_token(str(user_id), jti=jti)
    payload = decode_token(refresh_token)
    assert payload is not None
    session = RefreshSession(
        user_id=user_id,
        token_hash=token_identifier_hash(jti),
        expires_at=datetime.fromtimestamp(payload["exp"], tz=timezone.utc),
    )
    return {
        "access_token": create_access_token(str(user_id)),
        "refresh_token": refresh_token,
        "token_type": "bearer",
    }, session


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(user_data: UserCreate, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.username == user_data.username))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Имя пользователя уже занято")

    # Check if email exists
    result = await db.execute(select(User).where(User.email == user_data.email))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Email уже зарегистрирован")

    user = User(
        username=user_data.username,
        email=user_data.email,
        hashed_password=hash_password(user_data.password),
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=400, detail="Имя пользователя или email уже зарегистрированы")
    await db.refresh(user)
    return user


@router.post("/login", response_model=Token)
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(User).where(User.username == form_data.username))
    user = result.scalar_one_or_none()

    password_valid = verify_password(form_data.password, user.hashed_password if user else _DUMMY_PASSWORD_HASH)
    # Keep the response identical for unknown, disabled, and wrong-password accounts.
    if not user or not password_valid or not user.is_active:
        raise HTTPException(status_code=401, detail=_INVALID_LOGIN, headers={"WWW-Authenticate": "Bearer"})

    tokens, session = _token_pair(user.id)
    db.add(session)
    await db.commit()
    return tokens


async def _user_response(db: AsyncSession, user: User) -> UserResponse:
    """Membership rows are the only marker of a translator account.

    They are read here rather than kept as a flag on User so the two can never
    disagree, which is also why the header asks this endpoint about them.
    """
    rows = (await db.execute(
        select(Team.id, Team.slug, Team.name, TeamMember.role)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .where(TeamMember.user_id == user.id)
        .order_by(Team.name)
    )).all()
    response = UserResponse.model_validate(user)
    response.teams = [
        TeamMembershipResponse(id=team_id, slug=slug, name=name, role=role)
        for team_id, slug, name, role in rows
    ]
    return response


@router.get("/me", response_model=UserResponse)
async def get_me(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await _user_response(db, current_user)


@router.put("/me", response_model=UserResponse)
async def update_me(
    update_data: UserUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if update_data.username and update_data.username != current_user.username:
        result = await db.execute(select(User).where(User.username == update_data.username))
        existing = result.scalar_one_or_none()
        if existing and existing.id != current_user.id:
            raise HTTPException(status_code=400, detail="Имя пользователя уже занято")
        current_user.username = update_data.username

    if update_data.email and update_data.email != current_user.email:
        result = await db.execute(select(User).where(User.email == update_data.email))
        existing = result.scalar_one_or_none()
        if existing and existing.id != current_user.id:
            raise HTTPException(status_code=400, detail="Email уже зарегистрирован")
        current_user.email = update_data.email

    if update_data.avatar:
        current_user.avatar = update_data.avatar

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=400, detail="Имя пользователя или email уже зарегистрированы")
    await db.refresh(current_user)
    return await _user_response(db, current_user)


@router.post("/refresh", response_model=Token)
async def refresh_token(request: RefreshTokenRequest, db: AsyncSession = Depends(get_db)):
    refresh_token_value = request.refresh_token
    payload = decode_token(refresh_token_value)
    if payload is None or payload.get("type") != "refresh" or not payload.get("jti"):
        raise HTTPException(status_code=401, detail="Недействительный refresh token")

    user_id = payload.get("sub")
    try:
        parsed_user_id = int(user_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Недействительный refresh token")

    session_result = await db.execute(
        select(RefreshSession)
        .where(RefreshSession.token_hash == token_identifier_hash(payload["jti"]))
        .with_for_update()
    )
    session = session_result.scalar_one_or_none()
    expires_at = session.expires_at if session else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if not session or session.revoked_at is not None or expires_at is None or expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Недействительный refresh token")

    result = await db.execute(select(User).where(User.id == parsed_user_id))
    user = result.scalar_one_or_none()

    if not user or not user.is_active or session.user_id != parsed_user_id:
        raise HTTPException(status_code=401, detail="Недействительный refresh token")

    session.revoked_at = datetime.now(timezone.utc)
    tokens, new_session = _token_pair(user.id)
    db.add(new_session)
    await db.commit()
    return tokens
