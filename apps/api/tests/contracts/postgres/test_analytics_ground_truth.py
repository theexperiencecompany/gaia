"""Reconciliation's ground-truth side on real Postgres: each aggregate counts exactly what its row claims."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TypedDict
import uuid

import pytest
from scripts.analytics_ops.reconcile import Signals, Window, truth_signals
from sqlalchemy import insert, update
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.llm_ledger import LlmStep
from app.constants.payments import SUBSCRIPTION_UNCHANGED_MESSAGE
from app.db.repositories.analytics_ground_truth import (
    UserCreated,
    _aware,
    analytics_ground_truth,
)
from app.db.repositories.llm_calls import llm_calls_repository
from app.db.repositories.processed_webhooks import processed_webhook_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.support_requests import support_request_repository
from app.db.tables.conversations import ConversationEntryRow, ConversationRow
from app.db.tables.identity import UserRow
from app.models.conversation_log_models import EntryKind
from app.models.llm_call_models import LLMCallDocument
from app.models.payment_models import ProcessedWebhookDocument, SubscriptionDocument
from app.models.support_models import SupportRequestDocument, SupportRequestType
from app.models.webhook_models import DodoWebhookEventType
from shared.py.ids import new_object_id

WINDOW = Window(datetime(2026, 9, 8, tzinfo=UTC), datetime(2026, 10, 8, tzinfo=UTC))
INSIDE = datetime(2026, 9, 20, 12, 0, tzinfo=UTC)
BEFORE = datetime(2026, 9, 7, 23, 59, tzinfo=UTC)
USER = "6812f0b3c9a14e2b7d5a91cc"

pytestmark = pytest.mark.usefixtures("pg_engine")


class _Message(TypedDict, total=False):
    kind: EntryKind
    at: datetime
    body: dict[str, object]


class _Conversation(TypedDict, total=False):
    source: str
    system_purpose: str
    messages: list[_Message]


def _message(kind: EntryKind, at: datetime, **body: object) -> _Message:
    return {"kind": kind, "at": at, "body": body}


async def _signals() -> Signals:
    return await truth_signals(WINDOW)


async def _seed(
    engine: AsyncEngine, make_user: MakeUser, conversations: list[_Conversation]
) -> None:
    """Store each conversation as the log does: a head, and one entry per message in order."""
    await make_user(USER)
    async with engine.begin() as connection:
        for conversation in conversations:
            conversation_id = f"c-{uuid.uuid4().hex}"
            messages = conversation.get("messages", [])
            await connection.execute(
                insert(ConversationRow).values(
                    conversation_id=conversation_id,
                    user_id=USER,
                    source=conversation.get("source", "web"),
                    system_purpose=conversation.get("system_purpose"),
                    log_head=len(messages),
                )
            )
            for seq, message in enumerate(messages, 1):
                await connection.execute(
                    insert(ConversationEntryRow).values(
                        id=new_object_id(),
                        conversation_id=conversation_id,
                        user_id=USER,
                        seq=seq,
                        entry_id=f"m{seq}",
                        kind=message["kind"].value,
                        at=message["at"],
                        text="x",
                        body=message.get("body", {}),
                    )
                )


async def test_messages_count_user_turns_by_their_own_time_per_source(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    await _seed(
        pg_engine,
        make_user,
        [
            # An old conversation: only the turn inside the window counts.
            {
                "source": "web",
                "messages": [
                    _message(EntryKind.USER_MESSAGE, BEFORE),
                    _message(EntryKind.USER_MESSAGE, INSIDE),
                    _message(EntryKind.REPLY, INSIDE),
                ],
            },
            {"source": "telegram", "messages": [_message(EntryKind.USER_MESSAGE, INSIDE)]},
            # The agent's own runs are not human messages.
            {"source": "workflow_system", "messages": [_message(EntryKind.USER_MESSAGE, INSIDE)]},
            {"source": "background", "messages": [_message(EntryKind.USER_MESSAGE, INSIDE)]},
        ],
    )

    assert (await _signals()).messages_by_source == {"web+desktop": 1, "telegram": 1}


async def test_web_and_desktop_are_one_bucket(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    await _seed(
        pg_engine,
        make_user,
        [
            {"source": "web", "messages": [_message(EntryKind.USER_MESSAGE, INSIDE)]},
            {"source": "desktop", "messages": [_message(EntryKind.USER_MESSAGE, INSIDE)]},
        ],
    )

    assert (await _signals()).messages_by_source == {"web+desktop": 2}


async def test_a_system_generated_conversations_user_turns_are_not_human(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    await _seed(
        pg_engine,
        make_user,
        [
            {
                "system_purpose": "workflow_execution",
                "messages": [_message(EntryKind.USER_MESSAGE, INSIDE)],
            },
            {"messages": [_message(EntryKind.USER_MESSAGE, INSIDE)]},
        ],
    )

    assert (await _signals()).messages_by_source == {"web+desktop": 1}


async def test_the_linking_message_written_as_first_contact_is_not_a_submitted_turn(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    await _seed(
        pg_engine,
        make_user,
        [
            {
                "source": "whatsapp",
                "messages": [
                    _message(EntryKind.USER_MESSAGE, INSIDE, first_contact=True),
                    _message(EntryKind.REPLY, INSIDE),
                    _message(EntryKind.USER_MESSAGE, INSIDE, first_contact=False),
                    _message(EntryKind.USER_MESSAGE, INSIDE, first_contact=False),
                ],
            }
        ],
    )

    assert (await _signals()).messages_by_source == {"whatsapp": 2}


async def test_a_tracked_todo_run_woken_by_a_schedule_or_trigger_is_not_a_human_turn(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    wake = {"kind": "schedule", "trigger_names": [], "approval_summary": None}
    await _seed(
        pg_engine,
        make_user,
        [
            {
                "messages": [
                    _message(EntryKind.USER_MESSAGE, INSIDE, todo_run_wake=wake),
                    _message(EntryKind.USER_MESSAGE, INSIDE, todo_run_wake=None),
                ],
            }
        ],
    )

    assert (await _signals()).messages_by_source == {"web+desktop": 1}


async def _delivery(webhook_id: str, event_type: str, **fields: object) -> None:
    await processed_webhook_repository.create(
        ProcessedWebhookDocument.model_validate(
            {
                "webhook_id": webhook_id,
                "event_type": event_type,
                "status": "processed",
                "processed_at": INSIDE,
                **fields,
            }
        )
    )


async def test_billing_counts_only_processed_deliveries_in_the_window() -> None:
    await _delivery("1", "payment.succeeded", payment_id="pay_a")
    await _delivery("2", "payment.succeeded", payment_id="pay_b")
    await _delivery("3", "payment.succeeded", payment_id="pay_c", status="ignored")
    await _delivery("4", "subscription.active", subscription_id="sub_a", processed_at=BEFORE)

    billing = (await _signals()).billing

    assert (billing["payment:succeeded"], billing["subscription:activated"]) == (2, 0)


async def test_billing_counts_each_state_change_once_not_each_delivery() -> None:
    # A second activation report for the same subscription changes nothing.
    await _delivery("a1", "subscription.active", subscription_id="sub_1")
    await _delivery("a2", "subscription.active", subscription_id="sub_1")
    # The user's own cancel already fired the event; Dodo's report is the same change.
    await _delivery("c1", "subscription.cancelled", subscription_id="sub_1")
    # Two deliveries naming one payment are one payment.
    await _delivery("p1", "payment.succeeded", payment_id="pay_1")
    await _delivery("p2", "payment.succeeded", payment_id="pay_1")
    await _delivery("p3", "payment.failed", payment_id="pay_2")
    # Every renewal is its own change, even of the same subscription.
    await _delivery("r1", "subscription.renewed", subscription_id="sub_1")
    await _delivery("r2", "subscription.renewed", subscription_id="sub_1")

    assert (await _signals()).billing == {
        "payment:succeeded": 1,
        "payment:failed": 1,
        "subscription:activated": 1,
        "subscription:renewed": 2,
        "subscription:cancelled": 1,
    }


async def test_a_renewal_the_reducer_found_already_applied_is_not_a_renewal() -> None:
    await _delivery("r1", "subscription.renewed", subscription_id="sub_1")
    # Dodo's first-period renewal seconds after activation changes nothing and fires nothing.
    await _delivery(
        "r2",
        "subscription.renewed",
        subscription_id="sub_2",
        message=SUBSCRIPTION_UNCHANGED_MESSAGE,
    )

    assert (await _signals()).billing["subscription:renewed"] == 1


async def _subscription(user_id: str, dodo_id: str, **fields: object) -> None:
    await subscription_repository.create(
        SubscriptionDocument.model_validate(
            {"dodo_subscription_id": dodo_id, "user_id": user_id, "status": "active", **fields}
        )
    )


async def test_cancellations_count_in_app_and_webhook_cancels_once_per_subscription(
    make_user: MakeUser,
) -> None:
    await make_user(USER)
    await _delivery("c1", "subscription.cancelled", subscription_id="sub_hook")
    await _delivery("c1b", "subscription.cancelled", subscription_id="sub_hook_too")
    await _delivery("c2", "subscription.cancelled", subscription_id="sub_both")
    await _delivery(
        "c3", "subscription.cancelled", subscription_id="sub_early", processed_at=BEFORE
    )
    await _delivery("a1", "subscription.active", subscription_id="sub_activated")
    await _delivery("c4", "subscription.cancelled")
    # An in-app cancel gets no Dodo webhook: only the row's flag and event time record it.
    for dodo_id, scheduled, at in (
        ("sub_both", True, INSIDE),
        ("sub_app", True, INSIDE),
        ("sub_app_too", True, INSIDE),
        ("sub_old", True, BEFORE),
        ("sub_renewing", False, INSIDE),
    ):
        await _subscription(
            USER,
            dodo_id,
            cancel_at_next_billing_date=scheduled,
            last_event_at=at,
            created_at=BEFORE,
        )

    assert (await _signals()).billing["subscription:cancelled"] == 5


async def test_apple_purchases_count_beside_dodos_and_test_purchases_do_not(
    make_user: MakeUser,
) -> None:
    await make_user(USER)
    for apple_id, is_test in (("2001", False), ("2002", True)):
        await subscription_repository.create(
            SubscriptionDocument.model_validate(
                {
                    "apple_original_transaction_id": apple_id,
                    "user_id": USER,
                    "status": "active",
                    "is_test_purchase": is_test,
                    "cancel_at_next_billing_date": is_test,
                    "last_event_at": INSIDE,
                    "created_at": INSIDE,
                }
            )
        )
        for event_type in ("SUBSCRIBED.INITIAL_BUY", "DID_RENEW", "DID_RENEW.BILLING_RECOVERY"):
            await _delivery(f"{apple_id}-{event_type}", event_type, subscription_id=apple_id)
    await _delivery("p1", "payment.succeeded", payment_id="pay_1")

    signals = await _signals()
    assert signals.billing == {
        "payment:succeeded": 4,
        "payment:failed": 0,
        "subscription:activated": 1,
        "subscription:renewed": 2,
        "subscription:cancelled": 0,
    }
    assert (signals.subscriptions_started, signals.subscribers_now) == (1, 1)

    for apple_id in ("2001", "2002"):
        await _delivery(f"{apple_id}-refund", "REFUND", subscription_id=apple_id)
    assert (await _signals()).billing["subscription:cancelled"] == 1


async def _apple_row(user_id: str, apple_id: str, **fields: object) -> None:
    await subscription_repository.create(
        SubscriptionDocument.model_validate(
            {
                "apple_original_transaction_id": apple_id,
                "user_id": user_id,
                "status": "active",
                "created_at": BEFORE,
                **fields,
            }
        )
    )


async def test_apples_notifications_count_when_processed_in_the_window_and_really_paid(
    make_user: MakeUser,
) -> None:
    await make_user(USER)
    await _apple_row(USER, "real")
    await _apple_row(USER, "sandbox", status="expired", is_test_purchase=True)
    renewed = "DID_RENEW.BILLING_RECOVERY"
    await _delivery("n1", "DID_RENEW", subscription_id="real")
    await _delivery("n2", renewed, subscription_id="real")
    await _delivery("n3", renewed, subscription_id="real", processed_at=BEFORE)
    await _delivery("n4", renewed, subscription_id="real", status="ignored")
    await _delivery("n5", renewed, subscription_id="sandbox")

    assert (await _signals()).billing["subscription:renewed"] == 2


async def test_apples_refunds_and_cancels_count_once_per_real_subscription(
    make_user: MakeUser,
) -> None:
    await make_user(USER)
    ended = {"status": "cancelled"}
    await _apple_row(
        USER, "refunded", cancel_at_next_billing_date=True, last_event_at=INSIDE, **ended
    )
    await _apple_row(USER, "revoked", **ended)
    await _apple_row(USER, "long-ago", **ended)
    await _apple_row(USER, "sandbox", is_test_purchase=True, **ended)
    await _apple_row(USER, "sandbox-too", is_test_purchase=True, **ended)
    await _apple_row(USER, "turned-off", cancel_at_next_billing_date=True, last_event_at=INSIDE)
    other = await make_user(new_object_id())
    await _apple_row(other, "off-too", cancel_at_next_billing_date=True, last_event_at=INSIDE)
    await _apple_row(
        USER,
        "sandbox-off",
        status="expired",
        cancel_at_next_billing_date=True,
        last_event_at=INSIDE,
        is_test_purchase=True,
    )
    await _delivery("r1", "REFUND", subscription_id="refunded")
    await _delivery("r2", "REVOKE", subscription_id="revoked")
    await _delivery("r3", "REFUND", subscription_id="long-ago", processed_at=BEFORE)
    await _delivery("r4", "REFUND", subscription_id="sandbox")
    await _delivery("r4b", "REFUND", subscription_id="sandbox-too")
    await _delivery("r5", "DID_RENEW", subscription_id="turned-off")

    # One count per kind, so losing any one kind or name changes the total.
    assert (await _signals()).billing["subscription:cancelled"] == 4


async def test_someone_paying_both_sellers_is_one_subscriber_and_a_sandbox_buyer_none(
    make_user: MakeUser,
) -> None:
    await make_user(USER)
    await _subscription(USER, "sub_web")
    await _apple_row(USER, "also-apple")
    tester = await make_user(new_object_id())
    await _apple_row(tester, "sandbox", is_test_purchase=True)

    assert (await _signals()).subscribers_now == 1


def _call(**fields: object) -> LLMCallDocument:
    return LLMCallDocument.model_validate(
        {
            "agent_name": "comms_agent",
            "background": False,
            "charge_to_budget": True,
            "model_requested": "m",
            "cost_source": "table",
            **fields,
        }
    )


async def test_signups_support_subscriptions_and_cost_count_by_created_at(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    users = {name: new_object_id() for name in ("a", "b", "c")}
    for user_id in users.values():
        await make_user(user_id)
    async with pg_engine.begin() as connection:
        await connection.execute(
            update(UserRow).where(UserRow.id == users["a"]).values(created_at=INSIDE)
        )
        await connection.execute(
            update(UserRow).where(UserRow.id != users["a"]).values(created_at=BEFORE)
        )
    for user_id in (users["a"], None):
        await support_request_repository.create(
            SupportRequestDocument.model_validate(
                {
                    "id": str(uuid.uuid4()),
                    "user_id": user_id,
                    "ticket_id": f"GAIA-{uuid.uuid4().hex[:8]}",
                    "user_email": "u@example.com",
                    "type": SupportRequestType.SUPPORT,
                    "title": "Help",
                    "description": "Something is broken",
                    "created_at": INSIDE,
                }
            )
        )
    await _subscription(users["a"], "sub_a", created_at=INSIDE)
    # A $0 discount-code subscription is a subscriber too.
    await _subscription(users["b"], "sub_b", created_at=BEFORE, recurring_pre_tax_amount=0)
    await _subscription(users["c"], "sub_c", created_at=INSIDE, status="expired")
    for cost, at in ((0.25, INSIDE), (0.5, INSIDE), (9.0, BEFORE)):
        await llm_calls_repository.create(_call(cost_usd=cost, created_at=at))

    signals = await _signals()

    # A visitor's ticket has no user, so no support:form_submitted to reconcile it against.
    assert (signals.signups, signals.support_requests, signals.subscriptions_started) == (1, 1, 2)
    assert signals.llm_cost_usd == pytest.approx(0.75)
    # Active now, whenever it started.
    assert signals.subscribers_now == 2


async def test_the_backfill_reads_users_by_signup_time_with_the_earliest_of_each_kind(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    early, late = new_object_id(), new_object_id()
    for user_id in (early, late):
        await make_user(user_id)
    async with pg_engine.begin() as connection:
        for user_id, created_at, email in (
            (early, BEFORE, "early@example.com"),
            (late, INSIDE, "late@example.com"),
        ):
            await connection.execute(
                update(UserRow)
                .where(UserRow.id == user_id)
                .values(created_at=created_at, email=email)
            )
    await _subscription(late, "sub_late", created_at=INSIDE)
    await _subscription(early, "sub_early", created_at=BEFORE)

    assert await analytics_ground_truth.users_created_before(INSIDE) == [UserCreated(early, BEFORE)]
    assert await analytics_ground_truth.earliest_user_created_at() == BEFORE
    assert await analytics_ground_truth.earliest_subscription_created_at() == BEFORE
    assert sorted(
        (user.user_id, user.email) for user in await analytics_ground_truth.user_emails()
    ) == sorted([(early, "early@example.com"), (late, "late@example.com")])


async def test_the_backfill_reads_nothing_earliest_from_an_empty_database() -> None:
    assert await analytics_ground_truth.earliest_user_created_at() is None
    assert await analytics_ground_truth.earliest_subscription_created_at() is None
    assert await analytics_ground_truth.users_created_before(INSIDE) == []
    assert await analytics_ground_truth.user_emails() == []


async def test_a_users_mirrored_calls_are_read_from_the_since_instant_inclusive(
    make_user: MakeUser,
) -> None:
    await make_user(USER)
    before, *inside = [
        (await llm_calls_repository.create(_call(user_id=USER, created_at=at, cost_usd=0.1))).id
        for at in (BEFORE, INSIDE, INSIDE)
    ]
    # An embedding stays in the ledger alone, as capture_llm_call leaves it.
    await llm_calls_repository.create(
        _call(user_id=USER, created_at=INSIDE, cost_usd=0.1, step=LlmStep.EMBEDDING)
    )
    other = await make_user(new_object_id())
    await llm_calls_repository.create(_call(user_id=other, created_at=INSIDE, cost_usd=0.1))

    assert await analytics_ground_truth.mirrored_llm_call_ids_since(USER, INSIDE) == set(inside)
    assert await analytics_ground_truth.mirrored_llm_call_ids_since(USER, BEFORE) == {
        before,
        *inside,
    }


async def test_a_window_includes_its_start_and_excludes_its_end(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    moments = {
        "before": WINDOW.start - timedelta(seconds=1),
        "at_start": WINDOW.start,
        "inside": INSIDE,
        "at_end": WINDOW.end,
        "after": WINDOW.end + timedelta(seconds=1),
    }
    for moment in moments.values():
        user_id = await make_user(new_object_id())
        async with pg_engine.begin() as connection:
            await connection.execute(
                update(UserRow).where(UserRow.id == user_id).values(created_at=moment)
            )

    assert (await _signals()).signups == 2


def test_a_value_that_is_not_a_timestamp_is_refused_by_name() -> None:
    with pytest.raises(TypeError, match="expected a timestamp, got 'yesterday'"):
        _aware("yesterday")


async def test_an_event_type_with_no_named_column_counts_each_delivery() -> None:
    await _delivery("w1", "payment.succeeded", payment_id="pay_1")
    await _delivery("w2", "payment.succeeded", payment_id="pay_1")

    counted = await analytics_ground_truth.webhook_state_changes_between(
        WINDOW.start,
        WINDOW.end,
        change_columns={DodoWebhookEventType.PAYMENT_FAILED: "payment_id"},
        unchanged=(DodoWebhookEventType.SUBSCRIPTION_RENEWED, SUBSCRIPTION_UNCHANGED_MESSAGE),
    )

    assert counted == {"payment.succeeded": 2}


async def test_the_unchanged_message_excludes_only_its_own_event_type() -> None:
    await _delivery(
        "u1",
        "subscription.renewed",
        subscription_id="sub_1",
        message=SUBSCRIPTION_UNCHANGED_MESSAGE,
    )
    await _delivery(
        "u2", "payment.succeeded", payment_id="pay_1", message=SUBSCRIPTION_UNCHANGED_MESSAGE
    )

    billing = (await _signals()).billing

    assert (billing["subscription:renewed"], billing["payment:succeeded"]) == (0, 1)


async def test_only_support_requests_inside_the_window_are_counted(make_user: MakeUser) -> None:
    await make_user(USER)
    for at in (BEFORE, INSIDE, WINDOW.end):
        await support_request_repository.create(
            SupportRequestDocument.model_validate(
                {
                    "id": str(uuid.uuid4()),
                    "user_id": USER,
                    "ticket_id": f"GAIA-{uuid.uuid4().hex[:8]}",
                    "user_email": "u@example.com",
                    "type": SupportRequestType.SUPPORT,
                    "title": "Help",
                    "description": "Something is broken",
                    "created_at": at,
                }
            )
        )

    assert (await _signals()).support_requests == 1


async def test_a_window_with_no_calls_costs_nothing() -> None:
    assert await analytics_ground_truth.llm_cost_between(WINDOW.start, WINDOW.end) == 0.0
