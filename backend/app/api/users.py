from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timedelta, timezone
import hashlib
import secrets
import uuid

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.database.session import get_db
from app.core.security import (
    decode_token,
    hash_password,
    verify_password,
    create_access_token,
    create_consent_token,
    create_refresh_token,
    token_identifier_hash,
)
from app.core.auth import get_current_user
from app.core.config import get_settings
from app.models.models import ConsentChallenge, PasswordResetToken, RefreshSession, Team, TeamMember, User
from app.schemas.schemas import (
    ConsentCompletion,
    RefreshTokenRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    TeamMembershipResponse,
    Token,
    UserCreate,
    UserResponse,
    UserUpdate,
)
from app.services.legal_consents import (
    CURRENT_DOCUMENT_VERSIONS,
    add_missing_current_acceptances,
    has_current_document_acceptances,
)
from app.services.rate_limit import RateLimitUnavailable, rate_limiter
from app.services.transactional_email import deliver_password_reset

router = APIRouter()
_DUMMY_PASSWORD_HASH = hash_password("not-a-real-password")
_INVALID_LOGIN = "Неверное имя пользователя или пароль"
_INVALID_RESET = "Ссылка восстановления недействительна или устарела"
_RESET_ACCEPTED = "Если аккаунт с таким email существует, мы отправили ссылку для восстановления"


def _token_pair(user: User) -> tuple[dict, RefreshSession]:
    jti = uuid.uuid4().hex
    refresh_token = create_refresh_token(str(user.id), jti=jti)
    payload = decode_token(refresh_token)
    assert payload is not None
    session = RefreshSession(
        user_id=user.id,
        token_hash=token_identifier_hash(jti),
        expires_at=datetime.fromtimestamp(payload["exp"], tz=timezone.utc),
    )
    return {
        "access_token": create_access_token(str(user.id), session_version=user.session_version),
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
        recommendation_onboarding_pending=True,
    )
    db.add(user)
    try:
        await db.flush()
        await add_missing_current_acceptances(db, user.id)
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

    if not await has_current_document_acceptances(db, user.id):
        now = datetime.now(timezone.utc)
        await db.execute(
            update(ConsentChallenge)
            .where(ConsentChallenge.user_id == user.id, ConsentChallenge.used_at.is_(None))
            .values(used_at=now)
        )
        jti = uuid.uuid4().hex
        consent_token = create_consent_token(str(user.id), jti)
        payload = decode_token(consent_token)
        assert payload is not None
        db.add(ConsentChallenge(
            user_id=user.id,
            token_hash=token_identifier_hash(jti),
            expires_at=datetime.fromtimestamp(payload["exp"], tz=timezone.utc),
        ))
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            detail={
                "code": "document_acceptance_required",
                "consent_token": consent_token,
                "documents": CURRENT_DOCUMENT_VERSIONS,
            },
        )

    tokens, session = _token_pair(user)
    db.add(session)
    await db.commit()
    return tokens


@router.post("/consent", response_model=Token)
async def complete_consent(payload: ConsentCompletion, db: AsyncSession = Depends(get_db)):
    token_payload = decode_token(payload.consent_token)
    if (
        token_payload is None
        or token_payload.get("type") != "consent"
        or not token_payload.get("jti")
        or not token_payload.get("sub")
    ):
        raise HTTPException(status_code=401, detail="Подтверждение недействительно или устарело")

    try:
        user_id = int(token_payload["sub"])
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Подтверждение недействительно или устарело")

    challenge = (await db.execute(
        select(ConsentChallenge)
        .where(ConsentChallenge.token_hash == token_identifier_hash(token_payload["jti"]))
        .with_for_update()
    )).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    expires_at = challenge.expires_at if challenge else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if (
        challenge is None
        or challenge.user_id != user_id
        or challenge.used_at is not None
        or expires_at is None
        or expires_at <= now
    ):
        raise HTTPException(status_code=401, detail="Подтверждение недействительно или устарело")

    user = (await db.execute(
        select(User).where(User.id == user_id).with_for_update()
    )).scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Подтверждение недействительно или устарело")

    await add_missing_current_acceptances(db, user.id)
    challenge.used_at = now
    user.session_version += 1
    await db.execute(
        update(RefreshSession)
        .where(RefreshSession.user_id == user.id, RefreshSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    tokens, session = _token_pair(user)
    db.add(session)
    await db.commit()
    return tokens


@router.post("/password-reset/request", status_code=status.HTTP_202_ACCEPTED)
async def request_password_reset(
    payload: PasswordResetRequest,
    request: Request,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    if not settings.mail_enabled:
        raise HTTPException(status_code=503, detail="Восстановление пароля сейчас недоступно")

    client_identity = request.client.host if request.client else "unknown"
    email_identity = hashlib.sha256(payload.email.encode("utf-8")).hexdigest()
    try:
        ip_allowed = await rate_limiter.hit(
            "password-reset-ip",
            client_identity,
            limit=settings.PASSWORD_RESET_RATE_LIMIT,
            window_seconds=settings.PASSWORD_RESET_RATE_WINDOW_SECONDS,
        )
        email_allowed = await rate_limiter.hit(
            "password-reset-email",
            email_identity,
            limit=settings.PASSWORD_RESET_RATE_LIMIT,
            window_seconds=settings.PASSWORD_RESET_RATE_WINDOW_SECONDS,
        )
    except RateLimitUnavailable:
        raise HTTPException(status_code=503, detail="Восстановление пароля сейчас недоступно")
    if not ip_allowed or not email_allowed:
        raise HTTPException(status_code=429, detail="Слишком много запросов. Попробуйте позже")

    # Generate the same amount of secret material for known and unknown
    # addresses. The public response never reveals whether the account exists.
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    user = (await db.execute(select(User).where(User.email == payload.email))).scalar_one_or_none()
    if user and user.is_active:
        now = datetime.now(timezone.utc)
        await db.execute(
            update(PasswordResetToken)
            .where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
            .values(used_at=now)
        )
        db.add(PasswordResetToken(
            user_id=user.id,
            token_hash=token_hash,
            expires_at=now + timedelta(minutes=settings.PASSWORD_RESET_EXPIRE_MINUTES),
        ))
        await db.commit()
        # Production has a configured canonical origin. The request origin is
        # useful only in local development, where there is no public hostname.
        site_origin = settings.site_origin or str(request.base_url).rstrip("/")
        reset_url = f"{site_origin}/reset-password?token={raw_token}"
        background.add_task(deliver_password_reset, user.email, reset_url)

    return {"detail": _RESET_ACCEPTED}


@router.post("/password-reset/confirm")
async def confirm_password_reset(
    payload: PasswordResetConfirm,
    db: AsyncSession = Depends(get_db),
):
    token_hash = hashlib.sha256(payload.token.encode("utf-8")).hexdigest()
    result = await db.execute(
        select(PasswordResetToken)
        .where(PasswordResetToken.token_hash == token_hash)
        .with_for_update()
    )
    reset_token = result.scalar_one_or_none()
    now = datetime.now(timezone.utc)
    expires_at = reset_token.expires_at if reset_token else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if not reset_token or reset_token.used_at is not None or expires_at is None or expires_at <= now:
        raise HTTPException(status_code=400, detail=_INVALID_RESET)

    user = (await db.execute(select(User).where(User.id == reset_token.user_id))).scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=400, detail=_INVALID_RESET)

    user.hashed_password = hash_password(payload.password)
    user.password_changed_at = now
    reset_token.used_at = now
    await db.execute(
        update(RefreshSession)
        .where(RefreshSession.user_id == user.id, RefreshSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    await db.commit()
    return {"detail": "Пароль изменён. Теперь можно войти с новым паролем"}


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

    if (
        not user
        or not user.is_active
        or session.user_id != parsed_user_id
        or not await has_current_document_acceptances(db, parsed_user_id)
    ):
        raise HTTPException(status_code=401, detail="Недействительный refresh token")

    session.revoked_at = datetime.now(timezone.utc)
    tokens, new_session = _token_pair(user)
    db.add(new_session)
    await db.commit()
    return tokens
