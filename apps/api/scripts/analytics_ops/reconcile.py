"""Print PostHog next to its ground truth for every signal the dashboards report, and fail on drift.

Ground truth is Postgres: users, conversations and their entries, processed_webhooks
(the sellers' own deliveries, kept 30 days), subscriptions, support_requests and the
llm_calls ledger. PostHog is read unfiltered, so both sides include test accounts.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.constants.chat import ConversationSource
from app.constants.payments import SUBSCRIPTION_UNCHANGED_MESSAGE
from app.db.repositories.analytics_ground_truth import analytics_ground_truth
from app.models.apple_purchase_models import AppleNoticeKind
from app.models.webhook_models import DodoWebhookEventType
from shared.py.analytics.catalog.agents import AiLlmCallCompleted
from shared.py.analytics.catalog.auth import UserSignedUp
from shared.py.analytics.catalog.billing import (
    PaymentFailed,
    PaymentSucceeded,
    SubscriptionActivated,
    SubscriptionCancelled,
    SubscriptionRenewed,
)
from shared.py.analytics.catalog.chat import ChatMessageSubmitted
from shared.py.analytics.catalog.support import SupportFormSubmitted

from .posthog_api import PostHogReader

# processed_webhooks rows expire 30 days after processed_at (its TTL index).
WEBHOOK_RETENTION_DAYS = 30
# Whole days end at today's midnight, so one day less keeps the start inside retention at any hour.
MAX_WINDOW_DAYS = WEBHOOK_RETENTION_DAYS - 1
# Provider-reported cost: the ledger and PostHog may round differently per call.
COST_TOLERANCE = 0.005
LLM_GENERATION_EVENT = "$ai_generation"
# Conversations no human typed into: the agent's own scheduled and background turns.
NON_HUMAN_SOURCES = frozenset({ConversationSource.WORKFLOW_SYSTEM, ConversationSource.BACKGROUND})
# PostHog has no separate web and desktop source, so each side counts the two as one.
WEB_AND_DESKTOP = "web+desktop"
UNSOURCED_CLIENTS = frozenset({ConversationSource.WEB.value, ConversationSource.DESKTOP.value})

# Each PostHog transition event against the Dodo delivery type that causes it.
WEBHOOK_EVENTS: dict[str, DodoWebhookEventType] = {
    PaymentSucceeded.event: DodoWebhookEventType.PAYMENT_SUCCEEDED,
    PaymentFailed.event: DodoWebhookEventType.PAYMENT_FAILED,
    SubscriptionActivated.event: DodoWebhookEventType.SUBSCRIPTION_ACTIVE,
    SubscriptionRenewed.event: DodoWebhookEventType.SUBSCRIPTION_RENEWED,
    SubscriptionCancelled.event: DodoWebhookEventType.SUBSCRIPTION_CANCELLED,
}
# Apple's notifications that cause each event; a first purchase and a renewal are also a payment.
APPLE_EVENTS: dict[str, tuple[AppleNoticeKind, ...]] = {
    PaymentSucceeded.event: (AppleNoticeKind.SUBSCRIBED, AppleNoticeKind.RENEWED),
    SubscriptionActivated.event: (AppleNoticeKind.SUBSCRIBED,),
    SubscriptionRenewed.event: (AppleNoticeKind.RENEWED,),
}
# The ledger field naming the one thing each delivery type changes: deliveries
# sharing it are one state change, which is what the PostHog event counts.
STATE_CHANGE_KEYS: dict[DodoWebhookEventType, str] = {
    DodoWebhookEventType.PAYMENT_SUCCEEDED: "payment_id",
    DodoWebhookEventType.PAYMENT_FAILED: "payment_id",
    # Activation and cancellation happen once per subscription; a repeat report changes nothing.
    DodoWebhookEventType.SUBSCRIPTION_ACTIVE: "subscription_id",
    DodoWebhookEventType.SUBSCRIPTION_CANCELLED: "subscription_id",
    # Each renewal is a new period of the same subscription, so every applied delivery is a change.
    DodoWebhookEventType.SUBSCRIPTION_RENEWED: "webhook_id",
}
# Dodo's first-period renewal, seconds after activation, finds the row already in that state and fires nothing.
UNCHANGED_RENEWAL = (DodoWebhookEventType.SUBSCRIPTION_RENEWED, SUBSCRIPTION_UNCHANGED_MESSAGE)
# An in-app cancel gets no Dodo webhook; the row's flag and the time the reducer applied it record it.
IN_APP_CANCELS_SOURCE = "subscriptions cancel_at_next_billing_date by last_event_at"
COUNTED_EVENTS = (UserSignedUp.event, SupportFormSubmitted.event, *WEBHOOK_EVENTS)

# Every events query is bounded by the same half-open UTC window, passed as {start} and {end}.
EVENT_COUNTS_HOGQL = (
    "SELECT event, count() FROM events "
    "WHERE timestamp >= toDateTime({start}, 'UTC') AND timestamp < toDateTime({end}, 'UTC') "
    "AND event IN {events} GROUP BY event"
)
MESSAGES_HOGQL = (
    "SELECT toString(properties.source), count() FROM events "
    "WHERE timestamp >= toDateTime({start}, 'UTC') AND timestamp < toDateTime({end}, 'UTC') "
    "AND event = {event} GROUP BY 1"
)
LLM_COST_HOGQL = (
    "SELECT sumIf(toFloat(properties.cost_usd), event = {llm_event}), "
    "sumIf(toFloat(properties.$ai_total_cost_usd), event = {generation_event}) FROM events "
    "WHERE timestamp >= toDateTime({start}, 'UTC') AND timestamp < toDateTime({end}, 'UTC') "
    "AND event IN ({llm_event}, {generation_event})"
)
SUBSCRIBED_PERSONS_HOGQL = "SELECT count() FROM persons WHERE properties.is_subscribed = true"


@dataclass(frozen=True)
class Row:
    """One signal: what PostHog says, what the truth says, and how far apart they may be."""

    signal: str
    posthog: float
    truth: float
    truth_source: str
    relative_tolerance: float = 0.0

    @property
    def matches(self) -> bool:
        """Whether the two sides agree within the tolerance."""
        return abs(self.posthog - self.truth) <= self.relative_tolerance * abs(self.truth)


@dataclass(frozen=True)
class Window:
    """The half-open UTC window [start, end) both sides are counted over."""

    start: datetime
    end: datetime

    @classmethod
    def last_days(cls, days: int, now: datetime) -> Window:
        """Return the window of whole UTC days ending at the start of today."""
        end = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        return cls(start=end - timedelta(days=days), end=end)

    def hogql_values(self) -> dict[str, object]:
        """Return the window as HogQL placeholder values."""
        return {
            "start": self.start.strftime("%Y-%m-%d %H:%M:%S"),
            "end": self.end.strftime("%Y-%m-%d %H:%M:%S"),
        }


@dataclass(frozen=True)
class Signals:
    """One side's count of every signal the dashboards report, over one window."""

    signups: int
    support_requests: int
    subscriptions_started: int
    # Per PostHog billing event name; the truth side counts the Dodo deliveries that cause each.
    billing: Mapping[str, int]
    messages_by_source: Mapping[str, int]
    llm_cost_usd: float
    subscribers_now: int


def _bucket(source: str) -> str:
    return WEB_AND_DESKTOP if source in UNSOURCED_CLIENTS else source


def posthog_signals(posthog: PostHogReader, window: Window) -> Signals:
    """Read every signal from PostHog, unfiltered, over window."""
    span = window.hogql_values()
    counts = {
        str(event): int(str(count))
        for event, count in posthog.hogql(
            EVENT_COUNTS_HOGQL, {**span, "events": list(COUNTED_EVENTS)}
        )
    }
    messages: Counter[str] = Counter()
    for source, count in posthog.hogql(
        MESSAGES_HOGQL, {**span, "event": ChatMessageSubmitted.event}
    ):
        messages[_bucket(str(source))] += int(str(count))
    ((one_shot, generations),) = posthog.hogql(
        LLM_COST_HOGQL,
        {**span, "llm_event": AiLlmCallCompleted.event, "generation_event": LLM_GENERATION_EVENT},
    )
    ((subscribed,),) = posthog.hogql(SUBSCRIBED_PERSONS_HOGQL)
    return Signals(
        signups=counts.get(UserSignedUp.event, 0),
        support_requests=counts.get(SupportFormSubmitted.event, 0),
        subscriptions_started=counts.get(SubscriptionActivated.event, 0),
        billing={event: counts.get(event, 0) for event in WEBHOOK_EVENTS},
        messages_by_source=dict(messages),
        llm_cost_usd=float(str(one_shot or 0)) + float(str(generations or 0)),
        subscribers_now=int(str(subscribed)),
    )


async def human_messages_by_source(window: Window) -> dict[str, int]:
    """Count user-typed messages per bucketed source, the agent's own conversations left out."""
    counts: Counter[str] = Counter()
    by_source = await analytics_ground_truth.user_messages_by_source_between(
        window.start, window.end
    )
    for source, count in by_source.items():
        if source not in NON_HUMAN_SOURCES:
            counts[_bucket(source)] += count
    return dict(counts)


async def truth_signals(window: Window) -> Signals:
    """Read every signal's ground truth from Postgres over window; subscribers are counted as of now."""
    truth = analytics_ground_truth
    webhooks = await truth.webhook_state_changes_between(
        window.start,
        window.end,
        change_columns=STATE_CHANGE_KEYS,
        unchanged=UNCHANGED_RENEWAL,
    )
    apple = await truth.apple_notifications_between(window.start, window.end)
    return Signals(
        signups=await truth.signups_between(window.start, window.end),
        support_requests=await truth.support_requests_from_users_between(window.start, window.end),
        subscriptions_started=await truth.subscriptions_started_between(window.start, window.end),
        billing={
            event: webhooks.get(kind.value, 0)
            + sum(apple.get(name.value, 0) for name in APPLE_EVENTS.get(event, ()))
            for event, kind in WEBHOOK_EVENTS.items()
        }
        | {
            SubscriptionCancelled.event: await truth.subscriptions_cancelled_between(
                window.start, window.end
            )
        },
        messages_by_source=await human_messages_by_source(window),
        llm_cost_usd=await truth.llm_cost_between(window.start, window.end),
        subscribers_now=await truth.paying_users_now(),
    )


def compare(posthog: Signals, truth: Signals) -> list[Row]:
    """Pair each PostHog signal with its truth; a $0 discount-code subscription counts as a subscriber."""
    rows = [
        Row("signups", posthog.signups, truth.signups, "users.created_at"),
        Row(
            "support requests",
            posthog.support_requests,
            truth.support_requests,
            "support_requests.created_at",
        ),
        Row(
            f"{SubscriptionActivated.event} (rows)",
            posthog.subscriptions_started,
            truth.subscriptions_started,
            "subscriptions.created_at",
        ),
    ]
    rows += [
        Row(
            event,
            posthog.billing[event],
            truth.billing[event],
            f"processed_webhooks {WEBHOOK_EVENTS[event].value} by {STATE_CHANGE_KEYS[WEBHOOK_EVENTS[event]]}"
            + (" + Apple's notifications" if event in APPLE_EVENTS else "")
            + (f" + {IN_APP_CANCELS_SOURCE}" if event == SubscriptionCancelled.event else ""),
        )
        for event in WEBHOOK_EVENTS
    ]
    sources = sorted(posthog.messages_by_source.keys() | truth.messages_by_source.keys())
    rows += [
        Row(
            f"messages, {source}",
            posthog.messages_by_source.get(source, 0),
            truth.messages_by_source.get(source, 0),
            "conversation_entries kind=user_message",
        )
        for source in sources
    ]
    rows += [
        Row(
            "LLM cost (USD)",
            posthog.llm_cost_usd,
            truth.llm_cost_usd,
            "llm_calls.cost_usd",
            COST_TOLERANCE,
        ),
        Row(
            "active subscribers (now)",
            posthog.subscribers_now,
            truth.subscribers_now,
            "subscriptions status=active",
        ),
    ]
    return rows


def render(rows: Iterable[Row]) -> str:
    """Return the rows as an aligned table."""
    header = ("", "signal", "posthog", "truth", "truth source")
    lines = [
        (
            "ok" if row.matches else "XX",
            row.signal,
            f"{row.posthog:g}",
            f"{row.truth:g}",
            row.truth_source,
        )
        for row in rows
    ]
    widths = [max(len(line[i]) for line in [header, *lines]) for i in range(len(header))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(line, widths, strict=True))
        for line in [header, *lines]
    )


def reconcile(posthog: PostHogReader, truth: Signals, window: Window) -> list[Row]:
    """Build every row of the reconciliation table against truth read over the same window."""
    return compare(posthog_signals(posthog, window), truth)
