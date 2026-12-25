from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user, get_optional_user
from app.core.config import get_settings
from app.database.session import get_db
from app.models.models import LibraPayment, User
from app.schemas.schemas import (
    ReadingRewardResponse,
    WalletBalanceResponse,
    WalletHistoryResponse,
    WalletTransactionResponse,
    AvatarFrameShopResponse,
    AvatarFrameEquipRequest,
    AvatarFramePurchaseRequest,
    LibraCheckoutRequest,
    LibraCheckoutResponse,
    LibraPackageResponse,
    LibraPaymentResponse,
    LibraShopResponse,
)
from app.services.reading_streak import record_completion
from app.services.wallet import (
    claim_reading_reward,
    daily_earned,
    get_balance,
    list_operations,
    total_balance,
)
from app.services.avatar_frames import (
    AlreadyOwnedError, InsufficientBalanceError, UnknownFrameError, UnsupportedRendererError,
    equip_frame, frame_shop, purchase_frame,
)
from app.services.libra_payments import (
    PaymentConfigurationError,
    PaymentValidationError,
    create_checkout,
    list_packages,
    settle_payment,
    verify_callback,
)

router = APIRouter()


def _payment_response(payment: LibraPayment) -> LibraPaymentResponse:
    settings = get_settings()
    return LibraPaymentResponse(
        id=payment.id,
        package_slug=payment.package_slug,
        package_name=payment.package_name,
        libra_amount=payment.libra_amount,
        price_kopecks=payment.price_kopecks,
        currency=payment.currency,
        status=payment.status,
        test_mode=settings.ROBOKASSA_TEST_MODE,
        created_at=payment.created_at,
        paid_at=payment.paid_at,
    )


@router.get("", response_model=WalletBalanceResponse)
async def wallet_summary(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    balance = await get_balance(db, current_user.id)
    earned_today = await daily_earned(
        db, current_user.id, datetime.now(timezone.utc).date()
    )
    return WalletBalanceResponse(
        balance=total_balance(balance),
        earned=balance.earned_balance if balance else 0,
        purchased=balance.purchased_balance if balance else 0,
        bonus=balance.bonus_balance if balance else 0,
        daily_earned=earned_today,
        daily_limit=settings.LIBRA_DAILY_REWARD_LIMIT,
        rewards_enabled=settings.LIBRA_REWARDS_ENABLED,
    )


@router.get("/shop", response_model=LibraShopResponse)
async def libra_shop(
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    # The catalogue is public so buyers and payment-provider moderators can
    # inspect the actual offer before creating an account. Checkout remains a
    # separate authenticated endpoint and still obeys the purchase kill switch.
    packages = await list_packages(db)
    return LibraShopResponse(
        enabled=settings.libra_purchases_enabled,
        test_mode=settings.ROBOKASSA_TEST_MODE,
        packages=[LibraPackageResponse.model_validate(package, from_attributes=True) for package in packages],
    )


@router.post("/payments", response_model=LibraCheckoutResponse, status_code=201)
async def start_libra_payment(
    payload: LibraCheckoutRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        checkout = await create_checkout(db, user=current_user, package_slug=payload.package_slug)
    except LookupError:
        raise HTTPException(status_code=404, detail="Пакет Либр не найден")
    except PaymentConfigurationError:
        raise HTTPException(status_code=503, detail="Покупка Либр пока недоступна")
    await db.commit()
    await db.refresh(checkout.payment)
    return LibraCheckoutResponse(
        payment=_payment_response(checkout.payment), payment_url=checkout.payment_url
    )


@router.get("/payments/{payment_id}", response_model=LibraPaymentResponse)
async def get_libra_payment(
    payment_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    payment = await db.get(LibraPayment, payment_id)
    if payment is None or payment.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Платёж не найден")
    return _payment_response(payment)


@router.api_route("/payments/robokassa/result", methods=["GET", "POST"], response_class=PlainTextResponse)
async def robokassa_result(request: Request, db: AsyncSession = Depends(get_db)):
    values = dict(request.query_params)
    if request.method == "POST":
        values.update(dict(await request.form()))
    out_sum = str(values.get("OutSum", ""))
    inv_id = str(values.get("InvId", ""))
    signature = str(values.get("SignatureValue", ""))
    try:
        verify_callback(out_sum=out_sum, inv_id=inv_id, signature=signature)
        payment_id = int(inv_id)
        await settle_payment(
            db,
            payment_id=payment_id,
            out_sum=out_sum,
            provider_operation_id=values.get("OpKey"),
        )
        await db.commit()
    except (PaymentConfigurationError, PaymentValidationError, LookupError, ValueError):
        await db.rollback()
        raise HTTPException(status_code=400, detail="Некорректное уведомление Robokassa")
    return PlainTextResponse(f"OK{payment_id}")


@router.get("/avatar-frames", response_model=AvatarFrameShopResponse)
async def avatar_frame_shop(current_user: User | None = Depends(get_optional_user), db: AsyncSession = Depends(get_db)):
    return await frame_shop(db, current_user.id if current_user else None)


@router.post("/avatar-frames/{slug}/purchase", response_model=AvatarFrameShopResponse)
async def buy_avatar_frame(payload: AvatarFramePurchaseRequest, slug: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    try:
        result = await purchase_frame(
            db, current_user.id, slug,
            render_key=payload.render_key,
            render_version=payload.render_version,
            asset_hash=payload.asset_hash,
        )
        await db.commit()
        return result
    except UnknownFrameError:
        raise HTTPException(status_code=404, detail="Рамка не найдена")
    except AlreadyOwnedError:
        raise HTTPException(status_code=409, detail="Рамка уже куплена")
    except InsufficientBalanceError:
        raise HTTPException(status_code=409, detail="Недостаточно Либр")
    except UnsupportedRendererError:
        raise HTTPException(status_code=409, detail="Версия рамки не поддерживается клиентом")


@router.put("/avatar-frames/active", response_model=AvatarFrameShopResponse)
async def select_avatar_frame(payload: AvatarFrameEquipRequest, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    try:
        result = await equip_frame(db, current_user.id, payload.slug)
        await db.commit()
        return result
    except UnknownFrameError:
        raise HTTPException(status_code=404, detail="Рамка не найдена")
    except PermissionError:
        raise HTTPException(status_code=403, detail="Сначала купите рамку")


@router.get("/transactions", response_model=WalletHistoryResponse)
async def wallet_transactions(
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    total, operations = await list_operations(
        db, current_user.id, offset=offset, limit=limit
    )
    return WalletHistoryResponse(
        items=[
            WalletTransactionResponse(
                id=operation.id,
                kind=operation.kind,
                bucket=operation.entries[0].bucket if len(operation.entries) == 1 else "mixed",
                amount=sum(entry.amount for entry in operation.entries),
                entries=[
                    {"bucket": entry.bucket, "amount": entry.amount}
                    for entry in operation.entries
                ],
                balance_after=operation.balance_after,
                reference_type=operation.reference_type,
                reference_id=operation.reference_id,
                details=operation.details or {},
                created_at=operation.created_at,
            )
            for operation in operations
        ],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post(
    "/reading-rewards/{logical_chapter_id}", response_model=ReadingRewardResponse
)
async def complete_chapter_for_reward(
    logical_chapter_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    completed_at = datetime.now(timezone.utc)
    try:
        result = await claim_reading_reward(
            db, user_id=current_user.id, logical_chapter_id=logical_chapter_id, now=completed_at
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="Глава не найдена")
    await record_completion(db, current_user.id, logical_chapter_id, completed_at.date())
    await db.commit()
    return ReadingRewardResponse(**result.__dict__)
