"""Unit tests for app.agents.tools.subscription_tool.

Both tools exist so GAIA stops guessing about the user's money, so the tests
pin what actually reaches the model: the real plan, the real price, and a
checkout link that is never minted for someone who is already paying.

The assertions are exact full-output matches on purpose — these strings are
the tool's contract with the model, and the mutation gate treats every
surviving string mutant as a fact the suite never checked.
"""

from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
import pytest

from app.agents.tools.subscription_tool import (
    create_upgrade_link,
    get_billing_link,
    get_payment_details,
    get_subscription_details,
    save_invoice,
)
from app.config.settings import settings
from app.constants.platform_links import Platform
from app.models.bot_models import BotSessionDocument

assert (
    isinstance(get_subscription_details, StructuredTool)
    and get_subscription_details.coroutine is not None
)
_get_subscription_details = get_subscription_details.coroutine
assert isinstance(create_upgrade_link, StructuredTool) and create_upgrade_link.coroutine is not None
_create_upgrade_link = create_upgrade_link.coroutine
from app.models.payment_models import (
    CreateSubscriptionResponse,
    CustomerPortalLink,
    PaymentDetail,
    PaymentHistoryEntry,
    PaymentRefund,
    PlanDuration,
    PlanResponse,
    PlanTier,
    PlanType,
    ProCheckout,
    Seller,
    SubscriptionDetails,
    SubscriptionStatus,
    UserSubscriptionStatus,
)
from shared.py.wide_events import log
from tests.helpers import last_await

MODULE = "app.agents.tools.subscription_tool"
FAKE_USER_ID = "507f1f77bcf86cd799439011"
NOW = datetime(2026, 3, 14, 12, 0, tzinfo=UTC)
PHONE_RULE = (
    "This user is in the phone app: never quote a web price, send a payment link or mention the "
    "website for paying. If they ask about other ways to buy, say you can't go into other ways "
    "to buy from inside the app. Never say there is no other way."
)
NO_USER_TEXT = "Could not identify the user, so their billing state is unavailable."


@pytest.fixture(autouse=True)
def _clean_wide_event() -> None:
    log.reset()


def _cfg(
    user_id: str | None = FAKE_USER_ID, source: str | None = None
) -> dict[str, dict[str, str | None]]:
    return {"configurable": {"user_id": user_id, "conversation_source": source}}


def _pro_plan(duration: PlanDuration = PlanDuration.MONTHLY, amount: int = 3000) -> PlanResponse:
    return PlanResponse(
        id="plan_pro",
        dodo_product_id="prod_pro",
        name="Pro",
        plan_type=PlanTier.PRO,
        description="For serious users.",
        amount=amount,
        currency="USD",
        duration=duration,
        max_users=1,
        features=["Chat on iMessage", "Unlimited memories"],
        is_active=True,
        created_at=NOW,
        updated_at=NOW,
    )


def _pro_checkout(duration: PlanDuration = PlanDuration.MONTHLY, amount: int = 3000) -> ProCheckout:
    """One catalogue resolution backing both the quoted price and the session."""
    return ProCheckout(
        plan=_pro_plan(duration, amount),
        checkout=CreateSubscriptionResponse(
            subscription_id="cs_1",
            payment_link="https://checkout.dodopayments.com/s/cs_1",
            status="payment_link_created",
        ),
    )


class TestOnASelfHostedServer:
    """Regression: it answered "Plan: Pro" and "free tier" in one breath, and could offer a checkout."""

    @pytest.mark.parametrize("tool", [_get_subscription_details, _create_upgrade_link])
    async def test_everything_is_included_and_nothing_is_sold(
        self, tool: Callable[..., Awaitable[str]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "selfhost")
        with patch(f"{MODULE}.payment_service") as payments:
            result = await tool(config=_cfg())

        assert result == (
            "Everything is included on this server: there is no plan to buy and nothing to pay for."
        )
        assert payments.mock_calls == []


class TestGetSubscriptionDetails:
    async def test_someone_without_pro_hears_there_is_no_free_plan(self) -> None:
        details = SubscriptionDetails(plan_type=PlanType.FREE, is_subscribed=False)

        with patch(
            f"{MODULE}.payment_service.get_subscription_details", AsyncMock(return_value=details)
        ):
            result = await _get_subscription_details(config=_cfg())

        assert result == (
            "Plan: none\nSubscribed: no. There is no free plan: GAIA needs Pro to chat or start new work."
        )

    async def test_a_charge_reads_in_its_own_currencys_minor_unit(self) -> None:
        """Regression: every amount was divided by 100, so 1000 JPY read as 10.00 JPY."""
        details = SubscriptionDetails(
            plan_type=PlanType.PRO,
            is_subscribed=True,
            status=SubscriptionStatus.ACTIVE,
            payments=[
                PaymentHistoryEntry(
                    payment_id="pay_jpy",
                    status="succeeded",
                    amount=1000,
                    currency="JPY",
                    created_at=NOW,
                )
            ],
        )

        with patch(
            f"{MODULE}.payment_service.get_subscription_details", AsyncMock(return_value=details)
        ):
            result = await _get_subscription_details(config=_cfg())

        # No catalogue row names this plan, so its type does.
        assert result.startswith("Plan: Pro\n")
        assert result.endswith("  - 2026-03-14 1000 JPY (succeeded) id=pay_jpy")

    async def test_pro_user_gets_price_renewal_and_charges(self) -> None:
        details = SubscriptionDetails(
            plan_type=PlanType.PRO,
            is_subscribed=True,
            status=SubscriptionStatus.ACTIVE,
            plan_name="Pro",
            amount=3000,
            currency="USD",
            billing_cycle=PlanDuration.MONTHLY,
            next_billing_date=datetime(2026, 4, 14, 12, tzinfo=UTC),
            payments=[
                PaymentHistoryEntry(
                    payment_id="pay_1",
                    status="succeeded",
                    amount=3000,
                    currency="USD",
                    created_at=NOW,
                )
            ],
        )

        with patch(
            f"{MODULE}.payment_service.get_subscription_details", AsyncMock(return_value=details)
        ) as service:
            result = await _get_subscription_details(config=_cfg())

        assert result == (
            "Plan: Pro\n"
            "Subscribed: yes (status: active)\n"
            "Price: 30.00 USD per month\n"
            "Renews on: 2026-04-14\n"
            "Recent charges (1):\n"
            "  - 2026-03-14 30.00 USD (succeeded) id=pay_1"
        )
        service.assert_awaited_once_with(FAKE_USER_ID)
        assert log.get()["tool"] == {"name": "get_subscription_details"}
        assert log.get()["payment"] == {
            "operation": "agent_status_read",
            "plan_type": "pro",
            "payment_count": 1,
        }

    async def test_unresolvable_plan_and_status_render_unknown(self) -> None:
        """A subscription whose catalogue row vanished still reports, with the gaps rendered as "unknown" rather than crashing or lying."""
        details = SubscriptionDetails(
            plan_type=PlanType.PRO,
            is_subscribed=True,
            status=None,
            plan_name="Pro",
            amount=3000,
            currency="USD",
            billing_cycle=PlanDuration.MONTHLY,
            payments=[
                PaymentHistoryEntry(
                    payment_id="pay_1",
                    status=None,
                    amount=3000,
                    currency="USD",
                    created_at=NOW,
                )
            ],
        )

        service = AsyncMock(return_value=details)
        with patch(f"{MODULE}.payment_service.get_subscription_details", service):
            result = await _get_subscription_details(config=_cfg())

        assert result == (
            "Plan: Pro\n"
            "Subscribed: yes (status: unknown)\n"
            "Price: 30.00 USD per month\n"
            "Recent charges (1):\n"
            "  - 2026-03-14 30.00 USD (unknown) id=pay_1"
        )
        service.assert_awaited_once_with(FAKE_USER_ID)

    async def test_price_line_needs_both_amount_and_currency(self) -> None:
        """Half a price (amount without currency) renders no price line at all — quoting "30.00 USD per " would be worse than silence."""
        details = SubscriptionDetails(
            plan_type=PlanType.PRO,
            is_subscribed=True,
            status=SubscriptionStatus.ACTIVE,
            plan_name="Pro",
            amount=3000,
            currency=None,
            billing_cycle=None,
        )

        with patch(
            f"{MODULE}.payment_service.get_subscription_details", AsyncMock(return_value=details)
        ):
            result = await _get_subscription_details(config=_cfg())

        assert result == (
            "Plan: Pro\nSubscribed: yes (status: active)\nRecent charges: none recorded yet."
        )

    async def test_missing_cycle_still_renders_the_price_without_a_suffix(self) -> None:
        details = SubscriptionDetails(
            plan_type=PlanType.PRO,
            is_subscribed=True,
            status=SubscriptionStatus.ACTIVE,
            plan_name="Pro",
            amount=3000,
            currency="USD",
            billing_cycle=None,
        )

        with patch(
            f"{MODULE}.payment_service.get_subscription_details", AsyncMock(return_value=details)
        ):
            result = await _get_subscription_details(config=_cfg())

        assert result == (
            "Plan: Pro\n"
            "Subscribed: yes (status: active)\n"
            "Price: 30.00 USD\n"
            "Recent charges: none recorded yet."
        )

    async def test_scheduled_cancellation_says_cancels_not_renews(self) -> None:
        details = SubscriptionDetails(
            plan_type=PlanType.PRO,
            is_subscribed=True,
            status=SubscriptionStatus.ACTIVE,
            plan_name="Pro",
            amount=3000,
            currency="USD",
            billing_cycle=PlanDuration.MONTHLY,
            next_billing_date=datetime(2026, 4, 14, 12, tzinfo=UTC),
            cancel_at_next_billing_date=True,
        )

        with patch(
            f"{MODULE}.payment_service.get_subscription_details", AsyncMock(return_value=details)
        ):
            result = await _get_subscription_details(config=_cfg())

        assert result == (
            "Plan: Pro\n"
            "Subscribed: yes (status: active)\n"
            "Price: 30.00 USD per month\n"
            "Cancels on: 2026-04-14\n"
            "Cancellation is scheduled: Pro access continues until the date above, "
            "then GAIA stops until they subscribe again.\n"
            "Recent charges: none recorded yet."
        )

    async def test_missing_user_never_reaches_the_billing_system(self) -> None:
        service = AsyncMock()
        with patch(f"{MODULE}.payment_service.get_subscription_details", service):
            result = await _get_subscription_details(config=_cfg(user_id=None))

        assert result == NO_USER_TEXT
        assert service.await_count == 0

    @pytest.mark.parametrize("source", ["mobile", "telegram"])
    async def test_what_apple_sold_is_sent_to_apple_everywhere(self, source: str) -> None:
        details = SubscriptionDetails(
            plan_type=PlanType.PRO,
            is_subscribed=True,
            status=SubscriptionStatus.ACTIVE,
            seller=Seller.APPLE,
            plan_name="Pro",
            amount=3399,
            currency="USD",
            billing_cycle=PlanDuration.MONTHLY,
        )
        with patch(
            f"{MODULE}.payment_service.get_subscription_details", AsyncMock(return_value=details)
        ):
            result = await _get_subscription_details(config=_cfg(source=source))

        assert result == (
            "Plan: Pro\n"
            "Subscribed: yes (status: active)\n"
            "Sold by: Apple. Only Apple can change, cancel or refund it, or show its invoices: "
            "https://apps.apple.com/account/subscriptions\n"
            "Price: 33.99 USD per month"
        )

    async def test_a_web_buyers_money_is_never_shown_in_the_phone_app(self) -> None:
        details = SubscriptionDetails(
            plan_type=PlanType.PRO,
            is_subscribed=True,
            status=SubscriptionStatus.ACTIVE,
            seller=Seller.DODO,
            plan_name="Pro",
            amount=3000,
            currency="USD",
            next_billing_date=datetime(2026, 4, 14, 12, tzinfo=UTC),
            payments=[
                PaymentHistoryEntry(
                    payment_id="pay_1",
                    status="succeeded",
                    amount=3000,
                    currency="USD",
                    created_at=NOW,
                )
            ],
        )
        with patch(
            f"{MODULE}.payment_service.get_subscription_details", AsyncMock(return_value=details)
        ):
            result = await _get_subscription_details(config=_cfg(source="mobile"))

        assert result == (
            "Plan: Pro\n"
            "Subscribed: yes (status: active)\n"
            "Bought on the web, and changed or cancelled there.\n"
            "Renews on: 2026-04-14\n" + PHONE_RULE
        )


class TestCreateUpgradeLink:
    @pytest.mark.parametrize(
        ("sold", "how"),
        [
            (True, "Tell them to open Settings, then Plan, to get GAIA Pro. "),
            (False, "GAIA Pro can't be bought inside the phone app yet. "),
        ],
    )
    async def test_no_payment_link_is_ever_made_in_the_phone_app(
        self, sold: bool, how: str
    ) -> None:
        checkout = AsyncMock()
        free = UserSubscriptionStatus(user_id=FAKE_USER_ID, is_subscribed=False)
        with (
            patch(
                f"{MODULE}.payment_service.get_user_subscription_status",
                AsyncMock(return_value=free),
            ),
            patch(f"{MODULE}.payment_service.create_pro_checkout", checkout),
            patch(f"{MODULE}.is_sold_through_apple", return_value=sold),
        ):
            result = await _create_upgrade_link(config=_cfg(source="mobile"))

        assert result == how + PHONE_RULE
        checkout.assert_not_awaited()

    async def test_free_user_gets_a_checkout_link_with_the_live_price(self) -> None:
        status = AsyncMock(
            return_value=UserSubscriptionStatus(user_id=FAKE_USER_ID, is_subscribed=False)
        )
        with (
            patch(f"{MODULE}.payment_service.get_user_subscription_status", status),
            patch(
                f"{MODULE}.payment_service.create_pro_checkout",
                AsyncMock(return_value=_pro_checkout()),
            ),
        ):
            result = await _create_upgrade_link(config=_cfg())

        assert result == (
            "GAIA Pro: 30.00 USD per month.\n"
            "Includes: Chat on iMessage; Unlimited memories\n"
            "Checkout link (already tied to this user's account): "
            "https://checkout.dodopayments.com/s/cs_1\n"
            "Give them the link as-is. It stays valid for about an hour."
        )
        status.assert_awaited_once_with(FAKE_USER_ID)
        assert log.get()["tool"] == {"name": "create_upgrade_link"}
        # Issued, not attempted: the stamp exists only because a link came back.
        assert log.get()["payment"] == {
            "operation": "agent_upgrade_link",
            "billing_cycle": PlanDuration.MONTHLY,
        }
        assert log.get()["audit"] == [
            {
                "msg": "upgrade checkout link issued",
                "actor": FAKE_USER_ID,
                "payment": {"operation": "agent_upgrade_link"},
            }
        ]

    async def test_yearly_cycle_is_passed_through_to_the_service(self) -> None:
        checkout = AsyncMock(return_value=_pro_checkout(PlanDuration.YEARLY, amount=30000))
        with (
            patch(
                f"{MODULE}.payment_service.get_user_subscription_status",
                AsyncMock(
                    return_value=UserSubscriptionStatus(user_id=FAKE_USER_ID, is_subscribed=False)
                ),
            ),
            patch(f"{MODULE}.payment_service.create_pro_checkout", checkout),
        ):
            result = await _create_upgrade_link(config=_cfg(), billing_cycle=PlanDuration.YEARLY)

        checkout.assert_awaited_once_with(FAKE_USER_ID, PlanDuration.YEARLY)
        assert result.startswith("GAIA Pro: 300.00 USD per year.")
        assert log.get()["payment"] == {
            "operation": "agent_upgrade_link",
            "billing_cycle": PlanDuration.YEARLY,
        }

    async def test_pro_user_is_told_so_and_no_session_is_minted(self) -> None:
        status = AsyncMock(
            return_value=UserSubscriptionStatus(
                user_id=FAKE_USER_ID, is_subscribed=True, plan_type=PlanType.PRO
            )
        )
        checkout = AsyncMock()
        with (
            patch(f"{MODULE}.payment_service.get_user_subscription_status", status),
            patch(f"{MODULE}.payment_service.create_pro_checkout", checkout),
        ):
            result = await _create_upgrade_link(config=_cfg())

        assert result == (
            "This user is already on GAIA Pro, no checkout needed. "
            "Tell them that instead of sending a payment link."
        )
        status.assert_awaited_once_with(FAKE_USER_ID)
        checkout.assert_not_awaited()
        # No link was issued, so no issued-stamp may exist on the event.
        assert "payment" not in log.get()
        assert "audit" not in log.get()

    async def test_a_session_without_a_link_fails_loudly(self) -> None:
        broken = _pro_checkout()
        broken.checkout.payment_link = None
        with (
            patch(
                f"{MODULE}.payment_service.get_user_subscription_status",
                AsyncMock(
                    return_value=UserSubscriptionStatus(user_id=FAKE_USER_ID, is_subscribed=False)
                ),
            ),
            patch(f"{MODULE}.payment_service.create_pro_checkout", AsyncMock(return_value=broken)),
            pytest.raises(
                RuntimeError, match=r"^Dodo returned a checkout session without a payment link$"
            ),
        ):
            await _create_upgrade_link(config=_cfg())

        assert "payment" not in log.get()
        assert "audit" not in log.get()

    async def test_missing_user_never_reaches_the_billing_system(self) -> None:
        status = AsyncMock()
        with patch(f"{MODULE}.payment_service.get_user_subscription_status", status):
            result = await _create_upgrade_link(config=_cfg(user_id=None))

        assert result == NO_USER_TEXT
        assert status.await_count == 0


def _asked(**extra: str) -> RunnableConfig:
    return {"configurable": {"user_id": FAKE_USER_ID, "thread_id": "conv-1", **extra}}


class TestOneCharge:
    async def test_a_failed_charge_says_what_the_bank_said(self) -> None:
        payment = PaymentDetail(
            payment_id="pay_1",
            status="failed",
            amount=2500,
            currency="USD",
            created_at=NOW,
            card_last_four="4242",
            error_code="INSUFFICIENT_FUNDS",
            error_message="Your card has insufficient funds.",
        )
        with patch(f"{MODULE}.payment_service.get_payment", AsyncMock(return_value=payment)) as get:
            said = await get_payment_details.ainvoke({"payment_id": "pay_1"}, _asked())
        get.assert_awaited_once_with(FAKE_USER_ID, "pay_1")
        assert said == (
            "25.00 USD on 2026-03-14: failed\n"
            "Card ending 4242\n"
            "The bank said: INSUFFICIENT_FUNDS: Your card has insufficient funds."
        )

    async def test_a_refund_says_where_it_stands(self) -> None:
        payment = PaymentDetail(
            payment_id="pay_1",
            status="succeeded",
            amount=2500,
            currency="USD",
            created_at=NOW,
            refunds=[PaymentRefund(status="pending", amount=1000, created_at=NOW)],
        )
        with patch(f"{MODULE}.payment_service.get_payment", AsyncMock(return_value=payment)):
            said = await get_payment_details.ainvoke({"payment_id": "pay_1"}, _asked())
        assert said.splitlines()[-1] == "Refund of 10.00 USD on 2026-03-14: pending"

    async def test_a_charge_that_is_not_theirs_is_an_error_not_a_leak(self) -> None:
        refused = AsyncMock(side_effect=HTTPException(404, "Invoice not found"))
        with patch(f"{MODULE}.payment_service.get_payment", refused):
            said = await get_payment_details.ainvoke({"payment_id": "pay_other"}, _asked())
        assert said == "Error: Invoice not found"


class TestInvoice:
    async def test_the_pdf_lands_in_the_chats_files_and_the_reply_is_told_to_attach_it(
        self,
    ) -> None:
        with (
            patch(
                f"{MODULE}.payment_service.get_invoice_pdf_bytes", AsyncMock(return_value=b"%PDF")
            ),
            patch(
                f"{MODULE}.write_session_file", AsyncMock(return_value=(None, "/w/i.pdf"))
            ) as write,
        ):
            said = await save_invoice.ainvoke({"payment_id": "pay_1"}, _asked())
        saved = last_await(write).kwargs
        assert (saved["user_id"], saved["conversation_id"], saved["content"]) == (
            FAKE_USER_ID,
            "conv-1",
            b"%PDF",
        )
        assert saved["relative_path"].endswith("gaia-invoice-pay_1.pdf")
        assert said == "Saved: /w/i.pdf. Attach this path to the reply so they get the file."


@pytest.fixture(autouse=True)
def _direct_chat() -> Iterator[None]:
    """Answer that the chat is no chat app's, unless a test says otherwise."""
    with patch(f"{MODULE}.followed_session", AsyncMock(return_value=None)):
        yield


async def test_the_billing_link_is_the_users_own() -> None:
    link = AsyncMock(return_value=CustomerPortalLink(url="https://billing.test/s/1"))
    with patch(f"{MODULE}.payment_service.get_customer_portal_url", link):
        said = await get_billing_link.ainvoke({}, _asked())
    link.assert_awaited_once_with(FAKE_USER_ID)
    assert said.startswith("https://billing.test/s/1\n")


@pytest.mark.parametrize(
    ("billing_tool", "arguments"), [(save_invoice, {"payment_id": "p"}), (get_billing_link, {})]
)
async def test_a_page_that_signs_them_in_or_an_invoice_is_never_put_in_a_group_chat(
    billing_tool: StructuredTool, arguments: dict[str, str]
) -> None:
    group = BotSessionDocument(
        session_key="slack:u:team",
        conversation_id="conv-1",
        platform=Platform.SLACK,
        platform_user_id="u",
        channel_id="team",
    )
    with (
        patch(f"{MODULE}.followed_session", AsyncMock(return_value=group)) as session,
        patch(f"{MODULE}.payment_service") as payments,
    ):
        said = await billing_tool.ainvoke(arguments, _asked())
    session.assert_awaited_once_with("conv-1")
    assert payments.mock_calls == []
    assert "group chat" in said


@pytest.mark.parametrize(
    ("billing_tool", "arguments"),
    [
        (get_payment_details, {"payment_id": "p"}),
        (save_invoice, {"payment_id": "p"}),
        (get_billing_link, {}),
    ],
)
async def test_nothing_about_paying_on_the_web_is_read_out_in_the_phone_app(
    billing_tool: StructuredTool, arguments: dict[str, str]
) -> None:
    asked = _asked(conversation_source="mobile")
    assert await billing_tool.ainvoke(arguments, asked) == PHONE_RULE


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({"status": None}, "25.00 USD on 2026-03-14: unknown"),
        (
            {"status": "failed", "error_message": "Do not honour"},
            "25.00 USD on 2026-03-14: failed\nThe bank said: Do not honour",
        ),
        (
            {"status": "failed", "error_code": "DECLINED"},
            "25.00 USD on 2026-03-14: failed\nThe bank said: DECLINED",
        ),
        (
            {
                "status": "succeeded",
                "refunds": [PaymentRefund(status="review", amount=None, created_at=NOW)],
            },
            "25.00 USD on 2026-03-14: succeeded\nRefund of unknown on 2026-03-14: review",
        ),
    ],
)
async def test_a_charge_says_what_is_known_of_it_and_no_more(
    changes: dict[str, object], said: str
) -> None:
    payment = PaymentDetail.model_validate(
        {"payment_id": "p", "amount": 2500, "currency": "USD", "created_at": NOW, **changes}
    )
    read = AsyncMock(return_value=payment)
    with patch(f"{MODULE}.payment_service.get_payment", read):
        assert await get_payment_details.ainvoke({"payment_id": "p"}, _asked()) == said
    read.assert_awaited_once_with(FAKE_USER_ID, "p")


async def test_an_invoice_is_the_users_own_and_needs_a_chat_to_land_in() -> None:
    read = AsyncMock(return_value=b"%PDF")
    with (
        patch(f"{MODULE}.payment_service.get_invoice_pdf_bytes", read),
        patch(f"{MODULE}.write_session_file", AsyncMock(return_value=(None, "/w/i.pdf"))),
    ):
        await save_invoice.ainvoke({"payment_id": "pay_1"}, _asked())
        with patch(f"{MODULE}.get_session_id", return_value=None):
            nowhere = await save_invoice.ainvoke({"payment_id": "pay_1"}, _asked())
    read.assert_awaited_once_with(FAKE_USER_ID, "pay_1")
    assert nowhere == "Error: an invoice is saved into a chat's files, and this run has no chat"


async def test_the_billing_link_comes_with_what_it_does_and_how_to_treat_it() -> None:
    link = AsyncMock(return_value=CustomerPortalLink(url="https://billing.test/s/1"))
    with patch(f"{MODULE}.payment_service.get_customer_portal_url", link):
        said = await get_billing_link.ainvoke({}, _asked())
    assert said == (
        "https://billing.test/s/1\nTheir own billing page: past invoices, the card on file, "
        "cancelling and starting again. It signs them in, so give it to nobody else, and it stops "
        "working soon."
    )
