"""Read-only aggregates that product analytics is reconciled against (scripts/analytics_ops).

Every read spans several domains' tables, so it lives here rather than in any one domain's
repository. Nothing here writes. Windows are half-open: start <= t < end.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, Executable, and_, case, distinct, func, not_, select, union
from sqlalchemy.orm import InstrumentedAttribute

from app.constants.apple_purchases import APPLE_TAKEN_BACK
from app.constants.llm_ledger import LlmStep
from app.db.tables.billing import ProcessedWebhookRow, SubscriptionRow
from app.db.tables.content import SupportRequestRow
from app.db.tables.conversations import ConversationEntryRow, ConversationRow
from app.db.tables.identity import UserRow
from app.db.tables.usage import LLMCallRow
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.conversation_log_models import EntryKind
from app.models.payment_models import SubscriptionStatus
from app.models.webhook_models import DodoWebhookEventType, WebhookProcessingStatus

#: The conversation_entries.body keys the user-turn count reads.
_FIRST_CONTACT = "first_contact"
_TODO_RUN_WAKE = "todo_run_wake"


@dataclass(frozen=True)
class UserCreated:
    """A user's id and when the account was created."""

    user_id: str
    created_at: datetime


@dataclass(frozen=True)
class UserEmail:
    """A user's id and stored email."""

    user_id: str
    email: str


#: The processed_webhooks columns a delivery's state change can be keyed by.
CHANGE_COLUMNS = {
    "payment_id": ProcessedWebhookRow.payment_id,
    "subscription_id": ProcessedWebhookRow.subscription_id,
    "webhook_id": ProcessedWebhookRow.webhook_id,
}


def _within(
    column: InstrumentedAttribute[datetime] | InstrumentedAttribute[datetime | None],
    start: datetime,
    end: datetime,
) -> ColumnElement[bool]:
    return and_(column >= start, column < end)


@unit_of_work
async def _rows(statement: Executable) -> Sequence[tuple[object, ...]]:
    uow = current_unit()
    return [tuple(row) for row in (await uow.execute(statement)).all()]


async def _count(statement: Executable) -> int:
    ((counted,),) = await _rows(statement)
    return int(str(counted))


def _processed_between(start: datetime, end: datetime) -> ColumnElement[bool]:
    return and_(
        _within(ProcessedWebhookRow.processed_at, start, end),
        ProcessedWebhookRow.status == WebhookProcessingStatus.PROCESSED.value,
    )


#: A notification's name without its subtype, as Apple's deliveries store "NAME.SUBTYPE".
_APPLE_NAME = func.split_part(ProcessedWebhookRow.event_type, ".", 1)


class AnalyticsGroundTruth:
    """The stored facts each dashboard signal counts."""

    async def signups_between(self, start: datetime, end: datetime) -> int:
        return await _count(select(func.count()).where(_within(UserRow.created_at, start, end)))

    async def support_requests_from_users_between(self, start: datetime, end: datetime) -> int:
        """Count requests filed signed in; a visitor's request has no user to match an event to."""
        return await _count(
            select(func.count()).where(
                _within(SupportRequestRow.created_at, start, end),
                SupportRequestRow.user_id.is_not(None),
            )
        )

    async def subscriptions_started_between(self, start: datetime, end: datetime) -> int:
        return await _count(
            select(func.count()).where(
                _within(SubscriptionRow.created_at, start, end),
                SubscriptionRow.is_test_purchase.is_(False),
            )
        )

    async def webhook_state_changes_between(
        self,
        start: datetime,
        end: datetime,
        *,
        change_columns: Mapping[DodoWebhookEventType, str],
        unchanged: tuple[DodoWebhookEventType, str],
    ) -> dict[str, int]:
        """Count each event type's distinct state changes among the processed deliveries.

        change_columns names, per event type, the CHANGE_COLUMNS column its deliveries share when
        they are one change (webhook_id otherwise); unchanged is the (event type, message) of a
        delivery that changed nothing.
        """
        change = case(
            *[
                (ProcessedWebhookRow.event_type == kind.value, CHANGE_COLUMNS[column])
                for kind, column in change_columns.items()
            ],
            else_=ProcessedWebhookRow.webhook_id,
        )
        unchanged_kind, unchanged_message = unchanged
        statement = (
            select(ProcessedWebhookRow.event_type, func.count(distinct(change)))
            .where(
                _processed_between(start, end),
                not_(
                    and_(
                        ProcessedWebhookRow.event_type == unchanged_kind.value,
                        ProcessedWebhookRow.message.is_not_distinct_from(unchanged_message),
                    )
                ),
            )
            .group_by(ProcessedWebhookRow.event_type)
        )
        return {str(kind): int(str(count)) for kind, count in await _rows(statement)}

    async def apple_notifications_between(self, start: datetime, end: datetime) -> dict[str, int]:
        """Count Apple's processed notifications by name, those about a test purchase left out."""
        statement = (
            select(_APPLE_NAME, func.count())
            .join(
                SubscriptionRow,
                SubscriptionRow.apple_original_transaction_id
                == ProcessedWebhookRow.subscription_id,
            )
            .where(_processed_between(start, end), SubscriptionRow.is_test_purchase.is_(False))
            .group_by(_APPLE_NAME)
        )
        return {str(name): int(str(count)) for name, count in await _rows(statement)}

    async def paying_users_now(self) -> int:
        """Count the users with an active subscription somebody is charged for."""
        return await _count(
            select(func.count(distinct(SubscriptionRow.user_id))).where(
                SubscriptionRow.status == SubscriptionStatus.ACTIVE.value,
                SubscriptionRow.is_test_purchase.is_(False),
            )
        )

    async def subscriptions_cancelled_between(self, start: datetime, end: datetime) -> int:
        """Count subscriptions cancelled through a seller's webhook or in the app.

        An in-app cancel gets no webhook: the row's flag and the time the reducer applied it record
        it. A later applied event overwrites last_event_at; that surfaces as drift, never a false match.
        """
        by_webhook = select(ProcessedWebhookRow.subscription_id).where(
            _processed_between(start, end),
            ProcessedWebhookRow.event_type == DodoWebhookEventType.SUBSCRIPTION_CANCELLED.value,
            ProcessedWebhookRow.subscription_id.is_not(None),
        )
        by_apple_refund = (
            select(ProcessedWebhookRow.subscription_id)
            .join(
                SubscriptionRow,
                SubscriptionRow.apple_original_transaction_id
                == ProcessedWebhookRow.subscription_id,
            )
            .where(
                _processed_between(start, end),
                _APPLE_NAME.in_(APPLE_TAKEN_BACK),
                SubscriptionRow.is_test_purchase.is_(False),
            )
        )
        flagged = select(
            func.coalesce(
                SubscriptionRow.dodo_subscription_id, SubscriptionRow.apple_original_transaction_id
            )
        ).where(
            SubscriptionRow.cancel_at_next_billing_date.is_(True),
            SubscriptionRow.is_test_purchase.is_(False),
            _within(SubscriptionRow.last_event_at, start, end),
        )
        cancelled = union(by_webhook, by_apple_refund, flagged).subquery()
        return await _count(select(func.count()).select_from(cancelled))

    async def llm_cost_between(self, start: datetime, end: datetime) -> float:
        """Sum the cost of the calls PostHog mirrors: every one but an embedding (capture_llm_call)."""
        totals = await _rows(
            select(func.coalesce(func.sum(LLMCallRow.cost_usd), 0.0)).where(
                _within(LLMCallRow.created_at, start, end),
                LLMCallRow.step.is_distinct_from(LlmStep.EMBEDDING.value),
            )
        )
        return float(str(totals[0][0]))

    async def mirrored_llm_call_ids_since(self, user_id: str, since: datetime) -> set[str]:
        """Return the ids of a user's calls since since that PostHog mirrors: all but embeddings."""
        rows = await _rows(
            select(LLMCallRow.id).where(
                LLMCallRow.user_id == user_id,
                LLMCallRow.created_at >= since,
                LLMCallRow.step.is_distinct_from(LlmStep.EMBEDDING.value),
            )
        )
        return {str(call_id) for (call_id,) in rows}

    async def user_messages_by_source_between(
        self, start: datetime, end: datetime
    ) -> dict[str, int]:
        """Count user-typed messages per conversation source, by each message's own time.

        A first-contact message was written at account linking, and a todo-run wake by its
        schedule or trigger: neither has a chat turn the user sent behind it. A system-generated
        conversation is the agent's own.
        """
        entry, head = ConversationEntryRow, ConversationRow
        statement = (
            select(head.source, func.count())
            .select_from(entry)
            .join(head)
            .where(
                entry.kind == EntryKind.USER_MESSAGE.value,
                _within(entry.at, start, end),
                entry.body[_FIRST_CONTACT].as_boolean().is_not(True),
                func.jsonb_typeof(entry.body[_TODO_RUN_WAKE]).is_distinct_from("object"),
                head.system_purpose.is_(None),
            )
            .group_by(head.source)
        )
        return {str(source): int(str(count)) for source, count in await _rows(statement)}

    async def users_created_before(self, cutoff: datetime) -> list[UserCreated]:
        rows = await _rows(
            select(UserRow.id, UserRow.created_at).where(UserRow.created_at < cutoff)
        )
        return [UserCreated(str(user_id), _aware(created)) for user_id, created in rows]

    async def earliest_user_created_at(self) -> datetime | None:
        return _maybe_aware((await _rows(select(func.min(UserRow.created_at))))[0][0])

    async def earliest_subscription_created_at(self) -> datetime | None:
        return _maybe_aware((await _rows(select(func.min(SubscriptionRow.created_at))))[0][0])

    async def user_emails(self) -> list[UserEmail]:
        rows = await _rows(select(UserRow.id, UserRow.email).where(UserRow.email.is_not(None)))
        return [UserEmail(str(user_id), str(email)) for user_id, email in rows]


def _aware(value: object) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"expected a timestamp, got {value!r}")
    return value


def _maybe_aware(value: object) -> datetime | None:
    return None if value is None else _aware(value)


analytics_ground_truth = AnalyticsGroundTruth()
