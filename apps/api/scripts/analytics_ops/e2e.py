"""Drive every analytics journey on a local sim stack, then assert what reached the gaia-test project.

For each journey the expected events must arrive exactly once, on the run
user's GAIA id, with valid catalog properties, the right actor/trigger/surface
and, for browser requests, the browser's $session_id; any other event is a
failure. PostHog is polled until the expected set is complete and stable.
`mise analytics:e2e` boots the stack with POSTHOG_PROJECT_TOKEN set to the
gaia-test token, so nothing reaches the dev or prod project.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
import time
from typing import cast

from pydantic import ValidationError
import redis

from app.config.settings import settings
from app.constants.chat import ConversationSource
from app.db.repositories.analytics_ground_truth import analytics_ground_truth
from app.models.chat_models import SystemPurpose
from app.workers.config.worker_settings import WorkerSettings
from shared.py.analytics import is_user_id
from shared.py.analytics.catalog import CATALOG
from shared.py.analytics.catalog.agents import (
    AgentRunCompleted,
    AgentRunStarted,
    AiLlmCallCompleted,
    ToolUsed,
)
from shared.py.analytics.catalog.artifacts import (
    ArtifactCreated,
    ArtifactPdfExported,
)
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.catalog.auth import AccountDeletionRequested, AccountRestored, UserActive
from shared.py.analytics.catalog.billing import (
    PaymentSucceeded,
    PaywallBlocked,
    SubscriptionActivated,
)
from shared.py.analytics.catalog.bots import BotMessageReceived
from shared.py.analytics.catalog.chat import (
    ChatBackgroundUpdateResolved,
    ChatConversationCreated,
    ChatConversationRenamed,
    ChatMessageCompleted,
    ChatMessageSubmitted,
    ChatWorkStopped,
)
from shared.py.analytics.catalog.connected_apps import (
    ConnectedAppAccessNarrowed,
    ConnectedAppAuthorized,
    ConnectedAppConsentDeclined,
    ConnectedAppRevoked,
)
from shared.py.analytics.catalog.hil import ApprovalDecided, HilCardShown, HilDecisionSubmitted
from shared.py.analytics.catalog.notifications import (
    NotificationPushDisabled,
    NotificationPushEnabled,
)
from shared.py.analytics.catalog.onboarding import (
    OnboardingCompleted,
    OnboardingPhaseCompleted,
    OnboardingStarted,
    OnboardingStep,
)
from shared.py.analytics.catalog.settings import (
    FeatureFlagEvaluated,
    SettingsBriefingScheduleUpdated,
    SettingsBriefsOffBlocked,
    SettingsBriefsOffResolved,
    SettingsEmailTopicsToggled,
    SettingsMascotUpdated,
    SettingsPreferencesChanged,
)
from shared.py.analytics.catalog.short_links import (
    ShortLinkAccessChanged,
    ShortLinkCreated,
    ShortLinkDenied,
    ShortLinkOpened,
    ShortLinkRevoked,
    ShortLinkRotated,
)
from shared.py.analytics.catalog.todos import TodosCreated
from shared.py.analytics.catalog.workflows import (
    WorkflowCreated,
    WorkflowExecuted,
    WorkflowResultDelivered,
)
from shared.py.analytics.context import POSTHOG_SESSION_PROPERTY
from shared.py.approvals import ApprovalOutcome, HilAskReason, HilGuardSource

from . import e2e_journeys as journeys
from .e2e_coverage import UNCOVERED, Gap
from .ground_truth import read_truth
from .posthog_api import (
    ENVELOPE_PROPERTIES,
    TARGETS,
    PostHogReader,
    TargetName,
    hogql_complete,
    reader,
)

# gaia-test receives each event within ~10s, but a query saw it only 6-10 min later (2026-10-09 runs).
DEFAULT_TIMEOUT_S = 900
POLL_INTERVAL_S = 10
SDK_PREFIX = "$"
# One per ledger row, however many calls a turn makes: checked against Postgres, not a journey.
LEDGER_MIRROR = AiLlmCallCompleted.event
# user:active is stamped at the start of the IST day, up to a day before the run.
LOOKBACK = timedelta(days=1)
EXIT_NOT_ASSERTED = 2
# The worker imports the whole app before its first health write.
WORKER_READY_TIMEOUT_S = 120
WORKER_POLL_INTERVAL_S = 1.0

BROWSER = Attribution(actor=Actor.USER, trigger=Trigger.INTERACTIVE, surface=EntrySurface.WEB)
WEBHOOK = Attribution(actor=Actor.AGENT, trigger=Trigger.WEBHOOK, surface=EntrySurface.WORKER)
BOT = Attribution(actor=Actor.USER, trigger=Trigger.INTERACTIVE, surface=EntrySurface.BOT)
PHONE = Attribution(actor=Actor.USER, trigger=Trigger.INTERACTIVE, surface=EntrySurface.MOBILE)
# Which conversation a conversation_created belongs to: a user's turn, onboarding's, or a workflow run's.
NOT_SYSTEM = ("is_system_generated", False)
NO_SYSTEM_PURPOSE = ("system_purpose", None)
WORKFLOW_EXECUTION_PURPOSE = SystemPurpose.WORKFLOW_EXECUTION.value
# The agent acting inside the run tree a user's request started.
BROWSER_AGENT = BROWSER.model_copy(update={"actor": Actor.AGENT})
BOT_AGENT = BOT.model_copy(update={"actor": Actor.AGENT})
# Comms telling the user about work that finished after their turn ended.
FOLLOW_UP = Attribution(actor=Actor.AGENT, trigger=Trigger.SYSTEM, surface=EntrySurface.WORKER)

RUN_EVENTS_HOGQL = (
    "SELECT toString(uuid), event, distinct_id, toString(timestamp), properties FROM events "
    "WHERE timestamp >= toDateTime({since}, 'UTC') "
    "AND (distinct_id = {user} OR properties.$session_id = {session}) "
    "ORDER BY timestamp LIMIT {limit}"
)
STRAY_EVENTS_HOGQL = (
    "SELECT event, distinct_id, count() FROM events "
    "WHERE timestamp >= toDateTime({since}, 'UTC') AND distinct_id != {user} "
    "AND NOT startsWith(event, '$') "
    "GROUP BY event, distinct_id LIMIT {limit}"
)


# Compared by identity: two journeys may expect the same event, and each needs its own slot.
@dataclass(frozen=True, eq=False)
class Expect:
    """One event a journey must produce exactly count times."""

    event: str
    attribution: Attribution | None
    in_browser_session: bool
    where: tuple[tuple[str, object], ...] = ()
    count: int = 1

    def matches(self, received: Received) -> bool:
        """Whether received is this event, discriminated by where."""
        return received.event == self.event and all(
            received.properties.get(key) == value for key, value in self.where
        )

    def label(self) -> str:
        """Return the event and its discriminator."""
        where = ", ".join(f"{key}={value}" for key, value in self.where)
        return f"{self.event}" + (f" [{where}]" if where else "")


@dataclass(frozen=True)
class Received:
    """One event as PostHog stored it."""

    uuid: str
    event: str
    distinct_id: str
    timestamp: str
    properties: dict[str, object]


@dataclass(frozen=True)
class Journey:
    """A user journey: how to drive it and what it must emit."""

    name: str
    drive: Callable[[journeys.Stack], None]
    expects: tuple[Expect, ...]


@dataclass
class Verdict:
    """Every failure the run found, grouped for the report."""

    failures: list[str] = field(default_factory=list)

    def fail(self, message: str) -> None:
        """Record one failure."""
        self.failures.append(message)


def _agent_turn(
    attribution: Attribution, in_session: bool, source: str, *, answered: bool = True
) -> tuple[Expect, ...]:
    """Return what one agent turn emits after its submit: the conversation, the run, and the completion unless it settled silent."""
    surface = (("surface", attribution.surface.value),)
    run = (*surface, ("mode", "interactive"))
    agent = attribution.model_copy(update={"actor": Actor.AGENT})
    return (
        Expect(ChatConversationCreated.event, attribution, in_session, (*surface, NOT_SYSTEM)),
        Expect(AgentRunStarted.event, agent, in_session, run),
        Expect(AgentRunCompleted.event, agent, in_session, run),
        *(
            (Expect(ChatMessageCompleted.event, attribution, in_session, (("source", source),)),)
            if answered
            else ()
        ),
    )


def _workflow_run() -> tuple[Expect, ...]:
    """Return what the worker's run of a manual workflow emits: its own conversation and a background run."""
    surface = (("surface", BROWSER_AGENT.surface.value),)
    # Named comms: an executor's background run in the same session is another journey's.
    run = (*surface, ("mode", "background"), ("agent", "comms"))
    return (
        Expect(
            ChatConversationCreated.event,
            BROWSER_AGENT,
            True,
            (*surface, ("system_purpose", WORKFLOW_EXECUTION_PURPOSE)),
        ),
        Expect(AgentRunStarted.event, BROWSER_AGENT, True, run),
        Expect(AgentRunCompleted.event, BROWSER_AGENT, True, run),
        # The run page GAIA links in the result, then the result itself.
        Expect(
            ShortLinkCreated.event,
            BROWSER_AGENT,
            True,
            (("target_type", "workflow_run"), ("origin", "gaia_attached")),
        ),
        Expect(WorkflowResultDelivered.event, BROWSER_AGENT, True, (("outcome", "delivered"),)),
    )


def _hand_off(source: str) -> tuple[Expect, ...]:
    """Return what a web turn handing its work to the executor emits: comms goes quiet, the executor runs, comms wakes."""
    executor = (("surface", BROWSER.surface.value), ("mode", "background"), ("agent", "executor"))
    wake = (("surface", EntrySurface.WORKER.value), ("mode", "interactive"))
    return (
        *_agent_turn(BROWSER, True, source, answered=False),
        *(
            Expect(ToolUsed.event, BROWSER_AGENT, True, (("tool_name", tool), ("via", "bound")))
            for tool in ("call_executor", "stay_silent")
        ),
        *(
            Expect(event, BROWSER_AGENT, True, executor)
            for event in (AgentRunStarted.event, AgentRunCompleted.event)
        ),
        *(
            Expect(event, FOLLOW_UP, False, wake)
            for event in (AgentRunStarted.event, AgentRunCompleted.event)
        ),
    )


def build_journeys(transcript: Path) -> list[Journey]:
    """Return the journeys in the order they must run: paid routes need the payment first."""
    web = ConversationSource.WEB.value
    telegram = ConversationSource.TELEGRAM.value
    browser_surface = (("surface", BROWSER.surface.value),)
    return [
        Journey("signup", journeys.mint, ()),
        Journey(
            "onboarding",
            journeys.onboarding,
            (
                # Reported twice, as a reload does; the server's step stamp keeps it to one.
                Expect(OnboardingStarted.event, BROWSER, True),
                *(
                    Expect(OnboardingPhaseCompleted.event, BROWSER, True, (("phase", step.value),))
                    for step in journeys.ONBOARDING_PHASES
                    if step is not OnboardingStep.QUESTIONS_ANSWERED
                ),
                Expect(
                    OnboardingPhaseCompleted.event,
                    BROWSER,
                    True,
                    (
                        ("phase", OnboardingStep.QUESTIONS_ANSWERED.value),
                        ("heard_from", journeys.ONBOARDING_HEARD_FROM.value),
                    ),
                ),
                Expect(OnboardingCompleted.event, BROWSER, True),
                Expect(UserActive.event, BROWSER, True),
                # Onboarding opens the user's first conversation.
                Expect(
                    ChatConversationCreated.event,
                    BROWSER,
                    True,
                    (*browser_surface, ("is_system_generated", True), NO_SYSTEM_PURPOSE),
                ),
            ),
        ),
        # Before the paywall: on the phone people dress their GAIA before they see the plans.
        Journey(
            "own GAIA",
            journeys.own_gaia,
            tuple(
                Expect(
                    SettingsMascotUpdated.event,
                    PHONE,
                    False,
                    (("is_first", is_first), ("accessory_count", mascot.accessory_count)),
                )
                for is_first, mascot in (
                    (True, journeys.OWN_GAIA),
                    (False, journeys.DRESSED_GAIA),
                )
            ),
        ),
        Journey("paywall", journeys.paywall, (Expect(PaywallBlocked.event, BROWSER, True),)),
        Journey(
            "account deletion",
            journeys.account_deletion,
            (
                Expect(AccountDeletionRequested.event, BROWSER, True, (("asked_on", "web"),)),
                Expect(AccountRestored.event, BROWSER, True),
                # gaia-test defines no ACCOUNT_DELETION flag, so the deploy's own setting answers.
                Expect(
                    FeatureFlagEvaluated.event,
                    BROWSER,
                    True,
                    (("flag", "ACCOUNT_DELETION"), ("fallback_reason", "flag_unevaluated")),
                ),
            ),
        ),
        Journey(
            "payment webhook",
            journeys.payment,
            (
                Expect(SubscriptionActivated.event, WEBHOOK, False),
                Expect(PaymentSucceeded.event, WEBHOOK, False),
            ),
        ),
        Journey(
            "web chat turn",
            journeys.chat,
            (
                Expect(ChatMessageSubmitted.event, BROWSER, True, (("source", web),)),
                # The agent titles the conversation.
                Expect(ChatConversationRenamed.event, BROWSER_AGENT, True),
                *_agent_turn(BROWSER, True, web),
                Expect(ToolUsed.event, BROWSER_AGENT, True, (("tool_name", "answered"),)),
                # The journey presses Stop once the turn is done.
                Expect(ChatWorkStopped.event, BROWSER, True),
            ),
        ),
        Journey(
            "workflow",
            journeys.workflow,
            (
                Expect(WorkflowCreated.event, BROWSER, True),
                Expect(WorkflowExecuted.event, BROWSER, True),
                *_workflow_run(),
            ),
        ),
        Journey(
            "briefing schedule",
            journeys.briefing_schedule,
            (
                Expect(
                    SettingsBriefingScheduleUpdated.event,
                    BROWSER,
                    True,
                    (
                        ("daily_days", journeys.BRIEFING_SCHEDULE.daily.days.value),
                        ("hour", journeys.BRIEFING_SCHEDULE.daily.hour),
                        ("via", "settings"),
                    ),
                ),
            ),
        ),
        Journey(
            "email choices",
            journeys.email_choices,
            (
                Expect(
                    SettingsEmailTopicsToggled.event,
                    BROWSER,
                    True,
                    (("topics_enabled", []), ("topics_disabled", ["tips"])),
                ),
            ),
        ),
        Journey(
            "phone notifications",
            journeys.phone_notifications,
            (
                # Registered twice, as every open of the app does; only the first turns them on.
                Expect(
                    NotificationPushEnabled.event,
                    PHONE,
                    False,
                    (("platform", journeys.PHONE.platform.value),),
                ),
                Expect(NotificationPushDisabled.event, PHONE, False),
            ),
        ),
        Journey(
            "briefs off guard",
            journeys.briefs_off_guard,
            (
                Expect(WorkflowCreated.event, BROWSER, True),
                Expect(
                    SettingsBriefsOffBlocked.event,
                    BROWSER,
                    True,
                    (("workflow_count", 1), ("via", "settings")),
                ),
                Expect(
                    SettingsBriefsOffResolved.event,
                    BROWSER,
                    True,
                    (("moved_to_now", 1), ("moved_to_silent", 0), ("via", "settings")),
                ),
                Expect(
                    SettingsBriefingScheduleUpdated.event,
                    BROWSER,
                    True,
                    (("daily_enabled", False), ("weekly_enabled", False), ("via", "settings")),
                ),
            ),
        ),
        Journey(
            "artifact",
            journeys.artifact,
            (
                Expect(ChatMessageSubmitted.event, BROWSER, True, (("source", web),)),
                Expect(ChatConversationRenamed.event, BROWSER_AGENT, True),
                # Comms has no artifact tool: the executor makes it, then comms says it is done.
                *_hand_off(web),
                Expect(
                    ToolUsed.event,
                    BROWSER_AGENT,
                    True,
                    (("tool_name", "create_artifact"), ("via", "bound")),
                ),
                Expect(ArtifactCreated.event, BROWSER_AGENT, True, (("kind", "dashboard"),)),
                # GAIA links what it made, for the owner alone until they share it.
                Expect(
                    ShortLinkCreated.event,
                    BROWSER_AGENT,
                    True,
                    (("target_type", "openui_artifact"), ("origin", "gaia_attached")),
                ),
                Expect(
                    ChatBackgroundUpdateResolved.event, FOLLOW_UP, False, (("outcome", "message"),)
                ),
                Expect(
                    ShortLinkAccessChanged.event,
                    None,
                    True,
                    (("from_access", "owner"), ("to_access", "unlisted")),
                ),
                Expect(ShortLinkOpened.event, None, False, (("target_type", "openui_artifact"),)),
                Expect(ArtifactPdfExported.event, None, False, (("kind", "dashboard"),)),
            ),
        ),
        Journey(
            "approval card",
            journeys.approval_card,
            (
                Expect(
                    SettingsPreferencesChanged.event,
                    BROWSER,
                    True,
                    (("setting", "hil_approvals"), ("mode", journeys.ASK_BEFORE_TODOS.mode)),
                ),
                Expect(ChatMessageSubmitted.event, BROWSER, True, (("source", web),)),
                Expect(ChatConversationRenamed.event, BROWSER_AGENT, True),
                # The executor runs to the ask; the approval runs the stored call without it.
                *_hand_off(web),
                Expect(
                    ToolUsed.event,
                    BROWSER_AGENT,
                    True,
                    (("tool_name", journeys.APPROVAL_TOOL), ("via", "execute")),
                ),
                Expect(
                    HilCardShown.event,
                    BROWSER_AGENT,
                    True,
                    (
                        ("tool_name", journeys.APPROVAL_TOOL),
                        ("asked_because", HilAskReason.OVERRIDE.value),
                        ("guarded_by", HilGuardSource.OVERRIDE.value),
                        ("background", False),
                    ),
                ),
                Expect(
                    HilDecisionSubmitted.event,
                    BROWSER,
                    True,
                    (
                        ("tool_name", journeys.APPROVAL_TOOL),
                        ("via", "card"),
                        ("decision", ApprovalOutcome.APPROVED.value),
                    ),
                ),
                Expect(
                    ApprovalDecided.event,
                    BROWSER,
                    True,
                    (("outcome", ApprovalOutcome.APPROVED.value),),
                ),
                Expect(TodosCreated.event, BROWSER_AGENT, True),
                # Comms tells the user the work is waiting on them.
                Expect(
                    ChatBackgroundUpdateResolved.event, FOLLOW_UP, False, (("outcome", "message"),)
                ),
            ),
        ),
        Journey(
            "link share",
            journeys.link_share,
            (
                # The todo it shares is created by the journey itself.
                Expect(TodosCreated.event, BROWSER, True),
                Expect(
                    ShortLinkCreated.event,
                    None,
                    True,
                    (("target_type", "todo_deliverable"), ("origin", "owner_share")),
                ),
                # The unfurl bot's fetch and the reader's same-day reopen never count.
                Expect(ShortLinkOpened.event, None, False, (("target_type", "todo_deliverable"),)),
                Expect(
                    ShortLinkAccessChanged.event,
                    None,
                    True,
                    (("from_access", "unlisted"), ("to_access", "owner")),
                ),
                Expect(ShortLinkDenied.event, None, False, (("reason", "forbidden"),)),
                Expect(ShortLinkRotated.event, None, True, (("access", "owner"),)),
                Expect(ShortLinkRevoked.event, None, True, (("reason", "owner"),)),
            ),
        ),
        Journey(
            "connected app",
            journeys.connected_app,
            (
                Expect(
                    ConnectedAppConsentDeclined.event, BROWSER, True, (("registration", "dcr"),)
                ),
                # The app takes its tokens itself: no browser session rides that request.
                Expect(
                    ConnectedAppAuthorized.event,
                    BROWSER,
                    False,
                    (("registration", "dcr"), ("access", "read_write"), ("reauthorized", False)),
                ),
                Expect(ConnectedAppAccessNarrowed.event, BROWSER, True, (("registration", "dcr"),)),
                Expect(ConnectedAppRevoked.event, BROWSER, True, (("reason", "user"),)),
            ),
        ),
        Journey(
            "bot message",
            lambda stack: journeys.bot(stack, transcript),
            (
                Expect(ChatMessageSubmitted.event, BOT, False, (("source", telegram),)),
                *_agent_turn(BOT, False, telegram),
                Expect(ToolUsed.event, BOT_AGENT, False, (("tool_name", "answered"),)),
                Expect(BotMessageReceived.event, None, False),
            ),
        ),
    ]


def _properties(raw: object) -> dict[str, object]:
    parsed = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(parsed, dict):
        raise TypeError(f"event properties are not an object: {type(parsed)}")
    return cast("dict[str, object]", parsed)


def fetch(read: PostHogReader, stack: journeys.Stack, since: datetime) -> list[Received]:
    """Return every event on the run's user or browser session since since."""
    rows = hogql_complete(
        read,
        RUN_EVENTS_HOGQL,
        {
            "since": (since - LOOKBACK).strftime("%Y-%m-%d %H:%M:%S"),
            "user": stack.owner().distinct_id,
            "session": stack.session_id,
        },
    )
    return [
        Received(str(uuid), str(event), str(distinct_id), str(timestamp), _properties(properties))
        for uuid, event, distinct_id, timestamp, properties in rows
    ]


def assign(
    expects: list[Expect], received: list[Received]
) -> tuple[dict[Expect, list[Received]], list[Received]]:
    """Give each received catalog event to the expectation it matches; the rest are unexpected."""
    assigned: dict[Expect, list[Received]] = {expect: [] for expect in expects}
    unexpected: list[Received] = []
    for event in received:
        if event.event.startswith(SDK_PREFIX) or event.event == LEDGER_MIRROR:
            continue
        candidates = [expect for expect in expects if expect.matches(event)]
        if not candidates:
            unexpected.append(event)
            continue
        # Identical expectations in two journeys fill in order; a surplus lands on the first.
        open_slots = [expect for expect in candidates if len(assigned[expect]) < expect.count]
        assigned[(open_slots or candidates)[0]].append(event)
    return assigned, unexpected


def _asserted(received: list[Received]) -> frozenset[str]:
    """Return the uuids the verdict reads; SDK events keep arriving after the run and are never judged."""
    return frozenset(event.uuid for event in received if not event.event.startswith(SDK_PREFIX))


def poll(
    read: PostHogReader,
    stack: journeys.Stack,
    since: datetime,
    expects: list[Expect],
    read_ledger: Callable[[], set[str]],
    timeout_s: int,
) -> tuple[list[Received], set[str]]:
    """Poll until every expectation and every ledger row's mirror has arrived, and two polls agree.

    The ledger is read with each poll, so a model call that lands late is waited for too.
    A read the query API times out is one failed poll, retried until the deadline.
    """
    deadline = time.monotonic() + timeout_s
    previous: frozenset[str] | None = None
    received: list[Received] = []
    ledger: set[str] = set()
    while True:
        try:
            ledger = read_ledger()
            received = fetch(read, stack, since)
        except TimeoutError as error:
            print(f"PostHog read timed out ({error}); retrying until the {timeout_s}s deadline")
        else:
            assigned, _ = assign(expects, received)
            missing = [expect.label() for expect in expects if len(assigned[expect]) < expect.count]
            missing += sorted(ledger - _mirrored_ids(received).keys())
            asserted = _asserted(received)
            if not missing and asserted == previous:
                return received, ledger
            previous = asserted if not missing else None
            print(
                f"poll: {len(asserted)} catalog events, {len(missing)} expectations still missing"
            )
        if time.monotonic() >= deadline:
            print(
                f"ingestion timeout after {timeout_s}s: PostHog had not made every event queryable; "
                "asserting what arrived (raise --timeout if the misses below are only late)"
            )
            return received, ledger
        time.sleep(POLL_INTERVAL_S)


def catalog_failures(event: Received, stack: journeys.Stack) -> list[str]:
    """Return what is wrong with one received event's identity and catalog shape."""
    failures: list[str] = []
    if event.distinct_id != stack.owner().distinct_id:
        failures.append(f"distinct_id {event.distinct_id!r}, expected the user's GAIA id")
    model = CATALOG[event.event]
    base = model.base_properties.model_fields.keys() if model.base_properties else set()
    custom = {
        key: value
        for key, value in event.properties.items()
        if not key.startswith(SDK_PREFIX) and key not in ENVELOPE_PROPERTIES
    }
    undeclared = custom.keys() - model.model_fields.keys() - base
    if undeclared:
        failures.append(f"properties not in the catalog: {sorted(undeclared)}")
    try:
        # Capture leaves None out of the properties, so an absent field is read back as None.
        model.model_validate({key: custom.get(key) for key in model.model_fields})
    except ValidationError as error:
        failures.append(f"catalog validation: {error.errors(include_url=False)}")
    return failures


def property_failures(event: Received, expect: Expect, stack: journeys.Stack) -> list[str]:
    """Return what is wrong with one received event: identity, catalog shape, attribution, session."""
    failures = catalog_failures(event, stack)
    model = CATALOG[event.event]
    base = model.base_properties.model_fields.keys() if model.base_properties else set()
    attribution = {key: event.properties.get(key) for key in base}
    if expect.attribution is not None and attribution != expect.attribution.model_dump(mode="json"):
        failures.append(
            f"attribution {attribution}, expected {expect.attribution.model_dump(mode='json')}"
        )
    session = event.properties.get(POSTHOG_SESSION_PROPERTY)
    if expect.in_browser_session and session != stack.session_id:
        failures.append(f"$session_id {session!r}, expected the browser's {stack.session_id!r}")
    if not expect.in_browser_session and session is not None:
        failures.append(f"$session_id {session!r} on an event no browser caused")
    return failures


def judge(
    journey_list: list[Journey],
    received: list[Received],
    strays: list[list[object]],
    stack: journeys.Stack,
    verdict: Verdict,
) -> None:
    """Print one line per expectation and record every failure."""
    expects = [expect for journey in journey_list for expect in journey.expects]
    assigned, unexpected = assign(expects, received)
    for journey in journey_list:
        print(f"\n{journey.name}")
        for expect in journey.expects:
            got = assigned[expect]
            problems = (
                []
                if len(got) == expect.count
                else [f"arrived {len(got)}x, expected {expect.count}x"]
            )
            problems += [
                problem for event in got for problem in property_failures(event, expect, stack)
            ]
            print(f"  {'ok' if not problems else 'XX'} {expect.label()}")
            for problem in problems:
                print(f"       {problem}")
                verdict.fail(f"{journey.name}: {expect.label()}: {problem}")
    stray_failures = [
        f"unexpected {event.event} at {event.timestamp} on {event.distinct_id}"
        for event in unexpected
    ] + [
        f"unexpected {name} x{count} on another distinct_id {distinct_id!r}"
        for name, distinct_id, count in strays
        # Another user's own work on a shared stack (a queued reminder, a workflow) is attributed right.
        if not is_user_id(str(distinct_id))
    ]
    if stray_failures:
        print("\nunexpected events")
    for failure in stray_failures:
        print(f"  XX {failure}")
        verdict.fail(failure)
    sdk = sum(1 for event in received if event.event.startswith(SDK_PREFIX))
    print(f"\n{sdk} SDK/person-operation events ($set, $ai_*, ...) seen and not asserted")


def _mirrored_ids(received: list[Received]) -> Counter[str]:
    """Count PostHog's copies of each ledger row, by its llm_call_id."""
    return Counter(
        str(event.properties.get("llm_call_id"))
        for event in received
        if event.event == LEDGER_MIRROR
    )


def ledger_failures(
    ledger: set[str], received: list[Received] | None, stack: journeys.Stack
) -> list[str]:
    """Return what is wrong with the run's model calls: none in the ledger, or PostHog's copy differs.

    received is None when nothing is asserted against PostHog.
    """
    print(
        f"\nLLM ledger\n  {'ok' if ledger else 'XX'} llm_calls rows for the run user: {len(ledger)}"
    )
    if not ledger:
        return ["LLM ledger: the chat turn wrote no llm_calls row"]
    if received is None:
        return []
    mirrored = _mirrored_ids(received)
    failures = [
        f"LLM ledger: {LEDGER_MIRROR} {label}: {sorted(ids)}"
        for label, ids in (
            ("missing for rows", ledger - mirrored.keys()),
            ("for no ledger row", mirrored.keys() - ledger),
            ("more than once for rows", {call for call, count in mirrored.items() if count > 1}),
        )
        if ids
    ]
    failures += [
        f"LLM ledger: {LEDGER_MIRROR} {event.properties.get('llm_call_id')}: {problem}"
        for event in received
        if event.event == LEDGER_MIRROR
        for problem in catalog_failures(event, stack)
    ]
    print(f"  {'XX' if failures else 'ok'} {LEDGER_MIRROR} mirrors every row: {len(mirrored)}")
    return failures


def wait_for_worker(
    client: redis.Redis,
    *,
    timeout_s: float = WORKER_READY_TIMEOUT_S,
    poll_s: float = WORKER_POLL_INTERVAL_S,
) -> None:
    """Wait for this host's ARQ worker health key; exit naming it, since without the API's queue workers the workflow never runs."""
    key = WorkerSettings.health_check_key
    deadline = time.monotonic() + timeout_s
    while not client.exists(key):
        if time.monotonic() >= deadline:
            raise SystemExit(
                f"no ARQ queue worker: {key} is absent from Redis after {timeout_s:.0f}s. "
                "Start the API (`nx dev api`), which runs the jobs, with this run's env, or use `mise analytics:e2e`."
            )
        time.sleep(poll_s)


def run(args: argparse.Namespace) -> int:
    """Drive the journeys, then assert them against gaia-test."""
    target = TARGETS[TargetName.E2E]
    read: PostHogReader | None = None
    if not args.no_assert:
        read = reader(target)
        if read.project()["api_token"] != os.environ.get(target.token_env):
            raise SystemExit(f"{target.token_env} is not the token of the gaia-test project")
    with redis.Redis.from_url(settings.REDIS_URL) as client:
        wait_for_worker(client)
    stack = journeys.Stack(api_url=args.api_url, email=args.email)
    started = datetime.now(UTC)
    with tempfile.TemporaryDirectory() as scratch:
        journey_list = build_journeys(Path(scratch) / "bot-transcript.jsonl")
        for journey in journey_list:
            print(f"driving {journey.name}")
            journey.drive(stack)
    print(
        f"user {stack.owner().distinct_id}, browser session {stack.session_id}, from {started:%H:%M:%S}Z"
    )
    verdict = Verdict()

    def read_ledger() -> set[str]:
        return read_truth(
            analytics_ground_truth.mirrored_llm_call_ids_since(stack.owner().distinct_id, started)
        )

    for gap in Gap:
        names = sorted(name for name, why in UNCOVERED.items() if why is gap)
        print(f"NOT COVERED ({len(names)}, {gap.value}): {', '.join(names)}")
    if read is None:
        verdict.failures += ledger_failures(read_ledger(), None, stack)
        print("--no-assert: journeys driven, nothing asserted")
        return EXIT_NOT_ASSERTED
    expects = [expect for journey in journey_list for expect in journey.expects]
    received, ledger = poll(read, stack, started, expects, read_ledger, args.timeout)
    strays = hogql_complete(
        read,
        STRAY_EVENTS_HOGQL,
        {"since": started.strftime("%Y-%m-%d %H:%M:%S"), "user": stack.owner().distinct_id},
    )
    judge(journey_list, received, strays, stack, verdict)
    verdict.failures += ledger_failures(ledger, received, stack)
    print(f"\n{len(verdict.failures)} failure(s)")
    return 1 if verdict.failures else 0


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the e2e command."""
    command = sub.add_parser("e2e", help=__doc__, description=__doc__)
    command.add_argument(
        "--api-url",
        default=os.environ.get(
            "GAIA_API_URL", f"http://localhost:{os.environ.get('API_PORT', '8000')}"
        ),
        help="the local API the journeys drive",
    )
    command.add_argument("--email", required=True, help="the dev user each run recreates")
    command.add_argument(
        "--timeout", type=int, default=DEFAULT_TIMEOUT_S, help="ingestion wait, seconds"
    )
    command.add_argument(
        "--no-assert",
        action="store_true",
        help=f"drive the journeys without a personal key and assert nothing (exits {EXIT_NOT_ASSERTED})",
    )
    command.set_defaults(run=run)
