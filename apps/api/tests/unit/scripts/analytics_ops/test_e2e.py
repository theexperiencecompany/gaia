"""The e2e's judgement of what reached PostHog: a clean run passes, and each way a run goes wrong fails it.

The clean events are the ones a real run emitted (2026-10-08, API plus ARQ
worker, captured at a local PostHog sink); every other test corrupts one of
them the way a real regression would.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
import itertools
import json
from pathlib import Path

import fakeredis
import pytest
from scripts.analytics_ops import e2e
from scripts.analytics_ops.e2e_coverage import UNCOVERED, Gap
from scripts.analytics_ops.e2e_journeys import Stack
from scripts.analytics_ops.posthog_api import ROW_CAP

from app.workers.config.worker_settings import WorkerSettings
from shared.py.analytics import UserId
from shared.py.analytics.catalog import CATALOG
from tests.unit.scripts.analytics_ops.conftest import FakeReader

USER = "6ac74a19fa5dfaf1f5770471"
SESSION = "6be4c37a-8a72-4bbd-831f-6f793d241c95"
WEB: dict[str, object] = {
    "actor": "user",
    "trigger": "interactive",
    "surface": "web",
    "$session_id": SESSION,
}
WEB_SERVER: dict[str, object] = {"actor": "user", "trigger": "interactive", "surface": "web"}
WEBHOOK: dict[str, object] = {"actor": "agent", "trigger": "webhook", "surface": "worker"}
PHONE: dict[str, object] = {"actor": "user", "trigger": "interactive", "surface": "mobile"}
BOT: dict[str, object] = {"actor": "user", "trigger": "interactive", "surface": "bot"}
# The agent acts in the run tree the user's request started.
AGENT_WEB: dict[str, object] = {**WEB, "actor": "agent"}
AGENT_BOT: dict[str, object] = {**BOT, "actor": "agent"}
CONVERSATION = "6d3dbe42-7de8-4f11-a897-fedb2cb44193"
BOT_CONVERSATION = "2014a5eb-fff2-4414-9a74-530e562a9f96"
WORKFLOW_CONVERSATION = "acd858d4-2d9b-46a6-ade1-ca7de0f1ada1"
TURN: dict[str, object] = {"conversation_id": CONVERSATION, "mode": "interactive", "agent": "comms"}
BOT_TURN: dict[str, object] = {
    "conversation_id": BOT_CONVERSATION,
    "mode": "interactive",
    "agent": "comms",
}
ARTIFACT_CONVERSATION = "7e4cb1d0-5a1e-4a55-9b2c-0f9d3c2b8a11"
ARTIFACT_TURN: dict[str, object] = {
    "conversation_id": ARTIFACT_CONVERSATION,
    "mode": "interactive",
    "agent": "comms",
}
# The executor making the artifact the turn handed it.
ARTIFACT_EXECUTOR: dict[str, object] = {
    "conversation_id": ARTIFACT_CONVERSATION,
    "mode": "background",
    "agent": "executor",
}
ARTIFACT_CREATED: dict[str, object] = {
    "kind": "dashboard",
    "components": 6,
    "repairs": 0,
    "output_tokens": 900,
    "first_component_ms": 2600.0,
    "total_ms": 5200.0,
}
APPROVAL_CONVERSATION = "8e15b915-e687-4dc5-9d2a-cb7d3a8f7411"
APPROVAL_TURN: dict[str, object] = {
    "conversation_id": APPROVAL_CONVERSATION,
    "mode": "interactive",
    "agent": "comms",
}
# The executor's run to the ask; the approval runs the stored call without it.
APPROVAL_EXECUTOR: dict[str, object] = {
    "conversation_id": APPROVAL_CONVERSATION,
    "mode": "background",
    "agent": "executor",
}
# Comms telling the user the work is waiting on their approval.
FOLLOW_UP: dict[str, object] = {"actor": "agent", "trigger": "system", "surface": "worker"}
CARD_SHOWN: dict[str, object] = {
    "approval_id": "ap_c10a4e7c040b",
    "tool_name": "create_todo",
    "ledger_version": 0,
    "background": False,
    "asked_because": "override",
    "guarded_by": "override",
}
WORKFLOW_RUN: dict[str, object] = {
    "conversation_id": WORKFLOW_CONVERSATION,
    "mode": "background",
    "agent": "comms",
}
COMPLETED = {
    "delegated": False,
    "queued": False,
    "ttft_ms": 44.0,
    "e2e_ack_ms": 4.0,
    "e2e_full_ms": 4.0,
}

CLEAN: list[tuple[str, dict[str, object]]] = [
    ("user:active", WEB),
    ("onboarding:completed", {**WEB, "needs": ["inbox"], "has_other_need": False}),
    (
        "chat:conversation_created",
        {**WEB, "is_onboarding_demo": False, "is_system_generated": True, "is_temporary": False},
    ),
    ("onboarding:started", WEB),
    (
        "onboarding:phase_completed",
        {
            **WEB,
            "phase": "questions_answered",
            "needs": ["inbox"],
            "has_other_need": False,
            "heard_from": "reddit",
        },
    ),
    ("onboarding:phase_completed", {**WEB, "phase": "paywall_reached"}),
    ("onboarding:phase_completed", {**WEB, "phase": "paid_reveal_seen"}),
    ("onboarding:phase_completed", {**WEB, "phase": "first_chat_opened"}),
    (
        "settings:mascot_updated",
        {
            **PHONE,
            "is_first": True,
            "is_renamed": True,
            "skin": "mint",
            "accessory_count": 0,
            "eye_style": "smooth",
            "has_eye_colour": False,
        },
    ),
    (
        "settings:mascot_updated",
        {
            **PHONE,
            "is_first": False,
            "is_renamed": False,
            "skin": "mint",
            "accessory_count": 1,
            "eye_style": "smooth",
            "has_eye_colour": False,
        },
    ),
    ("paywall:blocked", {**WEB, "feature": "/api/v1/conversations/{conversation_id}/messages"}),
    ("account:deletion_requested", {**WEB, "asked_on": "web", "plan": "free"}),
    ("account:restored", WEB),
    (
        "feature_flag:evaluated",
        {
            **WEB,
            "flag": "ACCOUNT_DELETION",
            "enabled": True,
            "fallback_reason": "flag_unevaluated",
        },
    ),
    (
        "subscription:activated",
        {
            **WEBHOOK,
            "seller": "dodo",
            "subscription_id": "sub_e2e_1",
            "plan_name": "Pro",
            "currency": "USD",
            "amount": 20,
        },
    ),
    (
        "payment:succeeded",
        {
            **WEBHOOK,
            "seller": "dodo",
            "payment_id": "pay_e2e_1",
            "currency": "USD",
            "amount": 20,
        },
    ),
    (
        "settings:email_topics_toggled",
        {**WEB, "topics_enabled": [], "topics_disabled": ["tips"]},
    ),
    ("notification:push_enabled", {**PHONE, "platform": "ios"}),
    ("notification:push_disabled", PHONE),
    (
        "chat:message_submitted",
        {
            **WEB,
            "source": "web",
            "stream_id": "s-web",
            "is_retry": False,
            "has_files": False,
            "is_new_conversation": True,
            "message_count": 1,
        },
    ),
    (
        "chat:conversation_created",
        {**WEB, "is_onboarding_demo": False, "is_system_generated": False, "is_temporary": False},
    ),
    ("chat:conversation_renamed", {**AGENT_WEB, "conversation_id": CONVERSATION}),
    ("tool:used", {**AGENT_WEB, "tool_name": "answered", "via": "bound"}),
    ("agent:run_started", {**AGENT_WEB, **TURN}),
    ("agent:run_completed", {**AGENT_WEB, **TURN}),
    (
        "chat:message_completed",
        {
            **WEB,
            **COMPLETED,
            "conversation_id": CONVERSATION,
            "stream_id": "s-web",
            "source": "web",
            "is_new_conversation": True,
        },
    ),
    # The journey presses Stop on the finished turn: nothing was left running.
    (
        "chat:work_stopped",
        {
            **WEB,
            "executor_stopped": False,
            "pending_tasks": 0,
            "subagents": 0,
            "approvals": 0,
        },
    ),
    (
        "workflow:created",
        {
            **WEB,
            "origin": "user_created",
            "steps_count": 1,
            "generated_immediately": False,
            "delivery": "now",
            "trigger_type": "manual",
        },
    ),
    ("workflow:executed", WEB),
    # The ARQ worker's run of that workflow.
    (
        "chat:conversation_created",
        {
            **AGENT_WEB,
            "is_system_generated": True,
            "is_temporary": False,
            "system_purpose": "workflow_execution",
        },
    ),
    ("agent:run_started", {**AGENT_WEB, **WORKFLOW_RUN}),
    ("agent:run_completed", {**AGENT_WEB, **WORKFLOW_RUN}),
    (
        "short_link:created",
        {
            **AGENT_WEB,
            "target_type": "workflow_run",
            "access": "owner",
            "origin": "gaia_attached",
            "has_expiry": False,
        },
    ),
    (
        "workflow:result_delivered",
        {
            **AGENT_WEB,
            "workflow_id": "wf_6a6bee23afaf",
            "outcome": "delivered",
            "destination": "in_app",
            "destination_basis": "no_chat_app",
        },
    ),
    (
        "settings:briefing_schedule_updated",
        {
            **WEB,
            "daily_enabled": True,
            "daily_days": "weekdays",
            "hour": 7,
            "daily_channels": ["chat", "email"],
            "weekly_enabled": True,
            "weekly_channels": ["email"],
            "via": "settings",
        },
    ),
    (
        "workflow:created",
        {
            **WEB,
            "origin": "user_created",
            "steps_count": 1,
            "generated_immediately": False,
            "delivery": "now",
            "trigger_type": "manual",
        },
    ),
    ("settings:briefs_off_blocked", {**WEB, "workflow_count": 1, "via": "settings"}),
    (
        "settings:briefs_off_resolved",
        {**WEB, "moved_to_now": 1, "moved_to_silent": 0, "via": "settings"},
    ),
    (
        "settings:briefing_schedule_updated",
        {
            **WEB,
            "daily_enabled": False,
            "daily_days": "weekdays",
            "hour": 7,
            "daily_channels": ["chat", "email"],
            "weekly_enabled": False,
            "weekly_channels": ["email"],
            "via": "settings",
        },
    ),
    (
        "chat:message_submitted",
        {
            **WEB,
            "source": "web",
            "stream_id": "s-artifact",
            "is_retry": False,
            "has_files": False,
            "is_new_conversation": True,
            "message_count": 1,
        },
    ),
    (
        "chat:conversation_created",
        {**WEB, "is_onboarding_demo": False, "is_system_generated": False, "is_temporary": False},
    ),
    ("chat:conversation_renamed", {**AGENT_WEB, "conversation_id": ARTIFACT_CONVERSATION}),
    ("agent:run_started", {**AGENT_WEB, **ARTIFACT_TURN}),
    ("tool:used", {**AGENT_WEB, "tool_name": "call_executor", "via": "bound"}),
    ("agent:run_started", {**AGENT_WEB, **ARTIFACT_EXECUTOR}),
    ("tool:used", {**AGENT_WEB, "tool_name": "stay_silent", "via": "bound"}),
    ("agent:run_completed", {**AGENT_WEB, **ARTIFACT_TURN}),
    ("artifact:created", {**AGENT_WEB, **ARTIFACT_CREATED}),
    (
        "short_link:created",
        {
            **AGENT_WEB,
            "target_type": "openui_artifact",
            "access": "owner",
            "origin": "gaia_attached",
            "has_expiry": False,
        },
    ),
    ("tool:used", {**AGENT_WEB, "tool_name": "create_artifact", "via": "bound"}),
    ("agent:run_completed", {**AGENT_WEB, **ARTIFACT_EXECUTOR}),
    ("chat:background_update_resolved", {**FOLLOW_UP, "outcome": "message"}),
    ("agent:run_started", {**FOLLOW_UP, **ARTIFACT_TURN, "source": "web"}),
    ("agent:run_completed", {**FOLLOW_UP, **ARTIFACT_TURN, "source": "web"}),
    (
        "short_link:access_changed",
        {
            **WEB,
            "target_type": "openui_artifact",
            "from_access": "owner",
            "to_access": "unlisted",
        },
    ),
    (
        "short_link:opened",
        {
            **WEB_SERVER,
            "target_type": "openui_artifact",
            "access": "unlisted",
            "viewer_signed_in": False,
        },
    ),
    ("artifact:pdf_exported", {**WEB_SERVER, "kind": "dashboard", "pages": 1}),
    ("settings:preferences_changed", {**WEB, "setting": "hil_approvals", "mode": "always_allow"}),
    (
        "chat:conversation_created",
        {**WEB, "is_onboarding_demo": False, "is_system_generated": False, "is_temporary": False},
    ),
    (
        "chat:message_submitted",
        {
            **WEB,
            "source": "web",
            "stream_id": "s-approval",
            "is_retry": False,
            "has_files": False,
            "is_new_conversation": True,
        },
    ),
    ("chat:conversation_renamed", {**AGENT_WEB, "conversation_id": APPROVAL_CONVERSATION}),
    ("agent:run_started", {**AGENT_WEB, **APPROVAL_TURN}),
    ("tool:used", {**AGENT_WEB, "tool_name": "call_executor", "via": "bound"}),
    ("agent:run_started", {**AGENT_WEB, **APPROVAL_EXECUTOR}),
    ("tool:used", {**AGENT_WEB, "tool_name": "stay_silent", "via": "bound"}),
    ("agent:run_completed", {**AGENT_WEB, **APPROVAL_TURN}),
    ("hil:card_shown", {**AGENT_WEB, **CARD_SHOWN}),
    ("agent:run_completed", {**AGENT_WEB, **APPROVAL_EXECUTOR}),
    ("chat:background_update_resolved", {**FOLLOW_UP, "outcome": "message"}),
    ("agent:run_started", {**FOLLOW_UP, **APPROVAL_TURN, "source": "web"}),
    ("agent:run_completed", {**FOLLOW_UP, **APPROVAL_TURN, "source": "web"}),
    ("approval:decided", {**WEB, "outcome": "approved"}),
    (
        "hil:decision_submitted",
        {
            **WEB,
            "approval_id": "ap_c10a4e7c040b",
            "card_age_seconds": 0.48,
            "decision": "approved",
            "ledger_version": 1,
            "tool_name": "create_todo",
            "via": "card",
        },
    ),
    (
        "todos:created",
        {
            **AGENT_WEB,
            "priority": "none",
            "has_due_date": False,
            "has_description": False,
            "labels_count": 0,
            "subtasks_count": 0,
            "has_project": False,
            "is_sub_todo": False,
        },
    ),
    ("tool:used", {**AGENT_WEB, "tool_name": "create_todo", "via": "execute"}),
    (
        "todos:created",
        {
            **WEB,
            "priority": "none",
            "has_due_date": False,
            "has_description": False,
            "labels_count": 0,
            "subtasks_count": 0,
            "has_project": False,
            "is_sub_todo": False,
        },
    ),
    (
        "short_link:created",
        {
            **WEB,
            "target_type": "todo_deliverable",
            "access": "unlisted",
            "origin": "owner_share",
            "has_expiry": False,
        },
    ),
    (
        "short_link:opened",
        {
            **WEB_SERVER,
            "target_type": "todo_deliverable",
            "access": "unlisted",
            "viewer_signed_in": True,
        },
    ),
    (
        "short_link:access_changed",
        {
            **WEB,
            "target_type": "todo_deliverable",
            "from_access": "unlisted",
            "to_access": "owner",
        },
    ),
    ("short_link:denied", {**WEB_SERVER, "target_type": "todo_deliverable", "reason": "forbidden"}),
    ("short_link:rotated", {**WEB, "target_type": "todo_deliverable", "access": "owner"}),
    ("short_link:revoked", {**WEB, "target_type": "todo_deliverable", "reason": "owner"}),
    ("connected_app:consent_declined", {**WEB, "registration": "dcr"}),
    (
        "connected_app:authorized",
        {**WEB_SERVER, "registration": "dcr", "access": "read_write", "reauthorized": False},
    ),
    ("connected_app:access_narrowed", {**WEB, "registration": "dcr"}),
    ("connected_app:revoked", {**WEB, "reason": "user"}),
    (
        "chat:message_submitted",
        {**BOT, "source": "telegram", "stream_id": "s-bot", "is_retry": False, "has_files": False},
    ),
    (
        "chat:conversation_created",
        {**BOT, "is_onboarding_demo": False, "is_system_generated": False, "is_temporary": False},
    ),
    ("agent:run_started", {**AGENT_BOT, **BOT_TURN}),
    ("bot:message_received", {"interaction_type": "chat", "message_length": 21}),
    ("tool:used", {**AGENT_BOT, "tool_name": "answered", "via": "bound"}),
    ("agent:run_completed", {**AGENT_BOT, **BOT_TURN}),
    (
        "chat:message_completed",
        {
            **BOT,
            **COMPLETED,
            "conversation_id": BOT_CONVERSATION,
            "stream_id": "s-bot",
            "source": "telegram",
            "is_new_conversation": False,
        },
    ),
]


def _received(events: list[tuple[str, dict[str, object]]]) -> list[e2e.Received]:
    return [
        e2e.Received(str(i), name, USER, f"t{i}", dict(props))
        for i, (name, props) in enumerate(events)
    ]


def _judge(
    events: list[tuple[str, dict[str, object]]], strays: list[list[object]] | None = None
) -> list[str]:
    stack = Stack(
        api_url="http://unused", email="e2e@gaia.local", session_id=SESSION, user_id=UserId(USER)
    )
    verdict = e2e.Verdict()
    e2e.judge(
        e2e.build_journeys(Path("/dev/null")), _received(events), strays or [], stack, verdict
    )
    return verdict.failures


def _with(index: int, **changes: object) -> list[tuple[str, dict[str, object]]]:
    events = [(name, dict(props)) for name, props in CLEAN]
    events[index][1].update(changes)
    return events


def _index(name: str) -> int:
    return next(i for i, (event, _) in enumerate(CLEAN) if event == name)


def test_the_events_a_real_run_stored_pass() -> None:
    assert _judge(CLEAN) == []


def test_an_event_arriving_twice_fails() -> None:
    failures = _judge([*CLEAN, CLEAN[_index("paywall:blocked")]])

    assert failures == ["paywall: paywall:blocked: arrived 2x, expected 1x"]


def test_questions_answered_without_where_they_heard_of_gaia_fails() -> None:
    failures = _judge(_with(_index("onboarding:phase_completed"), heard_from=None))

    assert any("onboarding:phase_completed" in failure for failure in failures)


def test_a_missing_event_fails() -> None:
    events = [event for event in CLEAN if event[0] != "workflow:executed"]

    assert _judge(events) == ["workflow: workflow:executed: arrived 0x, expected 1x"]


def test_a_browser_event_outside_the_browsers_session_fails() -> None:
    [failure] = _judge(_with(_index("onboarding:completed"), **{"$session_id": "another-tab"}))

    assert failure.startswith("onboarding: onboarding:completed: $session_id 'another-tab'")


def test_a_webhook_event_carrying_a_browser_session_fails() -> None:
    [failure] = _judge(_with(_index("payment:succeeded"), **{"$session_id": SESSION}))

    assert "on an event no browser caused" in failure


def test_a_property_the_catalog_does_not_declare_fails() -> None:
    [failure] = _judge(_with(_index("subscription:activated"), email="someone@example.com"))

    assert (
        failure
        == "payment webhook: subscription:activated: properties not in the catalog: ['email']"
    )


def test_a_property_of_the_wrong_kind_fails_catalog_validation() -> None:
    [failure] = _judge(_with(_index("workflow:created"), steps_count="one"))

    assert failure.startswith("workflow: workflow:created: catalog validation")


def test_a_nullable_field_capture_left_out_as_none_passes() -> None:
    events = _with(_index("artifact:created"))
    del events[_index("artifact:created")][1]["first_component_ms"]

    assert _judge(events) == []


def test_a_required_field_left_out_fails_catalog_validation() -> None:
    events = _with(_index("artifact:created"))
    del events[_index("artifact:created")][1]["components"]

    [failure] = _judge(events)

    assert failure.startswith("artifact: artifact:created [kind=dashboard]: catalog validation")
    assert "'components'" in failure


@pytest.mark.parametrize(
    ("field", "wrong"), [("actor", "user"), ("trigger", "interactive"), ("surface", "web")]
)
def test_wrong_attribution_on_the_webhook_fails(field: str, wrong: str) -> None:
    [failure] = _judge(_with(_index("payment:succeeded"), **{field: wrong}))

    assert failure.startswith("payment webhook: payment:succeeded: attribution")


def test_a_bot_runtime_event_must_not_carry_server_attribution() -> None:
    [failure] = _judge(_with(_index("bot:message_received"), actor="user"))

    assert failure == "bot message: bot:message_received: properties not in the catalog: ['actor']"


def test_an_event_on_another_distinct_id_fails() -> None:
    events = _received(CLEAN)
    events[_index("payment:succeeded")] = e2e.Received(
        "x", "payment:succeeded", "someone-else", "t", dict(CLEAN[_index("payment:succeeded")][1])
    )
    stack = Stack(
        api_url="http://unused", email="e2e@gaia.local", session_id=SESSION, user_id=UserId(USER)
    )
    verdict = e2e.Verdict()

    e2e.judge(e2e.build_journeys(Path("/dev/null")), events, [], stack, verdict)

    assert "distinct_id 'someone-else', expected the user's GAIA id" in verdict.failures[0]


def test_an_unexpected_catalog_event_on_the_user_fails() -> None:
    failures = _judge([*CLEAN, ("todo:created", WEB)])

    assert failures == [f"unexpected todo:created at t{len(CLEAN)} on {USER}"]


def test_a_stray_event_on_another_distinct_id_fails_and_is_printed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    failures = _judge(CLEAN, strays=[["chat:message_submitted", "telegram:dev-1", 1]])

    message = "unexpected chat:message_submitted x1 on another distinct_id 'telegram:dev-1'"
    assert failures == [message]
    assert f"  XX {message}" in capsys.readouterr().out.splitlines()


def test_sdk_person_operations_are_not_judged() -> None:
    assert _judge([*CLEAN, ("$set", {}), ("$ai_generation", {"$ai_model": "stub"})]) == []


def test_a_card_shown_without_why_it_asked_fails() -> None:
    failures = _judge(_with(_index("hil:card_shown"), asked_because=None))

    assert (
        "approval card: hil:card_shown [tool_name=create_todo, asked_because=override, guarded_by=override, background=False]: arrived 0x, expected 1x"
        in failures
    )


def test_two_journeys_expecting_the_same_event_each_need_their_own() -> None:
    first_created = _index("chat:conversation_created")
    events = [event for i, event in enumerate(CLEAN) if i != first_created]

    assert _judge(events) == [
        "onboarding: chat:conversation_created [surface=web, is_system_generated=True, "
        "system_purpose=None]: arrived 0x, expected 1x"
    ]


def test_a_query_that_fills_the_row_cap_stops_the_run() -> None:
    reader = FakeReader({e2e.RUN_EVENTS_HOGQL: [["u", "e", USER, "t", "{}"]] * ROW_CAP})
    stack = Stack(api_url="http://unused", email="e", session_id=SESSION, user_id=UserId(USER))

    with pytest.raises(SystemExit, match="partial"):
        e2e.fetch(reader, stack, datetime.now(UTC))


def test_a_workflow_run_the_worker_never_finished_fails() -> None:
    events = [event for event in CLEAN if event[1].get("conversation_id") != WORKFLOW_CONVERSATION]

    assert _judge(events) == [
        "workflow: agent:run_started [surface=web, mode=background, agent=comms]: arrived 0x, expected 1x",
        "workflow: agent:run_completed [surface=web, mode=background, agent=comms]: arrived 0x, expected 1x",
    ]


def test_a_user_attributed_agent_run_fails() -> None:
    [failure] = _judge(_with(_index("agent:run_started"), actor="user"))

    assert failure.startswith(
        "web chat turn: agent:run_started [surface=web, mode=interactive]: attribution"
    )


class TestWaitForWorker:
    def test_a_healthy_worker_lets_the_run_drive(self) -> None:
        client = fakeredis.FakeRedis()
        client.set(WorkerSettings.health_check_key, "ok")

        e2e.wait_for_worker(client, timeout_s=0)

    def test_no_worker_refuses_to_drive_the_journeys(self) -> None:
        with pytest.raises(SystemExit, match=WorkerSettings.health_check_key):
            e2e.wait_for_worker(fakeredis.FakeRedis(), timeout_s=0)


def test_another_users_work_on_a_shared_stack_is_not_a_stray() -> None:
    """A reminder another session queued fires on its own owner: correctly attributed, not this run's."""
    other_user = "6ac90c08c6a0326b0c4385c9"

    assert _judge(CLEAN, strays=[["reminder:completed", other_user, 1]]) == []


def _rows(events: list[tuple[str, dict[str, object]]], uuid_prefix: str) -> list[list[object]]:
    return [
        [f"{uuid_prefix}{i}", name, USER, f"t{i}", json.dumps(props)]
        for i, (name, props) in enumerate(events)
    ]


def _poll(
    reader: FakeReader,
    monkeypatch: pytest.MonkeyPatch,
    ledger: Callable[[], set[str]] = set,
    timeout_s: int = 5,
) -> list[e2e.Received]:
    monkeypatch.setattr(e2e, "POLL_INTERVAL_S", 0)
    stack = Stack(api_url="http://unused", email="e", session_id=SESSION, user_id=UserId(USER))
    expects = [x for journey in e2e.build_journeys(Path("/dev/null")) for x in journey.expects]
    received, _ = e2e.poll(reader, stack, datetime.now(UTC), expects, ledger, timeout_s=timeout_s)
    return received


def test_sdk_events_still_arriving_do_not_hold_the_poll_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: every poll saw a new $ai_span, so the asserted set never counted as stable."""
    polls = itertools.count()

    def answer(_values: object) -> list[list[object]]:
        n = next(polls)
        return [*_rows(CLEAN, "c"), *_rows([("$ai_span", {})] * (n + 1), f"sdk{n}-")]

    reader = FakeReader({e2e.RUN_EVENTS_HOGQL: answer})

    _poll(reader, monkeypatch)

    assert len(reader.queries) == 2


def test_a_read_the_query_api_timed_out_is_retried_within_the_deadline(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = itertools.count()

    def answer(_values: object) -> list[list[object]]:
        if next(calls) == 0:
            raise TimeoutError("The read operation timed out")
        return _rows(CLEAN, "c")

    received = _poll(FakeReader({e2e.RUN_EVENTS_HOGQL: answer}), monkeypatch)

    assert len(received) == len(CLEAN)
    assert "PostHog read timed out" in capsys.readouterr().out


def _expected_by_journeys() -> set[str]:
    expected = {
        x.event for journey in e2e.build_journeys(Path("/dev/null")) for x in journey.expects
    }
    return expected | {e2e.LEDGER_MIRROR}


def test_every_catalog_event_is_expected_by_a_journey_or_declared_uncovered() -> None:
    """A new event chooses: an Expect in a journey, or an UNCOVERED entry saying why not."""
    missing = set(CATALOG) - _expected_by_journeys() - set(UNCOVERED)
    assert not missing, f"add an Expect or an e2e_coverage.UNCOVERED entry for {sorted(missing)}"


def test_no_event_is_both_expected_and_declared_uncovered() -> None:
    both = _expected_by_journeys() & set(UNCOVERED)
    assert not both, f"a journey expects {sorted(both)}: drop them from UNCOVERED"


def test_every_uncovered_entry_names_a_catalog_event() -> None:
    assert not set(UNCOVERED) - set(CATALOG)


def test_a_web_event_is_uncovered_only_as_a_browser_interaction() -> None:
    """The e2e drives no browser, so a web event's one honest reason is WEB_CLIENT, and only its."""
    for name, gap in UNCOVERED.items():
        assert (gap is Gap.WEB_CLIENT) == (CATALOG[name].owner == "web"), name


MIRROR: dict[str, object] = {
    **AGENT_WEB,
    "feature": "chat",
    "agent_name": "comms",
    "background": False,
    "charge_to_budget": True,
    "model": "openai/gpt-4.1-mini",
    "input_tokens": 120,
    "output_tokens": 40,
    "cached_tokens": 0,
    "cache_write_tokens": 0,
    "reasoning_tokens": 0,
    "total_tokens": 160,
    "cost_usd": 0.0001,
    "cost_source": "table",
    "status": "ok",
}
LEDGER_STACK = Stack(
    api_url="http://unused", email="e2e@gaia.local", session_id=SESSION, user_id=UserId(USER)
)


def _mirrored(*call_ids: str) -> list[e2e.Received]:
    return _received(
        [(e2e.LEDGER_MIRROR, {**MIRROR, "llm_call_id": call_id}) for call_id in call_ids]
    )


def _ledger_failures(ledger: set[str], received: list[e2e.Received] | None) -> list[str]:
    return e2e.ledger_failures(ledger, received, LEDGER_STACK)


def test_every_ledger_row_mirrored_once_passes() -> None:
    assert _ledger_failures({"c1", "c2"}, _mirrored("c1", "c2")) == []


def test_a_ledger_row_posthog_never_got_fails() -> None:
    assert _ledger_failures({"c1", "c2"}, _mirrored("c1")) == [
        "LLM ledger: ai:llm_call_completed missing for rows: ['c2']"
    ]


def test_a_mirrored_call_no_ledger_row_holds_fails() -> None:
    assert _ledger_failures({"c1"}, _mirrored("c1", "c9")) == [
        "LLM ledger: ai:llm_call_completed for no ledger row: ['c9']"
    ]


def test_a_ledger_row_mirrored_twice_fails() -> None:
    assert _ledger_failures({"c1"}, _mirrored("c1", "c1")) == [
        "LLM ledger: ai:llm_call_completed more than once for rows: ['c1']"
    ]


def test_a_mirror_on_another_distinct_id_fails() -> None:
    mirror = _mirrored("c1")[0]
    stray = e2e.Received(
        mirror.uuid, mirror.event, "6ac90c08c6a0326b0c4385c9", "t0", mirror.properties
    )

    assert _ledger_failures({"c1"}, [stray]) == [
        "LLM ledger: ai:llm_call_completed c1: distinct_id '6ac90c08c6a0326b0c4385c9', "
        "expected the user's GAIA id"
    ]


def test_a_mirror_missing_a_required_catalog_field_fails() -> None:
    mirror = _mirrored("c1")[0]
    del mirror.properties["cost_usd"]

    [failure] = _ledger_failures({"c1"}, [mirror])

    assert failure.startswith("LLM ledger: ai:llm_call_completed c1: catalog validation:")
    assert "cost_usd" in failure


def test_a_run_whose_turns_wrote_no_ledger_row_fails() -> None:
    assert _ledger_failures(set(), None) == ["LLM ledger: the chat turn wrote no llm_calls row"]


def test_the_poll_waits_for_the_mirror_of_a_row_the_ledger_gained(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A late model call adds a ledger row after the journeys; the poll waits for PostHog's copy of it."""
    polls = itertools.count()

    def answer(_values: object) -> list[list[object]]:
        late = [(e2e.LEDGER_MIRROR, {**MIRROR, "llm_call_id": "c1"})] if next(polls) >= 3 else []
        return _rows([*CLEAN, *late], "c")

    received = _poll(FakeReader({e2e.RUN_EVENTS_HOGQL: answer}), monkeypatch, ledger=lambda: {"c1"})

    assert [
        event.properties["llm_call_id"] for event in received if event.event == e2e.LEDGER_MIRROR
    ] == ["c1"]


def test_the_ledgers_mirror_is_not_an_unexpected_event() -> None:
    assert _judge([*CLEAN, (e2e.LEDGER_MIRROR, {"llm_call_id": "c1"})]) == []
