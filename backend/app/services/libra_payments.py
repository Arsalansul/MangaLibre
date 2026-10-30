"""Robokassa payment boundary for purchased Libra.

The browser never chooses a price and never credits a wallet. A durable order
stores the package snapshot; only a signed ResultURL callback can settle it.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import md5
import hmac
import json
from urllib.parse import quote, urlencode

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.models import (
    LibraPackage,
    LibraPayment,
    User,
    WalletBalance,
    WalletEntry,
    WalletOperation,
)
from app.services.wallet import total_balance


class PaymentConfigurationError(RuntimeError):
    pass


class PaymentValidationError(ValueError):
    pass


@dataclass(frozen=True)
class Checkout:
    payment: LibraPayment
    payment_url: str


def rubles(kopecks: int) -> str:
    return f"{Decimal(kopecks) / 100:.2f}"


def _digest(value: str) -> str:
    return md5(value.encode("utf-8"), usedforsecurity=False).hexdigest()


def _receipt(payment: LibraPayment) -> str:
    return json.dumps(
        {
            "items": [{
                "name": f"Цифровой пакет MangaLibre: {payment.package_name}"[:128],
                "quantity": 1,
                "sum": float(Decimal(payment.price_kopecks) / 100),
                "payment_method": "full_payment",
                "payment_object": "service",
                "tax": "none",
            }]
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


async def list_packages(db: AsyncSession) -> list[LibraPackage]:
    return list((await db.scalars(
        select(LibraPackage)
        .where(LibraPackage.is_active.is_(True))
        .order_by(LibraPackage.sort_order, LibraPackage.price_kopecks)
    )).all())


async def create_checkout(
    db: AsyncSession, *, user: User, package_slug: str
) -> Checkout:
    settings = get_settings()
    if not settings.libra_purchases_enabled:
        raise PaymentConfigurationError("robokassa_not_configured")
    package = await db.get(LibraPackage, package_slug)
    if package is None or not package.is_active:
        raise LookupError("package_not_found")

    payment = LibraPayment(
        user_id=user.id,
        package_slug=package.slug,
        package_name=package.name_ru,
        libra_amount=package.libra_amount,
        price_kopecks=package.price_kopecks,
        customer_email=user.email,
    )
    db.add(payment)
    await db.flush()

    amount = rubles(payment.price_kopecks)
    receipt = _receipt(payment)
    signature = _digest(
        f"{settings.ROBOKASSA_MERCHANT_LOGIN}:{amount}:{payment.id}:"
        f"{receipt}:{settings.ROBOKASSA_PASSWORD1}"
    )
    params = {
        "MerchantLogin": settings.ROBOKASSA_MERCHANT_LOGIN,
        "OutSum": amount,
        "InvId": str(payment.id),
        "Description": f"{payment.libra_amount} Libra for MangaLibre",
        "SignatureValue": signature,
        "Email": payment.customer_email,
        "Receipt": receipt,
        "Culture": "ru",
        "IsTest": "1" if settings.ROBOKASSA_TEST_MODE else "0",
    }
    # Receipt is signed as raw minimized JSON and URL-encoded only for
    # transport. Robokassa rejects a signature calculated over its encoded
    # representation with error 29.
    query = urlencode(params, quote_via=quote)
    return Checkout(payment, f"{settings.ROBOKASSA_PAYMENT_URL}?{query}")


def verify_callback(*, out_sum: str, inv_id: str, signature: str) -> None:
    settings = get_settings()
    # A hidden storefront must still accept a signed callback for a checkout
    # that was created immediately before the operator disabled new sales.
    if not settings.robokassa_enabled:
        raise PaymentConfigurationError("robokassa_not_configured")
    expected = _digest(f"{out_sum}:{inv_id}:{settings.ROBOKASSA_PASSWORD2}")
    if not hmac.compare_digest(expected.lower(), signature.strip().lower()):
        raise PaymentValidationError("invalid_signature")


async def settle_payment(
    db: AsyncSession,
    *,
    payment_id: int,
    out_sum: str,
    provider_operation_id: str | None = None,
) -> LibraPayment:
    payment = await db.scalar(
        select(LibraPayment).where(LibraPayment.id == payment_id).with_for_update()
    )
    if payment is None:
        raise LookupError("payment_not_found")
    try:
        received_kopecks = int(Decimal(out_sum).quantize(Decimal("0.01")) * 100)
    except (ArithmeticError, InvalidOperation, ValueError):
        raise PaymentValidationError("invalid_amount")
    if received_kopecks != payment.price_kopecks or payment.currency != "RUB":
        raise PaymentValidationError("amount_mismatch")
    if payment.status == "succeeded":
        return payment
    if payment.status != "pending":
        raise PaymentValidationError("payment_not_pending")

    # The user row exists before a wallet and serializes every concurrent credit.
    await db.scalar(select(User.id).where(User.id == payment.user_id).with_for_update())
    balance = await db.get(WalletBalance, payment.user_id)
    if balance is None:
        balance = WalletBalance(user_id=payment.user_id)
        db.add(balance)
        await db.flush()
    moment = datetime.now(timezone.utc)
    balance.purchased_balance += payment.libra_amount
    balance.updated_at = moment
    operation = WalletOperation(
        user_id=payment.user_id,
        kind="payment",
        idempotency_key=f"robokassa:{payment.id}",
        reference_type="libra_payment",
        reference_id=str(payment.id),
        details={
            "package_slug": payment.package_slug,
            "package_name": payment.package_name,
            "rubles": rubles(payment.price_kopecks),
        },
        balance_after=total_balance(balance),
        created_at=moment,
    )
    operation.entries.append(
        WalletEntry(bucket="purchased", amount=payment.libra_amount, created_at=moment)
    )
    db.add(operation)
    await db.flush()
    payment.status = "succeeded"
    payment.paid_at = moment
    payment.updated_at = moment
    payment.wallet_operation_id = operation.id
    if provider_operation_id:
        payment.provider_operation_id = provider_operation_id[:96]
    await db.flush()
    return payment
