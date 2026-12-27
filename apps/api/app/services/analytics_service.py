"""Server-side PostHog capture: catalog events only, attributed to an AnalyticsId."""

import asyncio
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TypeAlias, cast

from posthog import Posthog

from app.constants.agents import PLAYBOOK_LEARN_LABEL
from app.constants.analytics import (
    AGENT_RUN_CANCELLED_REASON,
    ANALYTICS_DAY_TIMEZONE,
    AT_MOST_ONCE_KEY_PREFIX,
    AT_MOST_ONCE_TASK_NAME,
    POSTHOG_PROVIDER_KEY,
)
from app.constants.briefing import (
    BRIEF_COMPOSITION_LABEL,
    BRIEF_HEADING_CHECK_LABEL,
    BRIEF_QUIET_NOTE_LABEL,
    BRIEF_VOICE_LABEL,
)
from app.constants.browser import BROWSER_PAGE_CHECK_LABEL
from app.constants.llm import (
    AUDIO_TRANSCRIPTION_LABEL,
    HISTORY_FOLD_LABEL,
    IMAGE_GENERATION_LABEL,
)
from app.constants.llm_ledger import (
    ASKS_BACK_LABEL,
    DOCUMENT_CHUNK_LABEL,
    EMAIL_VERDICT_LABEL,
    EMBEDDING_LABEL,
    HIL_INSTEAD_LABEL,
    HIL_INTENT_LABEL,
    ONLY_ASKS_LABEL,
    PROVIDER_PROBE_LABEL,
    REACTION_ACK_LABEL,
    SETS_LIMIT_LABEL,
    TRIGGER_GATE_LABEL,
)
from app.constants.mail_groups import SAME_ANSWER_LABEL, SORT_LABEL
from app.constants.mail_threads import MAIL_THREAD_LABEL
from app.constants.meetings import MEETING_BRIEF_LABEL
from app.constants.notifications import TELL_TASK
from app.constants.platform_links import DAY_ZERO_HELLO_TASK
from app.constants.scouts import SCOUT_LEARN_LABEL
from app.constants.task_work import DESK_REPORT_LABEL, DESK_SORT_LABEL
from app.constants.tasks import FROM_WHAT_IT_HAS_LABEL, REWRITE_LABEL
from app.core.lazy_loader import providers
from app.db.redis import redis_cache
from app.utils.background_tasks import spawn_background_task
from shared.py.analytics import AnalyticsId, Dedupe, PostHogCapture, UserId, prepare_capture
from shared.py.analytics.activity import is_active_use
from shared.py.analytics.catalog.agents import AgentRunCompleted, AgentRunFailed, AgentRunStarted
from shared.py.analytics.catalog.attribution import Actor
from shared.py.analytics.catalog.auth import UserActive, UserLoggedIn, UserSignedUp
from shared.py.analytics.catalog.base import ServerEvent, Surface
from shared.py.analytics.catalog.billing import (
    SubscriptionActivated,
    SubscriptionCancelled,
    SubscriptionExpired,
    SubscriptionLapsed,
    SubscriptionRenewed,
)
from shared.py.analytics.context import analytics_context, current_analytics_context
from shared.py.wide_events import log


class AIFeature(StrEnum):
    """The product capability a metered model call was made on behalf of.

    Each member owns the auxiliary label values that roll up to it, so there is
    no second table to keep in sync; test_every_feature_is_reachable fails on a
    member declared with none. Coarser than the labels on purpose: the
    onboarding one-shots roll up to ONBOARDING while keeping their own labels.
    Which integration ran is agent_name, an open string not ours to close.
    """

    _labels: tuple[str, ...]

    def __new__(cls, value: str, labels: tuple[str, ...] = ()) -> "AIFeature":
        member = str.__new__(cls, value)
        member._value_ = value
        member._labels = labels
        return member

    @property
    def labels(self) -> tuple[str, ...]:
        """The auxiliary call labels booked to this feature."""
        return self._labels

    @classmethod
    def for_label(cls, label: str) -> "AIFeature":
        """Return the feature a one-shot's label belongs to, or UNATTRIBUTED."""
        return _FEATURE_BY_LABEL.get(label, cls.UNATTRIBUTED)

    # Graph-tier spend, attributed from the agent; chat also owns the tap-back decision.
    CHAT = "chat", (REACTION_ACK_LABEL,)
    INTEGRATION = "integration"

    TASK = (
        "task",
        (
            "playbook_ask_fill",
            "playbook_narration",
            PLAYBOOK_LEARN_LABEL,
            "task_reminder_follow_up",
            "task_offer",
            "task_watch_count",
            "task_watch_list",
            "task_watch_look",
            "task_watch_news",
            "task_watch_plan",
            "task_watch_setup",
            MAIL_THREAD_LABEL,
            DESK_SORT_LABEL,
            DESK_REPORT_LABEL,
            SORT_LABEL,
            SAME_ANSWER_LABEL,
            REWRITE_LABEL,
            FROM_WHAT_IT_HAS_LABEL,
            ASKS_BACK_LABEL,
            HIL_INSTEAD_LABEL,
            ONLY_ASKS_LABEL,
            SETS_LIMIT_LABEL,
            MEETING_BRIEF_LABEL,
        ),
    )
    MEMORY = "memory", ("profile_extraction",)
    VISION = "vision", ("image_to_text", "tool_media_vision", "vision_fallback")
    HIL = (
        "hil",
        ("hil_tool_classification", "hil_tool_read_only_classification", HIL_INTENT_LABEL),
    )
    #: Whether an arriving event is worth waking a workflow, a todo or the desk for.
    EVENT_GATE = "event_gate", (TRIGGER_GATE_LABEL, EMAIL_VERDICT_LABEL)
    ONBOARDING = (
        "onboarding",
        (
            "onboarding_first_question",
            "onboarding_inbox_triage",
            "onboarding_social_profile",
            "onboarding_writing_style",
            "onboarding_writing_style_example",
            DAY_ZERO_HELLO_TASK,
        ),
    )
    PROFILE = "profile", ("holo_card",)
    INTEGRATION_INFERENCE = (
        "integration_inference",
        (
            "integration_category",
            "integration_content",
        ),
    )
    FILE_EXTRACTION = (
        "file_extraction",
        ("file_image_summary", "file_text_summary", DOCUMENT_CHUNK_LABEL),
    )
    FOLLOW_UPS = "follow_ups", ("follow_up_actions",)
    RESEARCH = "research", ("research_queries",)
    BRIEFING = (
        "briefing",
        (
            BRIEF_COMPOSITION_LABEL,
            BRIEF_HEADING_CHECK_LABEL,
            BRIEF_QUIET_NOTE_LABEL,
            BRIEF_VOICE_LABEL,
            SCOUT_LEARN_LABEL,
        ),
    )
    MODERATION = "moderation", ("profanity",)
    BROWSER = "browser", (BROWSER_PAGE_CHECK_LABEL,)
    IMAGE_GENERATION = "image_generation", (IMAGE_GENERATION_LABEL,)
    VOICE_TRANSCRIPTION = "voice_transcription", (AUDIO_TRANSCRIPTION_LABEL,)
    TITLE_GENERATION = "title_generation", ("chatbot",)
    #: A message GAIA writes to a user from facts (services/conversation/tell.py).
    TELL = "tell", (TELL_TASK,)
    EMBEDDING = "embedding", (EMBEDDING_LABEL,)
    #: The one tiny completion that proves a provider key works.
    PROVIDER_SETUP = "provider_setup", (PROVIDER_PROBE_LABEL,)
    #: Summarizing the history a long run or chat no longer fits.
    HISTORY_FOLD = "history_fold", (HISTORY_FOLD_LABEL,)
    # A caller whose label no member claims.
    UNATTRIBUTED = "unattributed"


_FEATURE_BY_LABEL: dict[str, AIFeature] = {
    label: feature for feature in AIFeature for label in feature.labels
}


#: Event and person properties: counts, enums, durations, booleans and ids.
#: JSON-able values, never PII — see the analytics section of the root CLAUDE.md.
AnalyticsProperties: TypeAlias = Mapping[str, object]


def _get_posthog_client() -> Posthog | None:
    """Get the PostHog client from providers."""
    client = cast("Posthog | None", providers.get(POSTHOG_PROVIDER_KEY))
    return client


def identify_user(user_id: UserId, properties: AnalyticsProperties | None = None) -> None:
    """Set person properties on user_id, stamping first_seen once."""
    client = _get_posthog_client()
    if client is None:
        log.debug("PostHog client not available, skipping identify")
        return

    try:
        client.set(distinct_id=user_id.distinct_id, properties={**(properties or {})})
        client.set_once(
            distinct_id=user_id.distinct_id,
            properties={"first_seen": datetime.now(UTC).isoformat()},
        )
    except Exception as e:
        log.error(
            "Failed to identify user in PostHog",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id.distinct_id,
        )


def analytics_day_start(now: datetime) -> datetime:
    """Return the start of the analytics day now falls in: a once-per-day event's fixed timestamp."""
    return now.astimezone(ANALYTICS_DAY_TIMEZONE).replace(hour=0, minute=0, second=0, microsecond=0)


def capture(distinct_id: AnalyticsId, event: ServerEvent, dedupe: Dedupe | None = None) -> None:
    """Capture a server-owned catalog event; the only way the API emits one.

    Stamps the bound analytics context. dedupe makes a resend the same PostHog
    row, so anything a retried task or replayed request can emit needs one; an
    at-most-once event is sent only by the first capture of its key. A user's
    use of GAIA (shared.py.analytics.activity) also marks them active for the day.
    """
    prepared = prepare_capture(distinct_id, event, Surface.SERVER, dedupe)
    client = _get_posthog_client()
    if client is None:
        log.debug("PostHog client not available, skipping event", event=event.event)
        return

    log.set(analytics={"user_id": distinct_id.distinct_id, "event": event.event})
    if event.at_most_once_ttl is None:
        _send(client, prepared)
    else:
        spawn_background_task(
            _send_once(client, prepared, event.at_most_once_ttl), name=AT_MOST_ONCE_TASK_NAME
        )
    if isinstance(distinct_id, UserId) and is_active_use(
        event, current_analytics_context().attribution
    ):
        # A naive now() names the same instant: astimezone reads it as local time.
        today = analytics_day_start(datetime.now(UTC))  # pragma: no mutate — equivalent
        capture(distinct_id, UserActive(), Dedupe(key=today.date().isoformat(), occurred_at=today))


async def _send_once(client: Posthog, prepared: PostHogCapture, ttl: timedelta) -> None:
    """Send prepared only if no earlier capture claimed its uuid within ttl."""
    # The key's existence is the claim; its value is never read.
    claimed = await redis_cache.client.set(
        f"{AT_MOST_ONCE_KEY_PREFIX}{prepared.uuid}",
        "1",  # pragma: no mutate — equivalent
        nx=True,
        ex=int(ttl.total_seconds()),
    )
    if claimed:
        _send(client, prepared)


def _send(client: Posthog, prepared: PostHogCapture) -> None:
    try:
        prepared.send(client)
    except Exception as e:
        log.error(
            "Failed to capture event in PostHog",
            event=prepared.event,
            error=str(e),
            error_type=type(e).__name__,
            user_id=prepared.distinct_id,
        )


@dataclass
class AgentRunOutcome:
    """A run's terminal outcome and executor timings, set by a body that reports instead of raising."""

    failure_reason: str | None = None
    queued: bool | None = None
    queue_wait_ms: float | None = None
    executor_ttft_ms: float | None = None
    executor_active_ms: float | None = None
    turns: int | None = None
    segments: int | None = None
    spawns: int | None = None
    checkins: int | None = None
    watch_cut: str | None = None


@contextmanager
def agent_run_lifecycle(
    user_id: str | None,
    run: AgentRunStarted,
    dedupe: Dedupe | None = None,
) -> Generator[AgentRunOutcome]:
    """Emit run_started, then exactly one of run_completed or run_failed, as the agent's work.

    A raised exception fails the run with its type as reason, a cancellation with
    "cancelled"; a body that handles its own failure sets failure_reason.
    dedupe keys the terminal event. No user id, no events.
    """
    outcome = AgentRunOutcome()
    if not user_id:
        yield outcome
        return
    distinct_id = UserId(user_id)
    _capture_as_agent(distinct_id, run)
    try:
        yield outcome
    except asyncio.CancelledError:
        outcome.failure_reason = AGENT_RUN_CANCELLED_REASON
        _capture_run_terminal(distinct_id, run, outcome, dedupe)
        raise
    except Exception as exc:
        outcome.failure_reason = type(exc).__name__
        _capture_run_terminal(distinct_id, run, outcome, dedupe)
        raise
    else:
        _capture_run_terminal(distinct_id, run, outcome, dedupe)


def _capture_run_terminal(
    user_id: UserId,
    run: AgentRunStarted,
    outcome: AgentRunOutcome,
    dedupe: Dedupe | None,
) -> None:
    """Emit run_failed with its reason when the outcome failed, else run_completed."""
    terminal = {
        **run.model_dump(),
        "queued": outcome.queued,
        "queue_wait_ms": outcome.queue_wait_ms,
        "executor_ttft_ms": outcome.executor_ttft_ms,
        "executor_active_ms": outcome.executor_active_ms,
        "turns": outcome.turns,
        "segments": outcome.segments,
        "spawns": outcome.spawns,
        "checkins": outcome.checkins,
        "watch_cut": outcome.watch_cut,
    }
    event: AgentRunCompleted | AgentRunFailed = (
        AgentRunCompleted.model_validate(terminal)
        if outcome.failure_reason is None
        else AgentRunFailed.model_validate({**terminal, "reason": outcome.failure_reason})
    )
    _capture_as_agent(user_id, event, dedupe)


def _capture_as_agent(user_id: UserId, event: ServerEvent, dedupe: Dedupe | None = None) -> None:
    """Capture a run event as the agent's work, so it never marks the user active."""
    with analytics_context(current_analytics_context().acting_as(Actor.AGENT)):
        capture(user_id, event, dedupe=dedupe)


def track_signup(
    user_id: UserId,
    email: str,
    name: str | None = None,
    *,
    signup_method: str | None,
) -> None:
    """Set the new user's person properties and capture user:signed_up."""
    identify_user(
        user_id,
        {
            "email": email,
            "name": name,
            "signup_method": signup_method,
            "created_at": datetime.now(UTC).isoformat(),
        },
    )
    capture(user_id, UserSignedUp(signup_method=signup_method))


def track_login(
    user_id: UserId,
    email: str,
    name: str | None = None,
    *,
    login_method: str | None,
) -> None:
    """Refresh the user's person properties and capture user:logged_in."""
    identify_user(
        user_id,
        {
            "email": email,
            "name": name,
            "last_login_method": login_method,
            "last_login_at": datetime.now(UTC).isoformat(),
        },
    )
    capture(user_id, UserLoggedIn(login_method=login_method))


SubscriptionLifecycleEvent: TypeAlias = (
    SubscriptionActivated
    | SubscriptionRenewed
    | SubscriptionCancelled
    | SubscriptionExpired
    | SubscriptionLapsed
)


def track_subscription_event(user_id: UserId, event: SubscriptionLifecycleEvent) -> None:
    """Capture a subscription transition and name it on the wide event for billing support."""
    log.set(
        subscription={
            "user_id": user_id.distinct_id,
            "event_type": event.event,
            "plan_name": event.plan_name if isinstance(event, SubscriptionActivated) else None,
            "subscription_id": event.subscription_id,
        }
    )
    capture(user_id, event)
