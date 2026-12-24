"""The ready-made people a phone is signed in as, and the pretend App Store that sells to them.

Real: the store's signature, its check, the billing code and Postgres.
"""

from __future__ import annotations

from base64 import b64encode
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)
from fastapi import FastAPI
import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.apple_signing import FakeApple, local_store
from tests.helpers import captured_wide_event

from app.api.v1.endpoints.dev import router
from app.config.deployment import DeploymentKind
from app.config.settings import settings
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.mobile_devices import mobile_devices_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.models.apple_purchase_models import ApplePurchase, ApplePurchaseOutcome
from app.models.payment_models import PlanDuration, PlanType, Seller, SubscriptionStatus
from app.schemas.dev_schemas import PretendPurchase
from app.services.dev_personas import Persona, persona_email, prepare_persona, store_account_of
from app.services.dev_store_service import ended_notice, owned_purchases, sell
from app.services.payments.apple.account_token import account_token
from app.services.payments.apple.products import APPLE_PRODUCT_IDS
from app.services.payments.apple.purchases import record_purchase
from app.services.payments.apple.signed_data import (
    AppleSignatureError,
    read_notification,
    read_purchase,
)
from app.services.payments.payment_service import DodoPaymentService
from app.utils.errors import AppError
from app.utils.mobile_device_tokens import hash_mobile_device_token

MONTHLY, YEARLY = (
    APPLE_PRODUCT_IDS[PlanDuration.MONTHLY],
    APPLE_PRODUCT_IDS[PlanDuration.YEARLY],
)
PHONE = {"device_id": "install-1", "device_name": "Test iPhone", "platform": "ios"}


def _key_of(store: FakeApple) -> str:
    return b64encode(
        store.leaf.key.private_bytes(Encoding.DER, PrivateFormat.PKCS8, NoEncryption())
    ).decode()


@pytest.fixture(autouse=True)
def store(pg_engine: AsyncEngine) -> Iterator[FakeApple]:
    """Give the server the pretend store's key and certificate, as the test server's script does."""
    with (
        local_store() as made,
        patch.object(settings, "APPLE_LOCAL_STORE_KEY", _key_of(made)),
        patch("app.services.payments.webhook_delivery.schedule_account_sync", MagicMock()),
    ):
        yield made


@pytest.fixture
async def phone() -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as client:
        yield client


async def _status(user_id: str) -> tuple[PlanType | None, Seller | None, SubscriptionStatus | None]:
    # The root conftest pins the shared instance's status to a free plan.
    billing = DodoPaymentService()
    with patch.object(billing, "get_plans", AsyncMock(return_value=[])):
        status = await billing.get_user_subscription_status(user_id)
    latest = status.latest_subscription
    return status.plan_type, status.seller, SubscriptionStatus(latest.status) if latest else None


@pytest.mark.parametrize(
    ("persona", "name", "has_onboarded", "plan"),
    [
        (Persona.NEW, "Nina New", False, (PlanType.FREE, None, None)),
        (
            Persona.PAYING,
            "Priya Paying",
            True,
            (PlanType.PRO, Seller.APPLE, SubscriptionStatus.ACTIVE),
        ),
        (
            Persona.ENDED,
            "Eddie Ended",
            True,
            (PlanType.FREE, Seller.APPLE, SubscriptionStatus.EXPIRED),
        ),
        (Persona.PAID_ELSEWHERE, "Owen Elsewhere", True, (PlanType.FREE, None, None)),
    ],
)
async def test_each_person_is_in_the_state_their_name_says(
    persona: Persona, name: str, has_onboarded: bool, plan: tuple[object, ...]
) -> None:
    person = await prepare_persona(persona, start_over=False)

    assert person.email == f"delivered+phone-{persona.value.replace('_', '-')}@resend.dev"
    kept = await user_repository.get(person.id)
    assert kept is not None and kept.name == name
    assert bool(kept.onboarding and kept.onboarding.completed) is has_onboarded
    assert await _status(person.id) == plan
    chats = await conversation_repository.delete_all_for_user(person.id)
    assert len(chats) == (3 if has_onboarded else 0)


async def test_someone_is_left_as_they_were_until_they_start_over() -> None:
    first = await prepare_persona(Persona.NEW, start_over=False)
    await record_purchase(first.id, (await sell(MONTHLY, account_token(first.id))).signed)

    again = await prepare_persona(Persona.NEW, start_over=False)
    assert again.id == first.id
    assert (await _status(again.id))[0] is PlanType.PRO

    anew = await prepare_persona(Persona.NEW, start_over=True)
    assert anew.id != first.id
    assert await _status(anew.id) == (PlanType.FREE, None, None)


async def test_a_first_visit_that_asks_to_start_over_just_makes_them() -> None:
    person = await prepare_persona(Persona.ENDED, start_over=True)
    assert (await _status(person.id))[2] is SubscriptionStatus.EXPIRED


async def test_restoring_on_the_phone_that_pays_for_someone_else_names_them() -> None:
    person = await prepare_persona(Persona.PAID_ELSEWHERE, start_over=False)
    [owned] = await store_account_of(person)

    restored = await record_purchase(person.id, owned.signed)

    assert restored.outcome is ApplePurchaseOutcome.BELONGS_TO_OTHER_ACCOUNT
    holder = await user_repository.get_by_email("delivered+phone-holder@resend.dev")
    assert holder is not None and holder.name == "Hana Holder"
    # Made once: starting over leaves the other account and what it pays for alone.
    anew = await prepare_persona(Persona.PAID_ELSEWHERE, start_over=True)
    [still] = await store_account_of(anew)
    assert _read(still).original_transaction_id == _read(owned).original_transaction_id
    assert _read(still).period_start == _read(owned).period_start


async def test_a_plan_is_recorded_for_the_person_who_bought_it() -> None:
    """Recorded for anyone else, the real code would answer that it is not theirs."""
    with patch("app.services.dev_personas.record_purchase", wraps=record_purchase) as recorded:
        person = await prepare_persona(Persona.PAYING, start_over=False)
    assert recorded.await_args is not None and recorded.await_args.args[0] == person.id


async def test_restoring_as_the_payer_keeps_pro_and_as_others_finds_nothing() -> None:
    payer = await prepare_persona(Persona.PAYING, start_over=False)
    [owned] = await store_account_of(payer)
    assert (await record_purchase(payer.id, owned.signed)).outcome is ApplePurchaseOutcome.ACTIVE

    for persona in (Persona.NEW, Persona.ENDED):
        assert await store_account_of(await prepare_persona(persona, start_over=False)) == []


def _read(purchase: PretendPurchase) -> ApplePurchase:
    return read_purchase(purchase.signed, datetime.now(UTC))


def _original(purchase: PretendPurchase) -> str:
    return _read(purchase).original_transaction_id


@pytest.mark.parametrize(("product", "price", "days"), [(MONTHLY, 3399, 30), (YEARLY, 33999, 365)])
async def test_the_store_sells_a_plan_at_its_price_from_now(
    product: str, price: int, days: int
) -> None:
    person = await prepare_persona(Persona.NEW, start_over=False)
    before = datetime.now(UTC).replace(microsecond=0)

    sold = await sell(product, account_token(person.id))

    bought = read_purchase(sold.signed, datetime.now(UTC))
    assert (bought.product_id, bought.price_amount, bought.currency) == (product, price, "USD")
    assert bought.is_test
    assert bought.transaction_id == sold.id
    assert sold.id.isdigit() and len(sold.id) == len(bought.original_transaction_id) == 15
    assert not bought.is_family_shared
    assert bought.period_end - bought.period_start == timedelta(days=days)
    assert before <= bought.period_start <= datetime.now(UTC)
    assert bought.account_token == account_token(person.id)


async def test_buying_again_continues_the_subscription_that_ran_out() -> None:
    """Apple keeps one subscription for each of its accounts."""
    person = await prepare_persona(Persona.ENDED, start_over=False)
    [before] = await subscription_repository.list_for_user(person.id)
    renewed = await sell(YEARLY, account_token(person.id))
    assert _original(renewed) == before.seller_id
    recorded = await record_purchase(person.id, renewed.signed)

    assert recorded.outcome is ApplePurchaseOutcome.ACTIVE
    [owned] = await owned_purchases(person.id)
    assert _original(owned) == _original(renewed)
    assert _read(owned).period_start == _read(renewed).period_start
    assert _read(owned).period_end == _read(renewed).period_end
    assert read_purchase(owned.signed, datetime.now(UTC)).product_id == YEARLY
    assert await _status(person.id) == (PlanType.PRO, Seller.APPLE, SubscriptionStatus.ACTIVE)


async def test_the_store_says_it_ended_as_apple_does() -> None:
    person = await prepare_persona(Persona.PAYING, start_over=False)
    told = [read_notification(ended_notice("7", person.id)) for _ in range(2)]
    assert told[0].event_type == "EXPIRED"
    ended = told[0].purchase
    assert ended is not None and ended.status is SubscriptionStatus.EXPIRED
    assert (ended.original_transaction_id, ended.product_id) == ("7", MONTHLY)
    assert ended.account_token == account_token(person.id)
    assert ended.period_end - ended.period_start == timedelta(days=30)
    assert timedelta(0) <= datetime.now(UTC) - ended.period_end < timedelta(minutes=1)
    # Each has an id of its own, or the second person's would be taken for a retry of the first.
    assert told[0].notification_id != told[1].notification_id


async def test_someone_gaia_does_not_know_buys_a_new_subscription() -> None:
    sold = [await sell(MONTHLY, uuid4()) for _ in range(2)]
    assert _original(sold[0]) != _original(sold[1])


@pytest.mark.parametrize("missing", ["product_id", "previous_billing_date", "next_billing_date"])
async def test_a_purchase_recorded_by_halves_is_an_error_not_an_empty_store(missing: str) -> None:
    person = await prepare_persona(Persona.PAYING, start_over=False)
    [bought] = await subscription_repository.list_for_user(person.id)
    halved = AsyncMock(return_value=[bought.model_copy(update={missing: None})])
    with (
        patch.object(subscription_repository, "list_for_user", halved),
        pytest.raises(
            ValueError, match="^an Apple subscription was recorded without its product or period$"
        ),
    ):
        await owned_purchases(person.id)


async def test_a_key_of_another_kind_is_named_as_the_mistake() -> None:
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        Encoding.DER, PrivateFormat.PKCS8, NoEncryption()
    )
    with (
        patch.object(settings, "APPLE_LOCAL_STORE_KEY", b64encode(rsa_key).decode()),
        pytest.raises(
            ValueError, match="^APPLE_LOCAL_STORE_KEY does not hold an elliptic curve key$"
        ),
    ):
        await sell(MONTHLY, uuid4())


async def test_two_buyers_never_share_a_subscription() -> None:
    first = await prepare_persona(Persona.NEW, start_over=False)
    second = await prepare_persona(Persona.PAID_ELSEWHERE, start_over=False)
    sold = [await sell(MONTHLY, account_token(person.id)) for person in (first, second)]
    assert len({_original(purchase) for purchase in sold}) == 2


def _said(error: AppError) -> tuple[int, str | None, str, str | None]:
    return error.status_code, error.code, error.message, error.fix


async def test_the_store_refuses_a_product_it_does_not_sell() -> None:
    person = await prepare_persona(Persona.NEW, start_over=False)
    with pytest.raises(AppError) as refused:
        await sell("pro", account_token(person.id))
    assert _said(refused.value) == (
        400,
        "unknown_product",
        "The store does not sell 'pro'",
        "Buy a product GET /dev/store/products lists",
    )


async def test_a_server_without_the_key_has_no_store() -> None:
    person = await prepare_persona(Persona.NEW, start_over=False)
    with (
        patch.object(settings, "APPLE_LOCAL_STORE_KEY", None),
        pytest.raises(AppError) as refused,
    ):
        await sell(MONTHLY, account_token(person.id))
    assert _said(refused.value) == (
        503,
        "pretend_store_not_set_up",
        "This server has no pretend App Store",
        "Run scripts/dev/phone-test-server.sh, which makes APPLE_LOCAL_STORE_KEY",
    )


async def test_production_takes_no_purchase_of_the_pretend_store(store: FakeApple) -> None:
    """Even handed the store's own certificate, as no production setting can be."""
    person = await prepare_persona(Persona.NEW, start_over=False)
    sold = await sell(MONTHLY, account_token(person.id))
    with local_store(DeploymentKind.PRODUCTION), pytest.raises(AppleSignatureError):
        await record_purchase(person.id, sold.signed)
    assert await _status(person.id) == (PlanType.FREE, None, None)


async def test_a_phone_signs_in_with_a_token_of_its_own(phone: httpx.AsyncClient) -> None:
    # Made before, so nothing but the route itself logs whose sign-in it is.
    await prepare_persona(Persona.PAYING, start_over=False)
    async with captured_wide_event() as event:
        signed_in = await phone.post("/dev/personas/paying/sign-in", json={"phone": PHONE})
        logged = dict(event)

    body = signed_in.json()
    device = await mobile_devices_repository.get_by_token_hash(
        hash_mobile_device_token(body["token"])
    )
    assert device is not None and device.name == "Test iPhone"
    assert body["user"] == {
        "user_id": device.user_id,
        "email": persona_email(Persona.PAYING),
        "name": "Priya Paying",
        "picture": None,
    }
    assert logged["user"]["id"] == device.user_id
    assert logged["dev"] == {"operation": "persona", "persona": "paying", "start_over": False}
    again = await phone.post(
        "/dev/personas/paying/sign-in", json={"phone": PHONE, "start_over": True}
    )
    assert again.json()["user"]["user_id"] != device.user_id


async def test_someone_without_a_name_still_signs_in(
    phone: httpx.AsyncClient, pg_engine: AsyncEngine
) -> None:
    await prepare_persona(Persona.NEW, start_over=False)
    async with pg_engine.begin() as connection:
        await connection.execute(text("UPDATE users SET name = NULL"))
    signed_in = await phone.post("/dev/personas/new/sign-in", json={"phone": PHONE})
    assert signed_in.json()["user"]["name"] == ""


async def test_the_phone_buys_and_restores_through_the_store_routes(
    phone: httpx.AsyncClient,
) -> None:
    person = await prepare_persona(Persona.NEW, start_over=False)
    products = (await phone.get("/dev/store/products")).json()
    assert products == [
        {"id": MONTHLY, "display_price": "$33.99", "price": 33.99, "currency": "USD"},
        {"id": YEARLY, "display_price": "$339.99", "price": 339.99, "currency": "USD"},
    ]
    owned = f"/dev/store/purchases/{person.email}"
    assert (await phone.get(owned)).json() == []

    sold = await phone.post(
        "/dev/store/purchases",
        json={"product_id": MONTHLY, "account_token": str(account_token(person.id))},
    )
    recorded = await record_purchase(person.id, sold.json()["signed"])

    assert recorded.outcome is ApplePurchaseOutcome.ACTIVE
    [kept] = (await phone.get(owned)).json()
    assert _original(PretendPurchase(**kept)) == _original(PretendPurchase(**sold.json()))
