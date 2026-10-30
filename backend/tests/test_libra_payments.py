from decimal import Decimal
from hashlib import md5
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.models.models import (
    Base, LibraPackage, LibraPayment, User, WalletBalance, WalletEntry, WalletOperation,
)
from app.services.libra_payments import (
    PaymentConfigurationError, PaymentValidationError, create_checkout, settle_payment, verify_callback,
)


async def _database():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)()


def _configure(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ROBOKASSA_MERCHANT_LOGIN", "mangalibre-test")
    monkeypatch.setattr(settings, "ROBOKASSA_PASSWORD1", "test-password-1")
    monkeypatch.setattr(settings, "ROBOKASSA_PASSWORD2", "test-password-2")
    monkeypatch.setattr(settings, "ROBOKASSA_TEST_MODE", True)
    monkeypatch.setattr(settings, "LIBRA_PURCHASES_ENABLED", True)
    return settings


@pytest.mark.asyncio
async def test_checkout_is_rejected_when_purchases_are_hidden(monkeypatch):
    settings = _configure(monkeypatch)
    monkeypatch.setattr(settings, "LIBRA_PURCHASES_ENABLED", False)
    engine, db = await _database()
    try:
        user = User(username="buyer", email="buyer@example.com", hashed_password="unused")
        package = LibraPackage(slug="folio", name_ru="Первый том", name_en="First volume", libra_amount=300, price_kopecks=9900)
        db.add_all([user, package])
        await db.flush()

        with pytest.raises(PaymentConfigurationError, match="robokassa_not_configured"):
            await create_checkout(db, user=user, package_slug="folio")
        assert await db.scalar(select(func.count(LibraPayment.id))) == 0
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_checkout_uses_server_package_snapshot_and_test_mode(monkeypatch):
    _configure(monkeypatch)
    engine, db = await _database()
    try:
        user = User(username="buyer", email="buyer@example.com", hashed_password="unused")
        package = LibraPackage(slug="folio", name_ru="Первый том", name_en="First volume", libra_amount=300, price_kopecks=9900)
        db.add_all([user, package])
        await db.flush()

        checkout = await create_checkout(db, user=user, package_slug="folio")
        await db.commit()

        assert checkout.payment.libra_amount == 300
        assert checkout.payment.price_kopecks == 9900
        assert "OutSum=99.00" in checkout.payment_url
        assert "IsTest=1" in checkout.payment_url
        assert "buyer%40example.com" in checkout.payment_url
        assert "test-password" not in checkout.payment_url
        params = parse_qs(urlsplit(checkout.payment_url).query)
        receipt = params["Receipt"][0]
        expected_signature = md5(
            (
                f"mangalibre-test:99.00:{checkout.payment.id}:"
                f"{receipt}:test-password-1"
            ).encode()
        ).hexdigest()
        assert params["SignatureValue"] == [expected_signature]
        encoded_receipt = checkout.payment_url.split("Receipt=", 1)[1].split("&", 1)[0]
        assert "%20" in encoded_receipt
        assert "+" not in encoded_receipt
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_signed_callback_credits_purchased_libra_exactly_once(monkeypatch):
    settings = _configure(monkeypatch)
    engine, db = await _database()
    try:
        user = User(username="buyer", email="buyer@example.com", hashed_password="unused")
        package = LibraPackage(slug="folio", name_ru="Первый том", name_en="First volume", libra_amount=300, price_kopecks=9900)
        db.add_all([user, package])
        await db.flush()
        checkout = await create_checkout(db, user=user, package_slug="folio")
        await db.commit()

        inv_id = str(checkout.payment.id)
        signature = md5(f"99.00:{inv_id}:{settings.ROBOKASSA_PASSWORD2}".encode()).hexdigest()
        verify_callback(out_sum="99.00", inv_id=inv_id, signature=signature.upper())
        await settle_payment(db, payment_id=checkout.payment.id, out_sum="99.00", provider_operation_id="op-1")
        await db.commit()
        await settle_payment(db, payment_id=checkout.payment.id, out_sum="99.00", provider_operation_id="op-1")
        await db.commit()

        balance = await db.get(WalletBalance, user.id)
        payment = await db.get(LibraPayment, checkout.payment.id)
        assert balance is not None and balance.purchased_balance == 300
        assert payment is not None and payment.status == "succeeded"
        assert await db.scalar(select(func.count(WalletOperation.id))) == 1
        assert await db.scalar(select(func.count(WalletEntry.id))) == 1
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_amount_mismatch_never_credits_wallet(monkeypatch):
    _configure(monkeypatch)
    engine, db = await _database()
    try:
        user = User(username="buyer", email="buyer@example.com", hashed_password="unused")
        package = LibraPackage(slug="folio", name_ru="Первый том", name_en="First volume", libra_amount=300, price_kopecks=9900)
        db.add_all([user, package])
        await db.flush()
        checkout = await create_checkout(db, user=user, package_slug="folio")
        await db.commit()

        with pytest.raises(PaymentValidationError, match="amount_mismatch"):
            await settle_payment(db, payment_id=checkout.payment.id, out_sum="9.90")
        assert await db.get(WalletBalance, user.id) is None
    finally:
        await db.close()
        await engine.dispose()


def test_callback_rejects_invalid_signature(monkeypatch):
    _configure(monkeypatch)
    with pytest.raises(PaymentValidationError, match="invalid_signature"):
        verify_callback(out_sum="99.00", inv_id="1", signature="forged")


def test_callback_remains_valid_when_new_purchases_are_hidden(monkeypatch):
    settings = _configure(monkeypatch)
    monkeypatch.setattr(settings, "LIBRA_PURCHASES_ENABLED", False)
    signature = md5(f"99.00:1:{settings.ROBOKASSA_PASSWORD2}".encode()).hexdigest()

    verify_callback(out_sum="99.00", inv_id="1", signature=signature)
