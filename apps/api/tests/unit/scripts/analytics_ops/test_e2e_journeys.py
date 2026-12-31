"""The journeys send requests the API accepts; the workflow one waits for the worker's run and fails unless it succeeded."""

from __future__ import annotations

import base64
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import time

import httpx
import pytest
from scripts.analytics_ops.e2e_journeys import (
    BRIEFING_SCHEDULE,
    DRESSED_GAIA,
    OWN_GAIA,
    PHONE,
    WEBHOOK_SECRET_ENV,
    JourneyError,
    Stack,
    await_execution,
    await_reply,
    briefing_schedule,
    briefs_off_guard,
    connected_app,
    own_gaia,
    payment,
    phone_notifications,
    run_whole_tree,
    workflow,
)

from app.constants.analytics import POSTHOG_SESSION_HEADER
from app.constants.workflows import WorkflowDelivery
from app.models.brief_settings_models import BriefingSchedule, BriefingScheduleUpdate
from app.models.conversation_screen_models import ScreenInsertFrame, UserItem
from app.models.conversation_send_models import ConversationEvent
from app.models.device_token_models import PushTokenRequest, PushUnregisterRequest
from app.models.mascot_models import Mascot
from app.models.payment_models import PlanDuration, PlanResponse, PlanTier
from app.models.workflow_models import CreateWorkflowRequest
from shared.py.analytics import UserId
from shared.py.conversation_wire import FailureReason, ReplyItem, ReplyOutcome
from tests.unit.evals.test_live_chat import reply, user

WORKFLOW = "wf_1"
EXECUTIONS_PATH = f"/api/v1/workflows/{WORKFLOW}/executions"


def _execution(status: str, error: str | None = None) -> dict[str, object]:
    return {
        "execution_id": "ex_1",
        "workflow_id": WORKFLOW,
        "user_id": "6ac7cdb30f37f2c418eeaeeb",
        "status": status,
        "started_at": "2026-10-08T17:07:08Z",
        "error_message": error,
    }


def _api(*pages: list[dict[str, object]]) -> httpx.Client:
    """Answer each executions read with the next page, repeating the last one."""
    replies: Iterator[list[dict[str, object]]] = iter(pages)
    last: list[dict[str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal last
        assert request.url.path == EXECUTIONS_PATH
        last = next(replies, last)
        return httpx.Response(200, json={"executions": last, "total": len(last), "has_more": False})

    return httpx.Client(base_url="http://api.test/api/v1", transport=httpx.MockTransport(handle))


def test_a_run_the_worker_finishes_returns() -> None:
    await_execution(
        _api([], [_execution("running")], [_execution("success")]),
        WORKFLOW,
        timeout_s=5,
        poll_s=0,
    )


@pytest.mark.parametrize("status", ["failed", "skipped"])
def test_a_run_that_did_not_succeed_fails_the_journey(status: str) -> None:
    with pytest.raises(JourneyError, match=f"{status}: boom"):
        await_execution(_api([_execution(status, "boom")]), WORKFLOW, timeout_s=5, poll_s=0)


def test_a_run_no_worker_picks_up_fails_at_the_deadline() -> None:
    with pytest.raises(JourneyError, match="no ARQ worker"):
        await_execution(_api([]), WORKFLOW, timeout_s=0, poll_s=0)


def test_a_run_still_going_at_the_deadline_fails() -> None:
    with pytest.raises(JourneyError, match="running"):
        await_execution(_api([_execution("running")]), WORKFLOW, timeout_s=0, poll_s=0)


def test_a_workflow_executed_once_that_ran_twice_fails_the_journey() -> None:
    twice = [_execution("success"), _execution("success")]
    with pytest.raises(JourneyError, match="2 finished runs"):
        await_execution(_api(twice), WORKFLOW, timeout_s=5, poll_s=0)


class _RecordingStack(Stack):
    """A Stack whose client answers the workflow journey in-process and records the create body."""

    created: dict[str, object] | None = None

    def client(self) -> httpx.Client:
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == "/api/v1/workflows":
                self.created = json.loads(request.content)
                return httpx.Response(200, json={"workflow": {"id": WORKFLOW}})
            if request.url.path == f"/api/v1/workflows/{WORKFLOW}/execute":
                return httpx.Response(200, json={})
            assert request.url.path == EXECUTIONS_PATH
            done = [_execution("success")]
            return httpx.Response(200, json={"executions": done, "total": 1, "has_more": False})

        return httpx.Client(
            base_url="http://api.test/api/v1", transport=httpx.MockTransport(handle)
        )


def test_the_workflow_journey_creates_a_workflow_the_api_accepts() -> None:
    stack = _RecordingStack(api_url="http://api.test", email="e2e@example.com")

    workflow(stack)

    assert stack.created is not None
    assert CreateWorkflowRequest.model_validate(stack.created).delivery is WorkflowDelivery.NOW


class _BriefingStack(Stack):
    """A Stack whose client accepts the settings PUT and records its path, session and body."""

    sent: httpx.Request | None = None

    def client(self) -> httpx.Client:
        def handle(request: httpx.Request) -> httpx.Response:
            self.sent = request
            return httpx.Response(200, content=request.content)

        return httpx.Client(
            base_url="http://api.test/api/v1", transport=httpx.MockTransport(handle)
        )


def test_the_briefing_journey_puts_a_non_default_schedule_from_the_browser() -> None:
    stack = _BriefingStack(api_url="http://api.test", email="e2e@example.com")

    briefing_schedule(stack)

    assert stack.sent is not None
    assert stack.sent.method == "PUT"
    assert stack.sent.url.path == "/api/v1/briefings/schedule"
    assert stack.sent.headers[POSTHOG_SESSION_HEADER] == stack.session_id
    sent = BriefingScheduleUpdate.model_validate_json(stack.sent.content)
    assert sent == BRIEFING_SCHEDULE
    assert sent.schedule != BriefingSchedule()


def _plan(tier: PlanTier, product_id: str) -> PlanResponse:
    now = datetime.now(UTC)
    return PlanResponse(
        id=product_id,
        dodo_product_id=product_id,
        name=tier.value,
        plan_type=tier,
        amount=3000,
        currency="USD",
        duration=PlanDuration.MONTHLY,
        is_active=True,
        created_at=now,
        updated_at=now,
    )


@dataclass
class _BillingStack(Stack):
    """A Stack whose API sells the given plans and keeps each webhook body."""

    plans: list[PlanResponse] = field(default_factory=list)
    webhooks: list[dict[str, dict[str, object]]] = field(default_factory=list)

    def client(self) -> httpx.Client:
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "GET":
                assert request.url.path == "/api/v1/payments/plans"
                return httpx.Response(
                    200, json=[plan.model_dump(mode="json") for plan in self.plans]
                )
            self.webhooks.append(json.loads(request.content))
            return httpx.Response(200)

        return httpx.Client(
            base_url="http://api.test/api/v1", transport=httpx.MockTransport(handle)
        )


def _billing_stack(monkeypatch: pytest.MonkeyPatch, *plans: PlanResponse) -> _BillingStack:
    secret = base64.b64encode(b"journey-test").decode()
    monkeypatch.setenv(WEBHOOK_SECRET_ENV, secret)
    return _BillingStack(
        api_url="http://api.test",
        email="e2e@example.com",
        user_id=UserId("6ac7cdb30f37f2c418eeaeeb"),
        plans=list(plans),
    )


def test_the_payment_journey_buys_the_pro_plan_on_sale(monkeypatch: pytest.MonkeyPatch) -> None:
    stack = _billing_stack(
        monkeypatch, _plan(PlanTier.FREE, "pdt_free"), _plan(PlanTier.PRO, "pdt_pro")
    )

    payment(stack)

    activated, _paid = stack.webhooks
    assert activated["data"]["product_id"] == "pdt_pro"


def test_the_payment_journey_needs_a_pro_plan_on_sale(monkeypatch: pytest.MonkeyPatch) -> None:
    stack = _billing_stack(monkeypatch, _plan(PlanTier.FREE, "pdt_free"))

    with pytest.raises(JourneyError, match="No Pro plan is on sale"):
        payment(stack)

    assert stack.webhooks == []


@dataclass
class _PhoneStack(Stack):
    """A Stack whose API accepts each request and keeps it."""

    sent: list[httpx.Request] = field(default_factory=list)

    def client(self) -> httpx.Client:
        def handle(request: httpx.Request) -> httpx.Response:
            self.sent.append(request)
            return httpx.Response(200 if request.method == "PUT" else 204)

        return httpx.Client(
            base_url="http://api.test/api/v1", transport=httpx.MockTransport(handle)
        )


def test_the_phone_journey_turns_on_reopens_and_turns_off_as_the_phone_app() -> None:
    stack = _PhoneStack(api_url="http://api.test", email="e2e@example.com")

    phone_notifications(stack)

    on, again, off = stack.sent
    assert on.url.path == again.url.path == "/api/v1/notifications/register-device"
    assert off.url.path == "/api/v1/notifications/unregister-device"
    assert PushTokenRequest.model_validate_json(on.content) == PHONE
    assert on.content == again.content
    turned_off = PushUnregisterRequest.model_validate_json(off.content)
    assert turned_off.device_id == PHONE.device_id
    assert {request.headers["X-Client-Type"] for request in stack.sent} == {"mobile"}


def test_the_own_gaia_journey_saves_it_and_then_dresses_it_as_the_phone_app() -> None:
    stack = _PhoneStack(api_url="http://api.test", email="e2e@example.com")

    own_gaia(stack)

    assert {(r.method, r.url.path) for r in stack.sent} == {("PUT", "/api/v1/user/mascot")}
    saved = [Mascot.model_validate_json(r.content) for r in stack.sent]
    assert saved == [OWN_GAIA, DRESSED_GAIA]
    assert {r.headers["X-Client-Type"] for r in stack.sent} == {"mobile"}


@dataclass
class _BriefsOffStack(Stack):
    """A Stack whose API refuses the first "off" as a brief workflow is still on the brief."""

    puts: list[httpx.Request] = field(default_factory=list)
    created: dict[str, object] | None = None

    def client(self) -> httpx.Client:
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                self.created = json.loads(request.content)
                return httpx.Response(200, json={"workflow": {"id": WORKFLOW}})
            self.puts.append(request)
            refused = len(self.puts) == 1
            return httpx.Response(409 if refused else 200, json={})

        return httpx.Client(
            base_url="http://api.test/api/v1", transport=httpx.MockTransport(handle)
        )


def test_the_briefs_off_journey_is_refused_then_moves_the_workflow_to_now() -> None:
    stack = _BriefsOffStack(api_url="http://api.test", email="e2e@example.com")

    briefs_off_guard(stack)

    assert stack.created is not None
    assert CreateWorkflowRequest.model_validate(stack.created).delivery is WorkflowDelivery.BRIEF
    refused, moved = (BriefingScheduleUpdate.model_validate_json(r.content) for r in stack.puts)
    assert not refused.schedule.any_enabled
    assert not moved.schedule.any_enabled
    assert refused.workflow_deliveries == {}
    assert moved.workflow_deliveries == {WORKFLOW: WorkflowDelivery.NOW}
    assert all(r.headers[POSTHOG_SESSION_HEADER] == stack.session_id for r in stack.puts)


def _line(item: UserItem | ReplyItem) -> str:
    frame = ScreenInsertFrame(item=item, head=item.seq)
    return f"data: {ConversationEvent(frame=frame).model_dump_json()}"


def _reply(seq: int, outcome: ReplyOutcome = ReplyOutcome.ANSWERED) -> str:
    failure = FailureReason.MODEL_ERROR if outcome is ReplyOutcome.FAILED else None
    return _line(reply(seq, f"r{seq}", "done", outcome, failure=failure))


def test_the_chat_journey_waits_for_the_reply_to_its_own_message() -> None:
    lines = [
        ": keepalive",
        _line(user(1, "someone-else")),
        _reply(2),
        _line(user(3, "m1")),
        _reply(4),
    ]

    await_reply(iter(lines), "m1", deadline=float("inf"))


def test_a_reply_that_failed_fails_the_journey() -> None:
    with pytest.raises(JourneyError, match="failed"):
        await_reply(
            iter([_line(user(1, "m1")), _reply(2, ReplyOutcome.FAILED)]),
            "m1",
            deadline=float("inf"),
        )


def test_a_stream_that_ends_before_the_reply_fails_the_journey() -> None:
    with pytest.raises(JourneyError, match="ended"):
        await_reply(iter([_line(user(1, "someone-else")), _reply(2)]), "m1", deadline=float("inf"))


def test_a_reply_past_the_deadline_fails_the_journey() -> None:
    with pytest.raises(JourneyError, match="in time"):
        await_reply(iter([": keepalive"]), "m1", deadline=0.0)


@dataclass
class _ConnectedAppStack(Stack):
    """A Stack whose API and root routes answer the connected-app flow and record every request."""

    sent: list[httpx.Request] = field(default_factory=list)
    consents: int = 0

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.sent.append(request)
        path = request.url.path
        if path == "/register":
            return httpx.Response(201, json={"client_id": "app-1"})
        if path == "/authorize":
            self.consents += 1
            return httpx.Response(
                302,
                headers={
                    "location": f"http://web.test/connected-apps/consent?request=r{self.consents}"
                },
            )
        if path.endswith("/decline"):
            return httpx.Response(
                200, json={"redirect_url": "http://127.0.0.1/cb?error=access_denied"}
            )
        if path == "/api/v1/connected-apps/approve":
            return httpx.Response(
                200, json={"redirect_url": "http://127.0.0.1/cb?code=c-1&state=s"}
            )
        if path == "/token":
            return httpx.Response(200, json={"access_token": "a", "token_type": "Bearer"})
        if path == "/api/v1/connected-apps/grants":
            return httpx.Response(200, json={"apps": [{"grant_id": "g-1"}]})
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json={})

    def client(self) -> httpx.Client:
        return httpx.Client(
            base_url="http://api.test/api/v1", transport=httpx.MockTransport(self._handle)
        )

    def root(self) -> httpx.Client:
        return httpx.Client(base_url="http://api.test", transport=httpx.MockTransport(self._handle))


def test_the_connected_app_journey_declines_then_connects_narrows_and_disconnects() -> None:
    stack = _ConnectedAppStack(api_url="http://api.test", email="e2e@example.com")

    connected_app(stack)

    steps = [(r.method, r.url.path) for r in stack.sent]
    assert steps == [
        ("POST", "/register"),
        ("GET", "/authorize"),
        ("POST", "/api/v1/connected-apps/consent/r1/decline"),
        ("GET", "/authorize"),
        ("POST", "/api/v1/connected-apps/approve"),
        ("POST", "/token"),
        ("GET", "/api/v1/connected-apps/grants"),
        ("PATCH", "/api/v1/connected-apps/grants/g-1"),
        ("DELETE", "/api/v1/connected-apps/grants/g-1"),
    ]
    by_path = {(r.method, r.url.path): r for r in stack.sent}
    approve = json.loads(by_path[("POST", "/api/v1/connected-apps/approve")].content)
    assert approve == {"request_id": "r2", "access": "read_write"}
    token = dict(httpx.QueryParams(by_path[("POST", "/token")].content.decode()))
    assert token["code"] == "c-1"
    assert token["grant_type"] == "authorization_code"
    authorize = by_path[("GET", "/authorize")].url.params
    assert authorize["code_challenge_method"] == "S256"
    assert authorize["code_challenge"] == _s256(token["code_verifier"])
    browser_steps = [r for r in stack.sent if r.url.path.startswith("/api/v1/")]
    assert all(r.headers[POSTHOG_SESSION_HEADER] == stack.session_id for r in browser_steps)
    app_steps = [r for r in stack.sent if not r.url.path.startswith("/api/v1/")]
    assert all(POSTHOG_SESSION_HEADER not in r.headers for r in app_steps)


def _s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_sender_that_times_out_leaves_no_process_behind(tmp_path: Path) -> None:
    """Regression: killing only nx on a timeout left its sender polling the API for 52 minutes."""
    pid_file = tmp_path / "descendant.pid"
    command = ["bash", "-c", f"sleep 300 >/dev/null 2>&1 & echo $! > {pid_file}; wait"]

    with pytest.raises(JourneyError, match="did not finish"):
        run_whole_tree(command, timeout_s=1)

    descendant = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while _alive(descendant) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(descendant)


def test_a_sender_that_fails_says_how() -> None:
    with pytest.raises(JourneyError, match="exited 3: boom"):
        run_whole_tree(["bash", "-c", "echo boom >&2; exit 3"], timeout_s=10)
