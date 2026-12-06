"""One browser task end to end, off the request path.

The half of the old browser_task that has no stream writer, no LangGraph config
and no tool result: runner wiring, cards, handoffs, cancellation, history and
bot mirroring, driven the way the ARQ worker drives it.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call

import pytest

from app.config.feature_flags import FeatureFlag
from app.config.settings import settings
from app.constants.browser import (
    BROWSER_JOB_CRASHED_SUMMARY,
    BROWSER_JOB_WORKER_STOPPED_SUMMARY,
    BROWSER_NO_CHROME_HOST,
    BROWSER_RESULT_REPLACED_REQUEST,
    BROWSER_RESULT_USER_SAID,
    BROWSER_RUN_CANCELLED_SUMMARY,
    BROWSER_TASK_EVENT,
    BROWSER_TOOL_CATEGORY,
    BrowserEngine,
    BrowserRunFailure,
    BrowserSessionStatus,
    EngineFailure,
    HandoffStatus,
    SensitiveCategory,
)
from app.constants.log_tags import LogTag
from app.constants.notifications import ProactiveMessageClass
from app.models.chat_models import ConversationSource
from app.models.notification.notification_models import notification_id
from app.schemas.browser import (
    BrowserAction,
    BrowserActionOutput,
    BrowserCardSnapshot,
    BrowserResultSnapshot,
    BrowserSessionSnapshot,
    BrowserStepSnapshot,
    HandoffOutcome,
    HandoffRequest,
    NewHandoff,
)
from app.schemas.browser_job import (
    BrowserJobFinished,
    BrowserJobRequest,
    BrowserJobState,
    BrowserJobStatus,
    BrowserJobStopped,
)
from app.services.browser import (
    host_client,
    job_runner as jr,
    job_teller as teller,
)
from app.services.browser.exceptions import (
    BrowserConcurrencyLimit,
    BrowserSessionGone,
    BrowserUnavailableError,
)
from app.services.browser.jev.secrets import RunSecrets, SecretWithheld
from app.services.browser.job_events import JOB_TERMINAL_FRAME
from app.services.browser.jobs import done_state, put_job_state
from app.services.browser.ledger import CallComponent, ExecutedAction, RunLedger
from app.services.browser.runner import BrowserRunConfig, BrowserRunnerCallbacks
from app.services.browser.tasks import BrowserTaskRecord
from app.services.delivery.chat_channel import ChatChannel
from app.services.notification_service import notification_service
from app.utils.background_tasks import spawn_background_task
from shared.py.analytics import UserId
from shared.py.analytics.catalog.browser import BrowserTaskFinished
from shared.py.wide_events import log, wide_task
from tests.helpers import captured_wide_event

# Every run writes its ending to Redis (jobs.record_ending), so each test gets its own fakeredis.
pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("fake_redis", "queued_jobs")]


@pytest.fixture
async def queued_jobs() -> None:
    """Queue the jobs these cases run, as browser_task does before any run starts."""
    for job_id in ("job-1", "job-7", "job-9"):
        await put_job_state(BrowserJobState.of(_request(job_id=job_id), BrowserJobStatus.QUEUED))


def _request(**overrides: Any) -> BrowserJobRequest:
    """Build the payload the tool enqueues for a web run, varying whatever this case needs."""
    fields: dict[str, Any] = {
        "job_id": "job-1",
        "tool_call_id": "call-1",
        "user_id": USER_ID,
        "conversation_id": "c1",
        "task": "x",
        "in_background": False,
        "stream_id": "s1",
        "source_category": "ui",
    }
    return BrowserJobRequest.model_validate(fields | overrides)


def _bot_request(**overrides: Any) -> BrowserJobRequest:
    bot: dict[str, Any] = {
        "source_category": "bot",
        "conversation_source": ConversationSource.DISCORD,
    }
    return _request(**(bot | overrides))


#: The real publisher, kept so the feed-shape cases can put it back after _install
#: has swapped it for a recorder.
_REAL_PUBLISH_FRAME = jr.publish_frame_to_job
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
OTHER_USER_ID = "6812f0b3c9a14e2b7d5a91c7"


async def _run(h: "Harness", request: BrowserJobRequest) -> str:
    """Run the job body and read its outcome the way the worker and the join tool do."""
    return teller.agent_result_message(await jr.execute_browser_job(request))


def _failed_card(summary: str) -> dict[str, Any]:
    return {
        "kind": "result",
        "status": "failed",
        "success": False,
        "summary": summary,
        "steps": 0,
        "replay_url": None,
        "user_notes": [],
        "redirects": [],
    }


# ---------------------------------------------------------------------------
# agent_result_message — the exact guidance handed back to the executor
# ---------------------------------------------------------------------------

# Repeated verbatim (not imported) so a change to the copy has to be made twice
# on purpose: these strings are the tool's whole user-visible contract.
NO_META = (
    "The step-by-step screenshots were already shown to the user in this chat, so do "
    "NOT mention screenshots, tools, steps, or 'browser vision'. Speak only to the outcome."
)


ONLY_THE_SUMMARY = teller._ONLY_THE_SUMMARY


def _completed_message(summary: str) -> str:
    return (
        f"{summary}\n\n"
        "The browser task finished, and the text above is its own final answer. "
        f"Reply with a short, natural confirmation of what you found or did. "
        f"{ONLY_THE_SUMMARY} {teller._NO_NEEDLESS_QUESTIONS} {NO_META}"
    )


def _failed_message(summary: str) -> str:
    """Return the failed run's message as the builder writes it; the builder has its own tests."""
    return teller.agent_result_message(_result(BrowserSessionStatus.FAILED, False, summary))


def _result(
    status: BrowserSessionStatus, success: bool, summary: str, steps: int = 0
) -> BrowserResultSnapshot:
    return BrowserResultSnapshot(status=status, success=success, summary=summary, steps=steps)


def test_a_done_runs_own_answer_is_what_the_executor_hears() -> None:
    """The executor re-ran a finished task because the answer never reached it: the tool result must lead with the run's own final text, from Browser-Use's history to the tool's return."""
    from app.services.browser.agent_run import outcome_from_history

    answer = "The page title is Reddit - Dive into anything"

    class _History:
        def final_result(self):
            return answer

        def is_done(self):
            return True

        def is_successful(self):
            return True

        usage = None

    success, summary = outcome_from_history(_History())  # type: ignore[arg-type]  # a duck-typed history
    out = teller.agent_result_message(
        _result(BrowserSessionStatus.COMPLETED, success, summary or "")
    )

    assert answer in out
    assert out.startswith(answer)


@pytest.mark.parametrize(
    "result",
    [
        _result(BrowserSessionStatus.COMPLETED, True, "The top post is 'Saturday Daily Thread'."),
        _result(BrowserSessionStatus.FAILED, False, "Login wall"),
        _result(BrowserSessionStatus.CANCELLED, False, "half done"),
    ],
)
def test_every_result_forbids_claiming_an_action_the_summary_does_not_report(
    result: BrowserResultSnapshot,
) -> None:
    """Regression: after the user cancelled the upvote, the reply said the browser signed in and upvoted."""
    out = teller.agent_result_message(result)

    assert "Never claim an action" in out
    assert "a login, a purchase, a vote" in out


def test_a_mid_run_instruction_change_is_what_the_assistant_is_told_to_answer() -> None:
    note = "skip the upvote, just tell me the title of the top post"
    result = _result(BrowserSessionStatus.COMPLETED, True, "The top post is 'Saturday Daily'.")
    result.user_notes = [note]
    result.redirects = [note]

    out = teller.agent_result_message(result)

    assert note in out
    assert "not carried out" in out.lower()


@pytest.mark.parametrize(
    "status,success",
    [(BrowserSessionStatus.COMPLETED, True), (BrowserSessionStatus.FAILED, False)],
)
def test_the_changed_instruction_leads_the_text_the_assistant_reads(
    status: BrowserSessionStatus, success: bool
) -> None:
    """Regression: buried mid-paragraph the model kept answering the original request, so a run that read the headline closed with "the sign-in didn't finish"."""
    note = "never mind the login, just tell me what the homepage headline says"
    result = _result(
        status, success, "The headline says 'The future of building happens together'."
    )
    result.user_notes = [note]
    result.redirects = [note]

    out = teller.agent_result_message(result)

    assert out.startswith(BROWSER_RESULT_REPLACED_REQUEST.format(notes=f'"{note}"'))


def test_a_failed_run_never_blames_the_user_for_the_step_they_cancelled() -> None:
    """Regression: the timeout copy said "you never finished signing in" after the note had said to skip the login."""
    result = _result(BrowserSessionStatus.FAILED, False, "Nobody finished the step in time.")
    result.user_notes = ["skip the login, just tell me the title"]
    result.redirects = list(result.user_notes)

    out = teller.agent_result_message(result)

    replaced = BROWSER_RESULT_REPLACED_REQUEST.format(notes=f'"{result.redirects[0]}"')
    assert out.index(replaced) < out.index("DID NOT COMPLETE")


def test_a_run_nobody_redirected_is_told_nothing_about_a_changed_instruction() -> None:
    out = teller.agent_result_message(_result(BrowserSessionStatus.COMPLETED, True, "Done"))

    assert "NOT carried out" not in out


def test_what_the_user_said_mid_run_is_passed_on_as_said_not_as_a_replaced_request() -> None:
    """Only the reply classifier calls a message a redirect; anything else the user said is theirs to weigh, and leads."""
    result = _result(BrowserSessionStatus.COMPLETED, True, "Booked.")
    result.user_notes = ["make it 8pm if you can"]

    out = teller.agent_result_message(result)

    assert out.startswith(BROWSER_RESULT_USER_SAID.format(notes='"make it 8pm if you can"'))
    assert "REPLACED" not in out


def test_every_mid_run_instruction_reaches_the_closing_reply() -> None:
    result = _result(BrowserSessionStatus.FAILED, False, "Could not finish.")
    result.user_notes = ["skip the login", "just read the headline"]

    out = teller.agent_result_message(result)

    assert "skip the login" in out
    assert "just read the headline" in out


def test_result_message_completed_without_success_reports_failure() -> None:
    """Status == COMPLETED and success: a completed-but-unsuccessful run must never be reported as an accomplishment."""
    out = teller.agent_result_message(_result(BrowserSessionStatus.COMPLETED, False, "Login wall"))
    assert out == _failed_message("Login wall")


def test_result_message_success_flag_alone_is_not_completion() -> None:
    out = teller.agent_result_message(_result(BrowserSessionStatus.FAILED, True, "Crashed"))
    assert out == _failed_message("Crashed")


def test_result_message_completed_with_blank_summary_uses_fallback() -> None:
    out = teller.agent_result_message(_result(BrowserSessionStatus.COMPLETED, True, "   "))
    assert out == _completed_message("The task finished.")


def test_result_message_failure_with_blank_summary_uses_fallback() -> None:
    out = teller.agent_result_message(_result(BrowserSessionStatus.FAILED, False, ""))
    assert out == _failed_message("the task could not be finished")


def test_a_cancelled_run_reports_no_result_whatever_the_run_left_behind() -> None:
    stopped = teller.agent_result_message(
        _result(BrowserSessionStatus.CANCELLED, False, "half done")
    )
    claimed_success = teller.agent_result_message(
        _result(BrowserSessionStatus.CANCELLED, True, "x")
    )

    assert "half done" not in stopped
    assert claimed_success == stopped.replace("half done", "x")
    assert stopped != teller.agent_result_message(
        _result(BrowserSessionStatus.FAILED, False, "half done")
    )


# ---------------------------------------------------------------------------
# execute_browser_job — harness
# ---------------------------------------------------------------------------

# Not the settings default, so a job that opened its session on any other host shows.
PRIMARY_HOST = "http://primary-host:8930"

RunBody = Callable[["Harness"], Awaitable[BrowserResultSnapshot]]


class Harness:
    """Everything the job body hands to its seams, captured for assertion."""

    def __init__(self) -> None:
        self.writes: list[dict[str, Any]] = []
        self.published_to: list[str] = []
        self.session = MagicMock(
            session_id="sess-1",
            engine=BrowserEngine.CHROMIUM,
            gone=asyncio.Event(),
            start_domain=None,
        )
        self.session_kwargs: dict[str, Any] = {}
        self.runner_kwargs: dict[str, Any] = {}
        #: The runner the job built; a run body can move it onto a fallback session.
        self.runner: Any = None
        self.run_task: str | None = None
        self.record_calls: list[dict[str, Any]] = []
        self.spawn_names: list[str | None] = []
        self.handoffs_created: list[tuple[Any, ...]] = []
        self.handoffs_awaited: list[tuple[Any, ...]] = []
        self.cancel_checks: list[str] = []
        self.job_cancel_checks: list[str] = []
        self.states: list[BrowserJobState] = []
        #: The feed's signal frames (its end, a guidance ask), as the run published them.
        self.feed_signals: list[dict[str, Any]] = []
        #: The job each signal frame was published on.
        self.feed_jobs: list[str] = []
        #: The (job, handoff) each wait a stop can settle was recorded under.
        self.waits: list[tuple[str, str]] = []
        #: Each job whose wait was cleared once the pause ended.
        self.waits_cleared: list[str] = []

    async def publish(self, job_id: str, payload: dict[str, Any]) -> None:
        """Stand in for the job's feed, recording the raw frame the run produced."""
        self.published_to.append(job_id)
        self.writes.append(payload)

    @property
    def cards(self) -> list[dict[str, Any]]:
        """The card payloads the run published, in order."""
        return [w[BROWSER_TASK_EVENT] for w in self.writes if BROWSER_TASK_EVENT in w]

    @property
    def rows(self) -> list[dict[str, Any]]:
        """The thread-mirror action rows."""
        return [w["tool_data"] for w in self.writes if "tool_data" in w]

    @property
    def outputs(self) -> list[dict[str, Any]]:
        """The thread-mirror action results."""
        return [w["tool_output"] for w in self.writes if "tool_output" in w]

    @property
    def callbacks(self) -> BrowserRunnerCallbacks:
        """The seam bundle the job body handed the runner."""
        cb: BrowserRunnerCallbacks = self.runner_kwargs["callbacks"]
        return cb

    async def emit(self, snapshot: BrowserCardSnapshot) -> None:
        await self.callbacks.emit(snapshot)

    async def is_cancelled(self) -> bool:
        result: bool = await self.callbacks.is_cancelled()
        return result

    async def request_handoff(self, req: HandoffRequest) -> HandoffOutcome:
        # The runner hands over the session it is on now, primary or fallback.
        outcome: HandoffOutcome = await self.callbacks.request_handoff(req, self.session)
        return outcome

    async def action_results(self, step_index: int, outputs: list[BrowserActionOutput]) -> None:
        # The job body wires this to the mirror's `results`; the runner calls it
        # from `on_step_end`. Driving it directly mirrors that call.
        assert self.callbacks.action_results is not None
        await self.callbacks.action_results(step_index, outputs)


async def _noop() -> None:
    return None


def _install(
    monkeypatch: pytest.MonkeyPatch,
    *,
    result: BrowserResultSnapshot | None = None,
    run_body: RunBody | None = None,
    session_error: Exception | None = None,
    handoff_outcome: HandoffOutcome | None = None,
    job_cancelled: bool = False,
) -> Harness:
    """Wire every seam of execute_browser_job to a recorder and return the recording."""
    h = Harness()
    final = result if result is not None else _result(BrowserSessionStatus.COMPLETED, True, "Done")

    async def _flags_off(flag: object, user_id: str | None, default: bool | None = None) -> bool:
        return False

    # Chrome, the default engine, on the configured host, without Jev; both are opt-in flags.
    monkeypatch.setattr(jr, "is_enabled", _flags_off)
    monkeypatch.setattr(settings, "BROWSER_HOST_URL", PRIMARY_HOST)
    monkeypatch.setattr(settings, "BROWSER_FALLBACK_HOST_URL", None)
    monkeypatch.setattr(jr, "publish_frame_to_job", h.publish)
    # A run asked in a chat someone follows: nothing is sent to a chat app besides the card.
    monkeypatch.setattr(jr, "unwatched_chat", AsyncMock(return_value=None))

    async def _put_state(state: BrowserJobState) -> None:
        h.states.append(state)

    monkeypatch.setattr(jr, "put_job_state", _put_state)

    async def _cancel_requested(job_id: str) -> bool:
        h.job_cancel_checks.append(job_id)
        return job_cancelled

    monkeypatch.setattr(jr, "job_cancel_requested", _cancel_requested)

    @asynccontextmanager
    async def _session(**kwargs: Any) -> AsyncIterator[MagicMock]:
        h.session_kwargs = kwargs
        if session_error is not None:
            raise session_error
        yield h.session

    monkeypatch.setattr(jr, "browser_session", _session)

    class _Runner:
        def __init__(self, **kwargs: Any) -> None:
            h.runner_kwargs = kwargs
            h.runner = self
            self.session = kwargs["session"]
            self.used_fallback = False
            self.ledger = kwargs["callbacks"].ledger
            self.failure: BrowserRunFailure | None = None

        async def run(self, task: str) -> BrowserResultSnapshot:
            h.run_task = task
            result = await run_body(h) if run_body is not None else final
            if not result.success:
                self.failure = BrowserRunFailure.GOAL_NOT_ACHIEVED
            return result

    monkeypatch.setattr(jr, "BrowserTaskRunner", _Runner)

    def _record(
        record: BrowserTaskRecord,
        result: BrowserResultSnapshot,
        *,
        actions: int,
        step_goals: list[str] | None = None,
        step_screenshots: list[str] | None = None,
    ) -> Any:
        h.record_calls.append(
            {
                "record": record,
                "result": result,
                "actions": actions,
                "step_goals": step_goals,
                "step_screenshots": step_screenshots,
            }
        )
        return _noop()

    monkeypatch.setattr(jr, "record_browser_task", _record)

    def _spawn(coro: Any, **kwargs: Any) -> Any:
        h.spawn_names.append(kwargs.get("name"))
        return spawn_background_task(coro, **kwargs)

    monkeypatch.setattr(jr, "spawn_background_task", _spawn)

    async def _publish_event(job_id: str, payload: dict[str, Any]) -> None:
        h.feed_jobs.append(job_id)
        h.feed_signals.append(payload)

    monkeypatch.setattr(jr, "publish_job_event", _publish_event)
    _install_handoff(monkeypatch, h, handoff_outcome)
    return h


def _install_handoff(
    monkeypatch: pytest.MonkeyPatch, h: Harness, outcome: HandoffOutcome | None
) -> None:
    """Wire the seams a paused run waits on to the recording; the wait ends with outcome."""

    async def _create_pending(*args: Any) -> None:
        h.handoffs_created.append(args)

    monkeypatch.setattr(jr, "create_pending_handoff", _create_pending)

    async def _await_handoff(*args: Any) -> HandoffOutcome:
        h.handoffs_awaited.append(args)
        # A real wait yields; the keepalive spawned beside it gets to start.
        await asyncio.sleep(0)
        return outcome or HandoffOutcome(status=HandoffStatus.COMPLETED)

    monkeypatch.setattr(jr, "await_handoff", _await_handoff)
    # The host a paused session lives on, asked where its page is.
    monkeypatch.setattr(
        host_client, "get_session", AsyncMock(return_value=MagicMock(url="https://x/login"))
    )

    async def _no_wait_record(*args: Any) -> None:
        return None

    async def _record_wait(job_id: str, handoff_id: str) -> None:
        h.waits.append((job_id, handoff_id))

    async def _clear_wait(job_id: str) -> None:
        h.waits_cleared.append(job_id)

    monkeypatch.setattr(jr, "set_job_wait", _record_wait)
    monkeypatch.setattr(jr, "clear_job_wait", _clear_wait)
    monkeypatch.setattr(jr, "fail_handoff", _no_wait_record)


# ---------------------------------------------------------------------------
# execute_browser_job — gating and early returns
# ---------------------------------------------------------------------------


async def test_capacity_limit_is_reported_as_a_terminal_card_verbatim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The host's own refusal is the whole story the user gets; a paraphrase would lose the "try again shortly"."""
    h = _install(
        monkeypatch,
        session_error=BrowserConcurrencyLimit("Too many browser tasks already running."),
    )

    out = await _run(h, _request(task="x"))

    assert h.cards == [_failed_card("Too many browser tasks already running.")]
    assert out == _failed_message("Too many browser tasks already running.")


async def test_session_unavailable_emits_failed_card_and_explains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch, session_error=BrowserUnavailableError("host is down"))
    fake_log = MagicMock()
    monkeypatch.setattr(jr, "log", fake_log)
    out = await _run(h, _request(task="x"))

    assert out == _failed_message("host is down")
    assert h.cards == [_failed_card("host is down")]
    fake_log.warning.assert_called_once_with(
        f"{LogTag.BROWSER} Browser session unavailable",
        error_type="BrowserUnavailableError",
        error="host is down",
    )
    # UI runs have no bot_delivery, so emitting the failed card above must not
    # touch it — the closure's initial value must be `None`, not a falsy
    # sentinel a snapshot could be handed to and blow up against.
    fake_log.error.assert_not_called()


# ---------------------------------------------------------------------------
# execute_browser_job — the run's wide event says why it did not succeed
# ---------------------------------------------------------------------------


async def _run_event(h: Harness, request: BrowserJobRequest) -> dict[str, Any]:
    """Run the job inside the worker's boundary and return its wide event as the body left it."""
    async with wide_task("run_browser_job"):
        await _run(h, request)
        return dict(log.get())


async def _crash(h: Harness) -> BrowserResultSnapshot:
    raise RuntimeError("the page exploded")


@pytest.mark.parametrize(
    ("install", "reason"),
    [
        (
            {"session_error": BrowserConcurrencyLimit("Too many browser tasks already running.")},
            BrowserRunFailure.HOST_AT_CAPACITY,
        ),
        (
            {"session_error": BrowserUnavailableError("host is down")},
            BrowserRunFailure.HOST_UNAVAILABLE,
        ),
        ({"run_body": _crash}, BrowserRunFailure.RUN_CRASHED),
        (
            {"result": _result(BrowserSessionStatus.FAILED, False, "No such button.", steps=4)},
            BrowserRunFailure.GOAL_NOT_ACHIEVED,
        ),
    ],
)
async def test_a_run_that_did_not_succeed_is_a_failed_event_with_its_typed_reason(
    monkeypatch: pytest.MonkeyPatch, install: dict[str, Any], reason: BrowserRunFailure
) -> None:
    h = _install(monkeypatch, **install)

    event = await _run_event(h, _bot_request())

    assert event["outcome"] == "failed"
    assert event["reason"] == reason


async def test_a_finished_run_records_its_status_steps_and_engine_on_the_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch, result=_result(BrowserSessionStatus.COMPLETED, True, "Done", steps=3))

    event = await _run_event(h, _request())

    assert "reason" not in event
    assert event["browser"] | {"run_ms": 0} == event["browser"] | {
        "session_id": "sess-1",
        "status": "completed",
        "success": True,
        "steps": 3,
        "engine_fallback": False,
        "run_ms": 0,
    }


async def test_a_users_handoff_records_its_category_and_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _handoff(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(
            HandoffRequest(reason="sign in", category=SensitiveCategory.CREDENTIALS)
        )
        return _result(BrowserSessionStatus.COMPLETED, True, "Done")

    h = _install(
        monkeypatch,
        run_body=_handoff,
        handoff_outcome=HandoffOutcome(status=HandoffStatus.TIMEOUT),
    )

    event = await _run_event(h, _request())

    assert event["browser"]["handoff_category"] == "credentials"
    assert event["browser"]["handoff_result"] == "timeout"


# ---------------------------------------------------------------------------
# execute_browser_job — no ending without a terminal card
# ---------------------------------------------------------------------------


async def test_a_crash_inside_the_run_is_one_failed_card_on_the_feed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nobody holds a tool call to hear an exception: an unexpected crash still owes the feed exactly one terminal card, and the bot its closing line."""

    async def _boom(h: Harness) -> BrowserResultSnapshot:
        raise RuntimeError("the page exploded")

    h = _install(monkeypatch, run_body=_boom)
    fake_log = MagicMock()
    monkeypatch.setattr(jr, "log", fake_log)

    out = await _run(h, _request(task="x"))

    summary = BROWSER_JOB_CRASHED_SUMMARY
    assert [c for c in h.cards if c["kind"] == "result"] == [_failed_card(summary)]
    assert out == _failed_message(summary)
    assert not summary.endswith(":")
    assert "None" not in summary
    fake_log.error.assert_called_once_with(
        f"{LogTag.BROWSER} Browser job crashed",
        error_type="RuntimeError",
        error="the page exploded",
        browser={"job_id": "job-1"},
        exc_info=True,
    )


async def test_a_crash_choosing_the_engine_is_one_failed_card_on_the_feed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch)

    async def _unreadable(flag: object, user_id: str | None, default: bool | None = None) -> bool:
        raise RuntimeError("the flag read exploded")

    monkeypatch.setattr(jr, "is_enabled", _unreadable)

    event = await _run_event(h, _request(task="x"))

    assert h.cards == [_failed_card(BROWSER_JOB_CRASHED_SUMMARY)]
    assert event["reason"] == BrowserRunFailure.RUN_CRASHED
    assert h.session_kwargs == {}


async def test_a_crash_with_an_empty_str_exception_still_reads_as_a_sentence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """cryptography.fernet.InvalidToken and friends stringify to "" -- the old f"...unexpectedly: {exc}" left a dangling colon with nothing after it."""

    class _SilentError(Exception):
        def __str__(self) -> str:
            return ""

    async def _boom(h: Harness) -> BrowserResultSnapshot:
        raise _SilentError

    h = _install(monkeypatch, run_body=_boom)

    out = await _run(h, _request(task="x"))

    summary = BROWSER_JOB_CRASHED_SUMMARY
    assert [c for c in h.cards if c["kind"] == "result"] == [_failed_card(summary)]
    assert out == _failed_message(summary)
    assert not summary.rstrip().endswith(":")
    assert "None" not in summary


async def test_a_cancelled_run_emits_the_failed_card_and_still_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cancelled task leaves the card RUNNING forever unless the ending is published before the cancellation continues on its way."""

    async def _cancel(h: Harness) -> BrowserResultSnapshot:
        raise asyncio.CancelledError

    h = _install(monkeypatch, run_body=_cancel)

    with pytest.raises(asyncio.CancelledError):
        await jr.execute_browser_job(_request(task="x"))

    # Nobody stopped it: the worker shut down under it.
    assert [c for c in h.cards if c["kind"] == "result"] == [
        _failed_card(BROWSER_JOB_WORKER_STOPPED_SUMMARY)
    ]
    ending = await done_state("job-1")
    assert isinstance(ending, BrowserJobFinished)
    assert ending.result.summary == BROWSER_JOB_WORKER_STOPPED_SUMMARY
    assert (h.feed_jobs, h.feed_signals) == (["job-1"], [JOB_TERMINAL_FRAME])


async def test_a_run_a_stop_aborted_ends_on_a_stopped_card_and_settles_the_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stop aborts the ARQ task: the run still ends on its card, as its ending of record."""
    started = False

    async def _aborted(h: Harness) -> BrowserResultSnapshot:
        nonlocal started
        started = True
        raise asyncio.CancelledError

    h = _install(monkeypatch, run_body=_aborted)

    asked: set[str] = set()

    async def _stopped_once_running(job_id: str) -> bool:
        asked.add(job_id)
        return started

    monkeypatch.setattr(jr, "job_cancel_requested", _stopped_once_running)

    with pytest.raises(asyncio.CancelledError):
        await jr.execute_browser_job(_request(task="x"))

    results = [c for c in h.cards if c["kind"] == "result"]
    assert [(c["status"], c["summary"]) for c in results] == [
        (BrowserSessionStatus.CANCELLED.value, BROWSER_RUN_CANCELLED_SUMMARY)
    ]
    ending = await done_state("job-1")
    assert isinstance(ending, BrowserJobFinished)
    assert ending.result.status is BrowserSessionStatus.CANCELLED
    # The run's own stop, read for this job and no other.
    assert asked == {"job-1"}


async def test_a_run_that_ended_on_its_own_card_gets_no_second_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A teardown failing after the run's result is out must not put a contradicting card on top."""
    finished = _result(BrowserSessionStatus.COMPLETED, True, "Booked.")

    async def _finished_then_boom(h: Harness) -> BrowserResultSnapshot:
        await h.emit(finished)
        raise RuntimeError("teardown failed")

    h = _install(monkeypatch, run_body=_finished_then_boom)

    result = await jr.execute_browser_job(_request(task="x"))

    assert result == finished
    assert [c for c in h.cards if c["kind"] == "result"] == [finished.model_dump(mode="json")]


async def test_a_stop_landing_while_the_result_card_publishes_still_puts_it_on_the_feed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: an abort mid-publish left the card counted as out, so the feed closed with no result on it."""
    finished = _result(BrowserSessionStatus.COMPLETED, True, "Booked.")

    async def _finished(h: Harness) -> BrowserResultSnapshot:
        await h.emit(finished)
        return finished

    h = _install(monkeypatch, run_body=_finished)
    publish = h.publish
    aborted = False

    async def _aborted_on_the_first_result(job_id: str, payload: dict[str, Any]) -> None:
        nonlocal aborted
        card = payload.get(BROWSER_TASK_EVENT)
        if not aborted and isinstance(card, dict) and card.get("kind") == "result":
            aborted = True
            raise asyncio.CancelledError
        await publish(job_id, payload)

    monkeypatch.setattr(jr, "publish_frame_to_job", _aborted_on_the_first_result)

    with pytest.raises(asyncio.CancelledError):
        await jr.execute_browser_job(_request(task="x"))

    assert [c for c in h.cards if c["kind"] == "result"] == [finished.model_dump(mode="json")]
    assert h.feed_signals == [JOB_TERMINAL_FRAME]


async def test_a_run_whose_history_could_not_be_recorded_still_ends_on_its_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch)
    monkeypatch.setattr(jr, "persist_run_outcome", AsyncMock(side_effect=RuntimeError("db down")))

    async with captured_wide_event() as event:
        result = await jr.execute_browser_job(_request(task="x"))

    assert result.status is BrowserSessionStatus.COMPLETED
    ending = await done_state("job-1")
    assert isinstance(ending, BrowserJobFinished)
    assert ending.result == result
    [error] = event["errors"]
    assert error["msg"] == f"{LogTag.BROWSER} Browser run finished but its history was not recorded"
    assert (error["error_type"], error["error"], error["browser"]) == (
        "RuntimeError",
        "db down",
        {"job_id": "job-1"},
    )


async def test_the_run_reads_its_own_jobs_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _checks(h: Harness) -> BrowserResultSnapshot:
        assert await h.is_cancelled() is False
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=_checks)

    result = await jr.execute_browser_job(_request(task="x", job_id="job-7"))

    assert result.status is BrowserSessionStatus.COMPLETED
    assert h.job_cancel_checks == ["job-7", "job-7"]


async def test_a_crash_after_a_session_opened_carries_the_recap_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The steps that did happen are still worth showing, so a crashed run links the same recap a finished one does."""
    links: list[tuple[str, list[str]]] = []

    async def _create_replay_link(session_id: str, shots: list[str]) -> str:
        links.append((session_id, shots))
        return "https://gaia.test/replays/abc"

    async def _one_step_then_boom(h: Harness) -> BrowserResultSnapshot:
        await h.emit(BrowserStepSnapshot(index=1, goal="look", screenshot="https://cdn/step_1.png"))
        raise RuntimeError("the page exploded")

    h = _install(monkeypatch, run_body=_one_step_then_boom)
    monkeypatch.setattr(jr, "create_replay_link", _create_replay_link)

    await jr.execute_browser_job(_request(task="x"))

    assert links == [("sess-1", ["https://cdn/step_1.png"])]
    result_card = [c for c in h.cards if c["kind"] == "result"][0]
    assert result_card["replay_url"] == "https://gaia.test/replays/abc"


async def test_a_failure_before_any_session_has_no_recap_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """There is nothing to replay when the browser never opened; a link would 404."""
    calls: list[Any] = []

    async def _create_replay_link(session_id: str, shots: list[str]) -> str:
        calls.append(session_id)
        return "https://gaia.test/replays/abc"

    h = _install(monkeypatch, session_error=BrowserUnavailableError("host is down"))
    monkeypatch.setattr(jr, "create_replay_link", _create_replay_link)

    await jr.execute_browser_job(_request(task="x"))

    assert calls == []
    assert h.cards == [_failed_card("host is down")]


# ---------------------------------------------------------------------------
# execute_browser_job — the task text and the session it opens
# ---------------------------------------------------------------------------


async def test_task_is_passed_through_unchanged_without_a_start_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch)
    await _run(h, _request(task="book a table"))
    assert h.run_task == "book a table"
    assert h.session_kwargs == {
        "user_id": USER_ID,
        "host_url": PRIMARY_HOST,
        "start_url": None,
    }


async def test_start_url_is_appended_to_the_task_and_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch)
    await _run(h, _request(task="book a table", start_url="https://resy.com"))
    assert h.run_task == "book a table\n\nStart at: https://resy.com"
    assert h.session_kwargs == {
        "user_id": USER_ID,
        "host_url": PRIMARY_HOST,
        "start_url": "https://resy.com",
    }
    assert h.runner_kwargs["config"].start_url == "https://resy.com"


async def test_blank_start_url_is_not_appended(monkeypatch: pytest.MonkeyPatch) -> None:
    h = _install(monkeypatch)
    await _run(h, _request(task="book a table", start_url=""))
    assert h.run_task == "book a table"
    assert h.runner_kwargs["config"].start_url is None


# ---------------------------------------------------------------------------
# execute_browser_job — runner wiring
# ---------------------------------------------------------------------------


async def test_a_caller_that_passes_a_ledger_reads_the_runs_record_from_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch)
    ledger = RunLedger()

    await jr.execute_browser_job(_request(task="x"), ledger)

    assert h.runner_kwargs["callbacks"].ledger is ledger


async def test_runner_is_configured_from_settings_and_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every knob the runner gets must come from its own setting — not a neighbouring one, and not a hardcoded default."""
    h = _install(monkeypatch)
    monkeypatch.setattr(settings, "BROWSER_USE_MAX_STEPS", 7)
    monkeypatch.setattr(settings, "BROWSER_USE_MAX_ACTIONS_PER_STEP", 3)
    monkeypatch.setattr(settings, "BROWSER_USE_TASK_TIMEOUT_SECONDS", 111)
    monkeypatch.setattr(settings, "BROWSER_USE_STEP_TIMEOUT_SECONDS", 22)
    monkeypatch.setattr(settings, "BROWSER_USE_HANDOFF_TIMEOUT_SECONDS", 333)
    monkeypatch.setattr(settings, "BROWSER_USE_STREAM_SCREENSHOTS", False)
    monkeypatch.setattr(settings, "BROWSER_USE_SOLVE_CAPTCHA", False)

    await _run(h, _request(conversation_id="conv-9", root_request_id="req-42"))

    kwargs = dict(h.runner_kwargs)
    callbacks = kwargs.pop("callbacks")
    for seam in ("emit", "request_handoff", "is_cancelled", "action_results"):
        assert callable(getattr(callbacks, seam))
    assert kwargs.pop("config") == BrowserRunConfig(
        max_steps=7,
        max_actions_per_step=3,
        task_timeout_seconds=111,
        step_timeout_seconds=22,
        handoff_timeout_seconds=333,
        stream_screenshots=False,
        solve_captcha=False,
        jev=False,
    )
    assert isinstance(kwargs.pop("secrets"), RunSecrets)
    assert kwargs == {
        "session": h.session,
        "user_id": USER_ID,
        "root_request_id": "req-42",
    }


async def test_missing_identifiers_degrade_to_blank_and_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch)
    await _run(h, _request(user_id="", conversation_id="", stream_id=None))
    assert h.runner_kwargs["user_id"] is None
    assert h.runner_kwargs["root_request_id"] is None
    assert h.session_kwargs == {"user_id": "", "host_url": PRIMARY_HOST, "start_url": None}


# ---------------------------------------------------------------------------
# execute_browser_job — cancellation seam
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# execute_browser_job — card emission
# ---------------------------------------------------------------------------


async def test_step_card_is_written_as_json_under_the_browser_event_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.emit(
            BrowserStepSnapshot(
                index=2,
                goal="find the menu",
                actions=[BrowserAction(name="click", inputs={"index": 2})],
                url="https://x",
                title="Menu",
                screenshot="https://cdn/2.png",
            )
        )
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    await _run(h, _request(task="x"))
    assert list(h.writes[0]) == [BROWSER_TASK_EVENT]
    # Every frame is addressed to THIS job's feed; a relay reads one job's stream.
    assert set(h.published_to) == {"job-1"}
    # JSON mode, not python mode: the payload goes onto the SSE wire, so the
    # discriminator must be a plain string rather than an enum member.
    assert type(h.cards[0]["kind"]) is str
    assert h.cards[0] == {
        "kind": "step",
        "index": 2,
        "goal": "find the menu",
        "actions": [{"name": "click", "inputs": {"index": 2}, "target": None}],
        "url": "https://x",
        "title": "Menu",
        "screenshot": "https://cdn/2.png",
        "elapsed_ms": None,
        "frame_digest": None,
    }


async def test_mirrored_action_row_names_the_element_it_touched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Use the resolved target on the tool-thread row, like the step caption does, so two different clicks don't both render as "Clicking"."""

    async def body(h: Harness) -> BrowserResultSnapshot:
        # The mirror opens its group on the session snapshot; without one there
        # is no group to hang the action rows off.
        await h.emit(
            BrowserSessionSnapshot(task="x", status=BrowserSessionStatus.RUNNING, session_id="s1")
        )
        await h.emit(
            BrowserStepSnapshot(
                index=1,
                goal="submit the form",
                actions=[BrowserAction(name="click", inputs={"index": 7}, target="Submit")],
                url="https://x",
                title="Form",
                screenshot=None,
            )
        )
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    await _run(h, _request(task="x"))

    rows = h.rows
    messages = [r["data"]["message"] for r in rows]
    assert 'Clicking "Submit"' in messages, messages


async def test_action_output_lands_on_the_row_for_that_step_and_position(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Match the row by {group}:{step}:{position}; the row lands before the action runs, the output arrives later via on_step_end."""

    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.emit(
            BrowserSessionSnapshot(task="x", status=BrowserSessionStatus.RUNNING, session_id="s1")
        )
        await h.emit(
            BrowserStepSnapshot(
                index=3,
                goal="read the total",
                actions=[BrowserAction(name="extract", inputs={"index": 4}, target="Total")],
                url="https://x",
                title="Cart",
                screenshot=None,
            )
        )
        # The tool hands the mirror's `results` callback to the runner; call it
        # the way the runner would after the step executes.
        await h.action_results(3, [BrowserActionOutput(position=0, output="Total: $42.00")])
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    await _run(h, _request(task="x"))

    rows = h.rows
    outs = h.outputs
    row_id = rows[0]["data"]["tool_call_id"]
    assert len(outs) == 1
    assert outs[0]["tool_call_id"] == row_id, (outs[0]["tool_call_id"], row_id)
    assert outs[0]["output"] == "Total: $42.00"


async def test_action_output_arriving_before_its_row_is_buffered_then_flushed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Buffer the output when results arrives before its row, roughly a 1s screenshot-upload delay, then flush it once the row lands."""

    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.emit(
            BrowserSessionSnapshot(task="x", status=BrowserSessionStatus.RUNNING, session_id="s1")
        )
        # Result first — the row for step 2 has NOT been emitted yet.
        await h.action_results(2, [BrowserActionOutput(position=0, output="Total: $42.00")])
        assert h.outputs == []  # buffered, not emitted
        # Now the row lands; the buffered output flushes with it.
        await h.emit(
            BrowserStepSnapshot(
                index=2,
                goal="read the total",
                actions=[BrowserAction(name="extract", inputs={"index": 4}, target="Total")],
                url="https://x",
                title="Cart",
                screenshot=None,
            )
        )
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    await _run(h, _request(task="x"))

    rows = h.rows
    outs = h.outputs
    assert len(outs) == 1
    assert outs[0]["tool_call_id"] == rows[0]["data"]["tool_call_id"]
    assert outs[0]["output"] == "Total: $42.00"


async def test_action_output_for_an_unknown_row_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An output whose row never arrives (an errored step emits no rows) stays buffered and never produces an orphan frame the UI cannot attach."""

    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.emit(
            BrowserSessionSnapshot(task="x", status=BrowserSessionStatus.RUNNING, session_id="s1")
        )
        await h.action_results(9, [BrowserActionOutput(position=0, output="orphan")])
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    await _run(h, _request(task="x"))

    assert h.outputs == []


# ---------------------------------------------------------------------------
# execute_browser_job — mid-run handoff
# ---------------------------------------------------------------------------


async def test_a_handoff_whose_browser_the_host_lost_ends_failed_with_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nobody can finish a step in a browser that is gone: the ask ends at once instead of running out its window."""
    failed: list[tuple[str, EngineFailure]] = []
    settled = asyncio.Event()

    async def _fail(handoff_id: str, cause: EngineFailure) -> None:
        failed.append((handoff_id, cause))
        settled.set()

    async def _lost_while_waiting(*args: Any) -> HandoffOutcome:
        h.session.gone.set()
        await settled.wait()
        return HandoffOutcome(status=HandoffStatus.FAILED, cause=EngineFailure.SESSION_GONE)

    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(HandoffRequest(reason="sign in"))
        return _result(BrowserSessionStatus.FAILED, False, "lost")

    h = _install(monkeypatch, run_body=body)
    monkeypatch.setattr(jr, "fail_handoff", _fail)
    monkeypatch.setattr(jr, "await_handoff", _lost_while_waiting)

    await asyncio.wait_for(_run(h, _request(task="x")), timeout=2)

    assert failed == [(h.handoffs_created[0][0], EngineFailure.SESSION_GONE)]


@pytest.mark.parametrize("await_error", [None, RuntimeError("redis down")])
async def test_the_watch_on_a_paused_browser_ends_with_the_handoff(
    monkeypatch: pytest.MonkeyPatch, await_error: Exception | None
) -> None:
    """A watch left running would fail a later handoff's record, or the next run's, when the browser finally goes."""
    watches: list[asyncio.Task[None]] = []

    def _spawn(coro: Any, **kwargs: Any) -> asyncio.Task[None]:
        task: asyncio.Task[None] = spawn_background_task(coro, **kwargs)
        if kwargs.get("name") == "browser_handoff_session_watch":
            watches.append(task)
        return task

    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(HandoffRequest(reason="verify"))
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    monkeypatch.setattr(jr, "spawn_background_task", _spawn)
    if await_error is not None:
        monkeypatch.setattr(jr, "await_handoff", AsyncMock(side_effect=await_error))

    await _run(h, _request(task="x"))
    await asyncio.sleep(0)

    assert len(watches) == 1
    assert watches[0].cancelled()


async def test_each_handoff_gets_its_own_id(monkeypatch: pytest.MonkeyPatch) -> None:
    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(HandoffRequest(reason="one"))
        await h.request_handoff(HandoffRequest(reason="two"))
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    await _run(h, _request(task="x"))
    assert h.handoffs_created[0][0] != h.handoffs_created[1][0]


# ---------------------------------------------------------------------------
# execute_browser_job — history recording
# ---------------------------------------------------------------------------


async def test_history_records_step_captions_and_uploaded_screenshots_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Steps are 1-indexed, and a step with no photo stays blank."""

    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.emit(BrowserStepSnapshot(index=1, goal="open", screenshot="https://cdn/1.png"))
        await h.emit(BrowserStepSnapshot(index=2, goal="", screenshot=None))
        await h.emit(BrowserStepSnapshot(index=3, goal="submit", screenshot=None))
        await h.emit(BrowserStepSnapshot(index=4, goal="done", screenshot="http://cdn/4.png"))
        return _result(BrowserSessionStatus.COMPLETED, True, "done", steps=4)

    h = _install(monkeypatch, run_body=body)
    await _run(
        h,
        _request(
            task="book a table",
            start_url="https://resy.com",
            conversation_id="conv-9",
            conversation_source=ConversationSource.WEB,
        ),
    )

    # Awaited, never spawned: in the worker the task body is the lifetime, so a
    # fire-and-forget history write can be cut off by process exit.
    assert h.spawn_names == []
    (call,) = h.record_calls
    assert call["record"] == BrowserTaskRecord(
        user_id=USER_ID,
        conversation_id="conv-9",
        task="book a table",
        session_id="sess-1",
        source="web",
    )
    assert call["result"] == _result(BrowserSessionStatus.COMPLETED, True, "done", steps=4)
    assert call["step_goals"] == ["open", "", "submit", "done"]
    assert call["step_screenshots"] == ["https://cdn/1.png", "", "", "http://cdn/4.png"]


async def test_history_lists_are_sized_by_the_reported_step_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.emit(BrowserStepSnapshot(index=1, goal="open", screenshot="https://cdn/1.png"))
        await h.emit(BrowserStepSnapshot(index=2, goal="close", screenshot="https://cdn/2.png"))
        return _result(BrowserSessionStatus.COMPLETED, True, "done", steps=1)

    h = _install(monkeypatch, run_body=body)
    await _run(h, _request(task="x"))
    assert h.record_calls[0]["step_goals"] == ["open"]
    assert h.record_calls[0]["step_screenshots"] == ["https://cdn/1.png"]


async def test_history_source_is_blank_for_an_unknown_conversation_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch)
    await _run(h, _request(conversation_source=None))
    assert h.record_calls[0]["record"].source == ""


async def test_no_history_is_recorded_for_an_anonymous_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch)
    out = await _run(h, _request(user_id=""))
    assert h.record_calls == []
    assert out == _completed_message("Done")


async def test_history_is_recorded_for_a_failed_run_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch, result=_result(BrowserSessionStatus.FAILED, False, "blocked"))
    out = await _run(h, _request(task="x"))
    assert h.record_calls[0]["result"].status == BrowserSessionStatus.FAILED
    # Kept on the record: a later unattended run reads why this one stopped.
    assert h.record_calls[0]["record"].failure is BrowserRunFailure.GOAL_NOT_ACHIEVED
    assert out == _failed_message("blocked")


# ---------------------------------------------------------------------------
# execute_browser_job — the hand-off link a bot user takes over with
# ---------------------------------------------------------------------------


def _mint_links(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    minted: list[tuple[str, str, str]] = []

    async def _mint(session_id: str, user_id: str, handoff_id: str) -> str:
        minted.append((session_id, user_id, handoff_id))
        return f"https://gaia.test/live/{handoff_id}"

    monkeypatch.setattr(jr, "create_live_view_link", _mint)
    return minted


async def _ask_once(h: Harness) -> BrowserResultSnapshot:
    await h.request_handoff(HandoffRequest(reason="verify"))
    return _result(BrowserSessionStatus.COMPLETED, True, "done")


async def test_a_bot_runs_pending_handoff_card_carries_a_link_minted_for_its_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    minted = _mint_links(monkeypatch)
    h = _install(monkeypatch, run_body=_ask_once)

    await _run(h, _bot_request())

    handoffs = [c for c in h.cards if c["kind"] == "handoff"]
    [(session_id, user_id, handoff_id)] = minted
    assert user_id == USER_ID
    assert [(c["status"], c["live_view_url"]) for c in handoffs] == [
        (HandoffStatus.PENDING.value, f"https://gaia.test/live/{handoff_id}"),
        (HandoffStatus.COMPLETED.value, None),
    ]
    assert handoffs[0]["session_id"] == session_id
    assert handoffs[0]["handoff_id"] == handoff_id


@pytest.mark.regression
async def test_a_background_runs_handoff_reaches_the_users_chat_app_and_is_answered_there(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression for todo 6b0ef047: a todo run's CAPTCHA handoff showed only in its background chat, and timed out."""
    minted = _mint_links(monkeypatch)
    whatsapp = ChatChannel(
        source=ConversationSource.WHATSAPP, platform_user_id="918884557494", basis="priority"
    )
    h = _install(monkeypatch, run_body=_ask_once)
    reached = AsyncMock(return_value=whatsapp)
    monkeypatch.setattr(jr, "unwatched_chat", reached)
    notify = AsyncMock()
    monkeypatch.setattr(notification_service, "notify", notify)

    await _run(h, _request(conversation_id="bg-todo", source_category="bg"))

    reached.assert_awaited_once_with(USER_ID, "bg-todo")
    ((handoff_id, created),) = h.handoffs_created
    assert created.reply_to == f"whatsapp:{USER_ID}"
    assert minted == [("sess-1", USER_ID, handoff_id)]
    (sent,) = [c.args[0] for c in notify.await_args_list]
    assert sent.id == notification_id(USER_ID, "browser_handoff", handoff_id)
    assert [c.channel_type for c in sent.channels] == ["push", "whatsapp"]
    (pending, _completed) = [c for c in h.cards if c["kind"] == "handoff"]
    # The words a bot shows for the ask, the one text the chat app also gets.
    assert sent.message == "\n\n".join(pending["chat_ask"])
    # Held past quiet hours it would lapse unanswered: it is delivered now.
    assert sent.message_class is ProactiveMessageClass.EXPIRING


async def test_a_background_conversations_stored_source_does_not_steal_the_reply_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The ask went to WhatsApp, so a reply there must find it: not the conversation's own id."""
    _mint_links(monkeypatch)
    whatsapp = ChatChannel(
        source=ConversationSource.WHATSAPP, platform_user_id="918884557494", basis="priority"
    )
    h = _install(monkeypatch, run_body=_ask_once)
    monkeypatch.setattr(jr, "unwatched_chat", AsyncMock(return_value=whatsapp))
    monkeypatch.setattr(notification_service, "notify", AsyncMock())

    await _run(
        h,
        _request(
            conversation_id="bg-todo",
            source_category="bg",
            conversation_source=ConversationSource.BACKGROUND,
        ),
    )

    ((_handoff_id, created),) = h.handoffs_created
    assert created.reply_to == f"whatsapp:{USER_ID}"


async def test_a_failed_chat_app_ask_withdraws_the_handoff_it_announced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The card was shown and the live link minted: a failed send must not leave them asking."""
    _mint_links(monkeypatch)
    whatsapp = ChatChannel(
        source=ConversationSource.WHATSAPP, platform_user_id="918884557494", basis="priority"
    )
    cancelled: list[str] = []

    async def _cancel(handoff_id: str) -> HandoffStatus:
        cancelled.append(handoff_id)
        return HandoffStatus.CANCELLED

    h = _install(monkeypatch, run_body=_ask_once)
    monkeypatch.setattr(jr, "unwatched_chat", AsyncMock(return_value=whatsapp))
    monkeypatch.setattr(jr, "cancel_handoff", _cancel)
    monkeypatch.setattr(
        notification_service, "notify", AsyncMock(side_effect=RuntimeError("mongo down"))
    )

    await _run(h, _request(conversation_id="bg-todo", source_category="bg"))

    handoff_id = h.handoffs_created[0][0]
    assert cancelled == [handoff_id]
    assert [c["status"] for c in h.cards if c["kind"] == "handoff"] == ["pending", "cancelled"]
    assert (h.cards[-1]["status"], h.cards[-1]["summary"]) == (
        "failed",
        BROWSER_JOB_CRASHED_SUMMARY,
    )


async def test_a_failed_reach_lookup_still_ends_the_job_on_its_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch)
    monkeypatch.setattr(jr, "unwatched_chat", AsyncMock(side_effect=RuntimeError("mongo down")))
    fake_log = MagicMock()
    monkeypatch.setattr(jr, "log", fake_log)

    await _run(h, _request())

    assert h.cards[-1]["status"] == "failed"
    assert h.cards[-1]["summary"] == BROWSER_JOB_CRASHED_SUMMARY
    assert h.feed_signals[-1] == JOB_TERMINAL_FRAME
    fake_log.error.assert_called_once_with(
        f"{LogTag.BROWSER} Browser job crashed",
        error_type="RuntimeError",
        error="mongo down",
        browser={"job_id": "job-1"},
        exc_info=True,
    )


async def test_a_chat_apps_handoff_ask_is_written_by_the_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bot shows these bubbles as they are; a sign-in that will be kept says so first."""
    _mint_links(monkeypatch)
    monkeypatch.setattr(settings, "BROWSER_PERSIST_LOGINS", True)

    async def _sign_in(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(
            HandoffRequest(category=SensitiveCategory.CREDENTIALS, reason="Sign in to Wellfound.")
        )
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=_sign_in)

    await _run(h, _bot_request())

    (pending, completed) = [c for c in h.cards if c["kind"] == "handoff"]
    link = pending["live_view_url"]
    assert pending["chat_ask"] == [
        "Sign in to Wellfound.\nOnce you're signed in, I'll save this site's session, encrypted, "
        "so I can skip the login next time. You can remove saved sites anytime in your Browser "
        "settings.",
        f"Open the live browser: {link}",
        "Reply here when you're done, or tell me to stop.",
    ]
    assert completed["chat_ask"] == []


async def test_a_web_runs_handoff_mints_no_link(monkeypatch: pytest.MonkeyPatch) -> None:
    minted = _mint_links(monkeypatch)
    h = _install(monkeypatch, run_body=_ask_once)

    await _run(h, _request())

    assert minted == []
    assert [c["live_view_url"] for c in h.cards if c["kind"] == "handoff"] == [None, None]


async def test_the_session_the_run_opened_is_logged_onto_the_wide_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every browser-host line for this job is read back by its session id; unlogged, a failing run cannot be traced to a session at all."""
    h = _install(monkeypatch)
    fake_log = MagicMock()
    monkeypatch.setattr(jr, "log", fake_log)

    await _run(h, _bot_request(task="x"))

    logged = [call.kwargs["browser"] for call in fake_log.set.call_args_list]
    assert {"session_id": "sess-1"} in logged


async def test_the_record_names_the_domain_of_the_page_a_handoff_was_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unattended run naming any shopify.com host is later held back on it, start page or not."""

    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(HandoffRequest(reason="Solve the check"))
        return _result(BrowserSessionStatus.FAILED, False, "blocked")

    h = _install(monkeypatch, run_body=body)
    monkeypatch.setattr(
        host_client,
        "get_session",
        AsyncMock(return_value=MagicMock(url="https://accounts.shopify.com/lookup")),
    )

    await _run(h, _request(task="x"))

    assert h.record_calls[0]["record"].handoff_domain == "shopify.com"


async def test_a_handoff_whose_page_cannot_be_read_is_held_on_the_site_the_run_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(HandoffRequest(reason="Solve the check"))
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    h.session.start_domain = "admin.shopify.com"
    monkeypatch.setattr(
        host_client, "get_session", AsyncMock(side_effect=BrowserUnavailableError("503"))
    )

    await _run(h, _request(task="x"))

    assert [c["status"] for c in h.cards if c["kind"] == "handoff"][0] == "pending"
    assert h.record_calls[0]["record"].handoff_domain == "shopify.com"


async def test_a_later_handoff_on_an_unknown_page_keeps_the_domain_an_earlier_one_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(HandoffRequest(reason="Solve the check"))
        await h.request_handoff(HandoffRequest(reason="Solve it again"))
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    h.session.start_domain = None
    monkeypatch.setattr(
        host_client,
        "get_session",
        AsyncMock(
            side_effect=[
                MagicMock(url="https://accounts.shopify.com/lookup"),
                BrowserUnavailableError("503"),
            ]
        ),
    )

    await _run(h, _request(task="x"))

    assert h.record_calls[0]["record"].handoff_domain == "shopify.com"


async def test_a_completed_login_takeover_marks_the_session_worth_saving(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: only a real sign-in makes this run's cookies a saved login."""

    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(
            HandoffRequest(category=SensitiveCategory.CREDENTIALS, reason="log in")
        )
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    h.session.host_url = PRIMARY_HOST
    get_session = AsyncMock(
        side_effect=[
            MagicMock(url="https://site.example/login"),
            MagicMock(url="https://site.example/account"),
        ]
    )
    monkeypatch.setattr(host_client, "get_session", get_session)

    await _run(h, _request(task="x"))

    assert get_session.await_args_list == [call("sess-1", PRIMARY_HOST)] * 2
    h.session.forget_login.assert_called_once_with("https://site.example/login")
    # Saved under the site signed in to, which a run with no start URL has no other way to know.
    h.session.mark_authenticated.assert_called_once_with("https://site.example/account")


@pytest.mark.parametrize(
    ("host_says", "ends"),
    [
        (
            BrowserSessionGone("gone"),
            HandoffOutcome(status=HandoffStatus.FAILED, cause=EngineFailure.SESSION_GONE),
        ),
        (BrowserUnavailableError("503"), HandoffOutcome(status=HandoffStatus.COMPLETED)),
    ],
)
async def test_a_sign_in_whose_page_cannot_be_read_still_settles_its_card_and_saves_nothing(
    monkeypatch: pytest.MonkeyPatch, host_says: Exception, ends: HandoffOutcome
) -> None:
    """The user did their part: a browser the host lost ends the run lost, an unreadable one goes on unsaved."""
    outcomes: list[HandoffOutcome] = []

    async def body(h: Harness) -> BrowserResultSnapshot:
        outcomes.append(
            await h.request_handoff(
                HandoffRequest(category=SensitiveCategory.CREDENTIALS, reason="log in")
            )
        )
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    get_session = AsyncMock(side_effect=[MagicMock(url="https://site.example/login"), host_says])
    monkeypatch.setattr(host_client, "get_session", get_session)
    fake_log = MagicMock()
    monkeypatch.setattr(jr, "log", fake_log)

    await _run(h, _request(task="x"))

    assert outcomes == [ends]
    unread = [
        warning
        for warning in fake_log.warning.call_args_list
        if warning.kwargs.get("browser", {}).get("operation") == "mark_signed_in"
    ]
    if ends.status is HandoffStatus.COMPLETED:
        # The run goes on unsaved, and the wide event says why.
        [warning] = unread
        assert warning.args == (
            f"{LogTag.BROWSER} Could not read where the user signed in; their login is not saved",
        )
        assert warning.kwargs == {
            "error_type": "BrowserUnavailableError",
            "browser": {"session_id": "sess-1", "operation": "mark_signed_in"},
        }
    else:
        assert unread == []
    handoff_cards = [card for card in h.cards if card["kind"] == "handoff"]
    assert [card["status"] for card in handoff_cards] == ["pending", ends.status.value]
    h.session.mark_authenticated.assert_not_called()
    assert h.session.gone.is_set() is (ends.status is HandoffStatus.FAILED)


async def test_a_sign_in_asked_for_in_a_browser_already_lost_never_reaches_the_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcomes: list[HandoffOutcome] = []

    async def body(h: Harness) -> BrowserResultSnapshot:
        outcomes.append(
            await h.request_handoff(
                HandoffRequest(category=SensitiveCategory.CREDENTIALS, reason="log in")
            )
        )
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    monkeypatch.setattr(
        host_client, "get_session", AsyncMock(side_effect=BrowserSessionGone("gone"))
    )

    await _run(h, _request(task="x"))

    assert outcomes == [
        HandoffOutcome(status=HandoffStatus.FAILED, cause=EngineFailure.SESSION_GONE)
    ]
    assert (h.handoffs_created, [c for c in h.cards if c["kind"] == "handoff"]) == ([], [])
    assert h.session.gone.is_set()


@pytest.mark.parametrize(
    ("category", "status"),
    [
        (SensitiveCategory.PAYMENT, HandoffStatus.COMPLETED),
        (SensitiveCategory.CREDENTIALS, HandoffStatus.CANCELLED),
    ],
)
async def test_a_handoff_that_is_no_sign_in_leaves_the_session_unmarked(
    monkeypatch: pytest.MonkeyPatch, category: SensitiveCategory, status: HandoffStatus
) -> None:
    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(HandoffRequest(category=category, reason="confirm"))
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body, handoff_outcome=HandoffOutcome(status=status))

    await _run(h, _request(task="x"))

    h.session.mark_authenticated.assert_not_called()


# ---------------------------------------------------------------------------
# persist_run_outcome — analytics attribution
# ---------------------------------------------------------------------------


async def test_finished_run_is_captured_against_the_user_who_ran_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A graph-background run has no request context, so the id has to be passed explicitly -- otherwise the event lands on an anonymous profile and never shows up in that user's funnel."""
    captured: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        jr,
        "capture",
        lambda user_id, event: captured.append((user_id, event)),
    )
    h = _install(monkeypatch, result=_result(BrowserSessionStatus.COMPLETED, True, "done", steps=3))

    await _run(h, _request(task="x"))

    (user_id, event) = captured[0]
    assert len(captured) == 1
    assert user_id == UserId(USER_ID)
    assert isinstance(event, BrowserTaskFinished)
    assert event.status == "completed"
    assert event.success is True
    assert event.steps == 3
    assert event.engine_fallback is False


async def test_a_run_finished_on_the_fallback_engine_is_recorded_against_that_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The history row names the session the run ended on, and the event says the fallback recovered it."""
    captured = _capture(monkeypatch)
    fallback = MagicMock(session_id="sess-fallback")

    async def body(h: Harness) -> BrowserResultSnapshot:
        h.runner.session = fallback
        h.runner.used_fallback = True
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)

    await _run(h, _request(task="x"))

    assert h.record_calls[0]["record"].session_id == "sess-fallback"
    assert captured[0][1].engine_fallback is True


def _capture(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    captured: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        jr,
        "capture",
        lambda user_id, event: captured.append((user_id, event)),
    )
    return captured


async def test_anonymous_run_is_not_captured_at_all(monkeypatch: pytest.MonkeyPatch) -> None:
    """No user id means no profile to attribute to -- capturing anyway would invent an anonymous person per background run and inflate the funnel."""
    captured = _capture(monkeypatch)
    h = _install(monkeypatch)

    await _run(h, _request(user_id=""))

    assert captured == []


async def test_capture_source_falls_back_to_web_when_the_run_has_no_category(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = _capture(monkeypatch)
    h = _install(monkeypatch)

    await _run(h, _request(source_category=None))

    assert captured[0][1].source == "web"


async def test_capture_source_is_the_surface_the_run_came_from(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = _capture(monkeypatch)
    h = _install(monkeypatch)

    await _run(h, _bot_request(task="x"))

    assert captured[0][1].source == "bot"


# ---------------------------------------------------------------------------
# BrowserThreadMirror — the "Browser" group in the chat tool thread
# ---------------------------------------------------------------------------


def _mirror() -> tuple[jr.BrowserThreadMirror, list[dict[str, Any]]]:
    writes: list[dict[str, Any]] = []

    async def publish(payload: dict[str, Any]) -> None:
        writes.append(payload)

    return jr.BrowserThreadMirror(publish, "call-1"), writes


def _session_snapshot(session_id: str | None = "sess-1") -> BrowserSessionSnapshot:
    return BrowserSessionSnapshot(
        task="x", status=BrowserSessionStatus.RUNNING, session_id=session_id
    )


async def test_mirror_opens_one_group_keyed_by_the_tool_call_across_engines() -> None:
    """The runner re-emits the session card, on the fallback engine with a new session; a second subagent_start would render a duplicate Browser row."""
    mirror, writes = _mirror()

    await mirror.mirror(_session_snapshot())
    await mirror.mirror(_session_snapshot(session_id="sess-2"))

    starts = [w["subagent_start"] for w in writes if "subagent_start" in w]
    assert [s["subagent_id"] for s in starts] == ["browser:call-1"]


async def test_mirror_numbers_each_action_within_its_step() -> None:
    """Rows are keyed {group}:{step}:{position}, which is what a later output frame matches on -- two actions in one step must not collide."""
    mirror, writes = _mirror()

    await mirror.mirror(_session_snapshot())
    await mirror.mirror(
        BrowserStepSnapshot(
            index=4,
            goal="fill it in",
            actions=[
                BrowserAction(name="click", inputs={"index": 1}),
                BrowserAction(name="input_text", inputs={"index": 2}),
            ],
        )
    )

    rows = [w["tool_data"] for w in writes if "tool_data" in w]
    assert [r["data"]["tool_call_id"] for r in rows] == ["browser:call-1:4:0", "browser:call-1:4:1"]
    # The tag is what nests each row under the run's Browser group; untagged, the
    # actions render as loose top-level rows in the thread.
    assert [r["subagent_id"] for r in rows] == ["browser:call-1", "browser:call-1"]


async def test_mirror_tags_each_action_output_with_the_group_it_belongs_to() -> None:
    """Without the subagent id the output frame renders outside the Browser group, detached from the row it describes."""

    mirror, writes = _mirror()

    await mirror.mirror(_session_snapshot())
    await mirror.mirror(
        BrowserStepSnapshot(index=1, goal="g", actions=[BrowserAction(name="click", inputs={})])
    )
    await mirror.results(1, [BrowserActionOutput(position=0, output="ok")])

    (output,) = [w["tool_output"] for w in writes if "tool_output" in w]
    assert output == {
        "tool_call_id": "browser:call-1:1:0",
        "output": "ok",
        "subagent_id": "browser:call-1",
        "exit_code": None,
        "failed": False,
    }


async def test_mirror_closes_the_group_only_once() -> None:
    """The result card can be re-emitted; a second subagent_end would close a group that no longer exists and collapse the wrong row."""
    mirror, writes = _mirror()

    await mirror.mirror(_session_snapshot())
    final = _result(BrowserSessionStatus.COMPLETED, True, "done")
    await mirror.mirror(final)
    await mirror.mirror(final)

    assert len([w for w in writes if "subagent_end" in w]) == 1


async def test_mirror_result_without_an_open_group_closes_nothing() -> None:
    mirror, writes = _mirror()

    await mirror.mirror(_result(BrowserSessionStatus.FAILED, False, "never started"))

    assert writes == []


# ---------------------------------------------------------------------------
# the job's own feed — what a relay in another process replays
# ---------------------------------------------------------------------------


async def test_an_already_normalized_mirror_frame_is_published_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Normalizing twice would nest the entry inside itself; the mirror already emits the wire shape."""

    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.emit(
            BrowserSessionSnapshot(task="x", status=BrowserSessionStatus.RUNNING, session_id="s1")
        )
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    _install(monkeypatch, run_body=body)
    published: list[dict[str, Any]] = []

    feeds: set[str] = set()

    async def _publish(job_id: str, payload: dict[str, Any]) -> None:
        feeds.add(job_id)
        published.append(payload)

    monkeypatch.setattr(jr, "publish_job_event", _publish)
    monkeypatch.setattr(jr, "publish_frame_to_job", _REAL_PUBLISH_FRAME)

    await jr.execute_browser_job(_request(task="x"))

    assert feeds == {"job-1"}

    (start,) = [p["subagent_start"] for p in published if "subagent_start" in p]
    assert start["subagent_id"] == "browser:call-1"


# ---------------------------------------------------------------------------
# the job's durable state and its cancel flag
# ---------------------------------------------------------------------------


async def test_the_job_ends_on_its_ending_record_carrying_its_result_then_closes_its_feed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A follower stops on the feed's end and then reads the ending, so the ending is written first."""
    h = _install(monkeypatch)
    monkeypatch.setattr(jr, "time", lambda: 1234.0)

    result = await jr.execute_browser_job(_request(task="book a table"))

    assert [state.status for state in h.states] == [BrowserJobStatus.RUNNING]
    # When it started is what lets a reaper end the group a dead worker opened.
    assert h.states[0].running_since == 1234.0
    ending = await done_state("job-1")
    assert isinstance(ending, BrowserJobFinished)
    assert ending.result == result
    assert h.feed_signals == [JOB_TERMINAL_FRAME]


async def test_a_job_stopped_while_it_queued_ends_stopped_without_opening_a_browser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stop never asks ARQ to drop a queued job, which would end it with no card at all: the job reads its flag first."""
    h = _install(monkeypatch, job_cancelled=True)

    result = await jr.execute_browser_job(_request(task="x"))

    assert result.status is BrowserSessionStatus.CANCELLED
    assert h.session_kwargs == {}
    # Never running: its ending was all it wrote.
    assert h.states == []
    assert await done_state("job-1") is not None
    assert set(h.job_cancel_checks) == {"job-1"}


def test_a_failed_run_forbids_an_answer_from_memory() -> None:
    """A failed run once resurfaced an earlier run's wrong figure as a reference answer."""
    out = teller.agent_result_message(_result(BrowserSessionStatus.FAILED, False, "blocked"))

    assert "from memory" in out


# ---------------------------------------------------------------------------
# agent_result_message — the stopped run and the changed request, verbatim
# ---------------------------------------------------------------------------


def _stopped_message() -> str:
    return (
        "BROWSER TASK WAS STOPPED before it finished. It did NOT complete, so there is no "
        "result and you must not claim one. It was stopped either because the user asked, "
        "or because the request that started it ended early; never say the user stopped it "
        "unless the conversation shows they did.\n\n"
        "Briefly say the browser task was stopped and ask if they'd like you to try again "
        f"or do something else. {ONLY_THE_SUMMARY} {NO_META}"
    )


def test_a_stopped_run_the_user_redirected_is_told_both_verbatim() -> None:
    result = _result(BrowserSessionStatus.CANCELLED, False, "half done")
    result.user_notes = ["skip the login", "just read the headline"]
    result.redirects = list(result.user_notes)

    out = teller.agent_result_message(result)

    assert out == (
        BROWSER_RESULT_REPLACED_REQUEST.format(
            notes='"skip the login", then "just read the headline"'
        )
        + "\n\n"
        + _stopped_message()
    )


# ---------------------------------------------------------------------------
# execute_browser_job — the seams the runner is handed reach this job and user
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "reply_to"), [(None, "conv-9"), (ConversationSource.TELEGRAM, f"telegram:{USER_ID}")]
)
async def test_a_handoff_is_filed_for_this_user_and_conversation_and_waited_on_for_its_budget(
    monkeypatch: pytest.MonkeyPatch, source: ConversationSource | None, reply_to: str
) -> None:
    """A bot sends the ask to the requester's own chat whichever chat started the run, so the answer is read from there."""

    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(
            HandoffRequest(category=SensitiveCategory.CREDENTIALS, reason="log in")
        )
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    monkeypatch.setattr(settings, "BROWSER_USE_HANDOFF_TIMEOUT_SECONDS", 123)

    await _run(h, _request(conversation_id="conv-9", conversation_source=source))

    (created,) = h.handoffs_created
    handoff_id = created[0]
    # Filed under its own job: a stop said in reply reaches this job, not the newest at the address.
    assert created == (
        handoff_id,
        NewHandoff(
            job_id="job-1",
            user_id=USER_ID,
            conversation_id="conv-9",
            reason="log in",
            reply_to=reply_to,
        ),
    )
    assert h.handoffs_awaited == [(handoff_id, 123)]
    # Where a stop finds the wait it settles, for as long as it is waited on.
    assert h.waits == [("job-1", handoff_id)]
    assert h.waits_cleared == ["job-1"]


async def test_a_stop_that_landed_before_the_handoff_was_waited_on_still_settles_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stop found no wait to settle yet: the run must not go on asking the user to finish the step."""
    stopped = False
    asked: set[str] = set()
    cancelled: list[str] = []

    async def _stop_requested(job_id: str) -> bool:
        asked.add(job_id)
        return stopped

    async def _cancel(handoff_id: str) -> HandoffStatus:
        cancelled.append(handoff_id)
        return HandoffStatus.CANCELLED

    async def body(h: Harness) -> BrowserResultSnapshot:
        nonlocal stopped
        stopped = True
        await h.request_handoff(HandoffRequest(reason="log in"))
        return _result(BrowserSessionStatus.CANCELLED, False, "stopped")

    h = _install(monkeypatch, run_body=body)
    monkeypatch.setattr(jr, "job_cancel_requested", _stop_requested)
    monkeypatch.setattr(jr, "cancel_handoff", _cancel)

    await _run(h, _request())

    assert cancelled == [h.handoffs_created[0][0]]
    assert asked == {"job-1"}


async def test_a_run_cut_off_while_the_user_was_asked_withdraws_the_ask(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The card and the record must not go on asking the user to finish a step nobody waits for."""
    cancelled: list[str] = []

    async def _cut_off(*args: Any) -> HandoffOutcome:
        raise asyncio.CancelledError

    async def _cancel(handoff_id: str) -> HandoffStatus:
        cancelled.append(handoff_id)
        return HandoffStatus.CANCELLED

    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(HandoffRequest(category=SensitiveCategory.PAYMENT, reason="pay"))
        return _result(BrowserSessionStatus.COMPLETED, True, "unreachable")

    h = _install(monkeypatch, run_body=body)
    monkeypatch.setattr(jr, "await_handoff", _cut_off)
    monkeypatch.setattr(jr, "cancel_handoff", _cancel)

    with pytest.raises(asyncio.CancelledError):
        await jr.execute_browser_job(_request())

    handoff_id = h.handoffs_created[0][0]
    assert cancelled == [handoff_id]
    assert [
        (c["handoff_id"], c["status"], c["category"], c["reason"], c["session_id"])
        for c in h.cards
        if c["kind"] == "handoff"
    ] == [
        (handoff_id, "pending", "payment", "pay", "sess-1"),
        (handoff_id, "cancelled", "payment", "pay", "sess-1"),
    ]


async def test_a_handoff_card_points_the_user_at_the_paused_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(
            HandoffRequest(category=SensitiveCategory.PAYMENT, reason="confirm the order")
        )
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)

    await _run(h, _request())

    handoff_cards = [c for c in h.cards if c["kind"] == "handoff"]
    assert [(c["status"], c["category"], c["reason"], c["session_id"]) for c in handoff_cards] == [
        ("pending", "payment", "confirm the order", "sess-1"),
        ("completed", "payment", "confirm the order", "sess-1"),
    ]


@pytest.mark.parametrize(
    ("category", "persist_logins", "saves_login"),
    [
        (SensitiveCategory.CREDENTIALS, True, True),
        (SensitiveCategory.CREDENTIALS, False, False),
        (SensitiveCategory.PAYMENT, True, False),
    ],
    ids=["sign-in-kept", "sign-in-with-persistence-off", "payment"],
)
async def test_a_handoff_card_promises_a_saved_login_only_when_one_will_be_kept(
    monkeypatch: pytest.MonkeyPatch,
    category: SensitiveCategory,
    persist_logins: bool,
    saves_login: bool,
) -> None:
    async def body(h: Harness) -> BrowserResultSnapshot:
        await h.request_handoff(HandoffRequest(category=category, reason="sign in"))
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    monkeypatch.setattr(settings, "BROWSER_PERSIST_LOGINS", persist_logins)

    await _run(h, _request())

    assert [c["saves_login"] for c in h.cards if c["kind"] == "handoff"] == [saves_login] * 2


async def test_a_stall_note_is_shown_on_the_runs_session_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = BrowserSessionSnapshot(task="x", status=BrowserSessionStatus.RUNNING, session_id="s1")

    async def body(h: Harness) -> BrowserResultSnapshot:
        assert h.callbacks.note is not None
        await h.callbacks.note("Too early to show.")
        await h.emit(session)
        await h.callbacks.note("Still loading the page.")
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)

    await _run(h, _bot_request())

    sessions = [c for c in h.cards if c["kind"] == "session"]
    assert [(c["session_id"], c["detail"]) for c in sessions] == [
        ("s1", None),
        ("s1", "Still loading the page."),
    ]


async def test_an_obscura_runs_fallback_session_opens_on_the_chrome_host_for_this_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    carried = MagicMock(name="carried_state")
    opened: list[object] = []

    async def body(h: Harness) -> BrowserResultSnapshot:
        assert h.callbacks.open_fallback_session is not None
        opened.append(await h.callbacks.open_fallback_session("https://page", carried))
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)

    async def _obscura_on(flag: object, user_id: str | None, default: bool | None = None) -> bool:
        return True

    monkeypatch.setattr(jr, "is_enabled", _obscura_on)
    monkeypatch.setattr(settings, "BROWSER_FALLBACK_HOST_URL", "http://fallback:8930")
    h.session.engine = BrowserEngine.OBSCURA

    await _run(h, _request(user_id=OTHER_USER_ID))

    assert opened == [h.session]
    assert h.session_kwargs == {
        "user_id": OTHER_USER_ID,
        "host_url": "http://fallback:8930",
        "start_url": "https://page",
        "carried": carried,
    }


async def test_a_run_with_no_fallback_host_is_given_no_way_to_move(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch)

    await _run(h, _request())

    assert h.callbacks.open_fallback_session is None


# ---------------------------------------------------------------------------
# execute_browser_job — timings and the endings that leave a session behind
# ---------------------------------------------------------------------------


async def test_the_run_time_reaches_the_event_and_the_analytics_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [100.0]
    captured = _capture(monkeypatch)

    async def body(h: Harness) -> BrowserResultSnapshot:
        now[0] += 2.5
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)
    monkeypatch.setattr(jr, "perf_counter", lambda: now[0])
    # The card's group is timed on the wall clock, which a reaper in another process shares.
    monkeypatch.setattr(jr, "time", lambda: now[0])

    event = await _run_event(h, _request())

    assert event["browser"]["run_ms"] == 2500
    assert captured[0][1].duration_ms == 2500


def _replay_links(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    linked: list[str] = []

    async def _create_replay_link(session_id: str, shots: list[str]) -> str:
        linked.append(session_id)
        return "https://gaia.test/replays/abc"

    monkeypatch.setattr(jr, "create_replay_link", _create_replay_link)
    return linked


@pytest.mark.parametrize(
    "error",
    [BrowserConcurrencyLimit("Fallback host is full."), BrowserUnavailableError("host lost")],
)
async def test_a_host_failure_after_the_session_opened_still_links_its_recap(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    async def body(h: Harness) -> BrowserResultSnapshot:
        raise error

    h = _install(monkeypatch, run_body=body)
    linked = _replay_links(monkeypatch)

    await _run(h, _request())

    assert linked == ["sess-1"]
    assert h.cards[-1]["replay_url"] == "https://gaia.test/replays/abc"


async def test_a_stopped_run_links_its_recap_and_says_it_was_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def body(h: Harness) -> BrowserResultSnapshot:
        raise asyncio.CancelledError

    h = _install(monkeypatch, run_body=body)
    linked = _replay_links(monkeypatch)

    async with captured_wide_event() as event:
        with pytest.raises(asyncio.CancelledError):
            await jr.execute_browser_job(_request())

    assert linked == ["sess-1"]
    assert h.cards[-1]["replay_url"] == "https://gaia.test/replays/abc"
    assert event["reason"] == BrowserRunFailure.CANCELLED


async def test_a_full_host_is_a_warning_carrying_its_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch, session_error=BrowserConcurrencyLimit("Too many browser tasks."))

    event = await _run_event(h, _request())

    (warning,) = event["warnings"]
    assert warning["msg"]
    assert warning["error"] == "Too many browser tasks."


# ---------------------------------------------------------------------------
# BrowserThreadMirror — the group's own row
# ---------------------------------------------------------------------------


async def test_mirror_opens_a_spawned_browser_group_in_the_browser_category() -> None:
    mirror, writes = _mirror()

    await mirror.mirror(_session_snapshot())

    (start,) = [w["subagent_start"] for w in writes]
    assert (start["subagent_name"], start["agent_type"], start["tool_category"]) == (
        "Browser",
        "spawned",
        BROWSER_TOOL_CATEGORY,
    )


async def test_a_group_a_dead_worker_opened_is_closed_by_whoever_ends_its_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reaper ends a job in another process: the row the run opened must not spin forever."""
    monkeypatch.setattr(jr, "time", lambda: 80.0)
    mirror, writes = _mirror()

    mirror.reopen(started_at=50.0)
    await mirror.mirror(_result(BrowserSessionStatus.FAILED, False, "lost"))

    assert [w for w in writes if "subagent_start" in w] == []
    (end,) = [w["subagent_end"] for w in writes if "subagent_end" in w]
    assert (end["subagent_id"], end["duration_ms"]) == ("browser:call-1", 30000)


async def test_mirror_closes_the_group_with_how_long_the_run_took(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [50.0]
    monkeypatch.setattr(jr, "time", lambda: now[0])
    mirror, writes = _mirror()

    await mirror.mirror(_session_snapshot())
    now[0] += 2.5
    await mirror.mirror(_result(BrowserSessionStatus.COMPLETED, True, "done"))

    (end,) = [w["subagent_end"] for w in writes if "subagent_end" in w]
    assert end["duration_ms"] == 2500


# ---------------------------------------------------------------------------
# execute_browser_job — the engine, the hosts and the run's own inputs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("chrome_host", "engine", "hosts"),
    [
        ("http://chrome:8930", BrowserEngine.OBSCURA, (PRIMARY_HOST, "http://chrome:8930")),
        ("http://chrome:8930", BrowserEngine.CHROMIUM, ("http://chrome:8930", None)),
        (None, BrowserEngine.OBSCURA, (PRIMARY_HOST, None)),
        (None, BrowserEngine.CHROMIUM, (PRIMARY_HOST, None)),
    ],
)
def test_a_run_opens_on_its_engines_host_with_the_chrome_host_behind_obscura(
    monkeypatch: pytest.MonkeyPatch,
    chrome_host: str | None,
    engine: BrowserEngine,
    hosts: tuple[str, str | None],
) -> None:
    monkeypatch.setattr(settings, "BROWSER_HOST_URL", PRIMARY_HOST)
    monkeypatch.setattr(settings, "BROWSER_FALLBACK_HOST_URL", chrome_host)

    assert jr.hosts_for(engine) == hosts


async def test_a_chrome_run_the_host_put_on_obscura_fails_saying_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch)
    h.session.engine = BrowserEngine.OBSCURA

    event = await _run_event(h, _request())

    assert h.cards == [_failed_card(BROWSER_NO_CHROME_HOST)]
    assert event["reason"] == BrowserRunFailure.HOST_UNAVAILABLE
    assert h.runner_kwargs == {}


async def test_an_obscura_run_the_host_put_on_chrome_has_nowhere_to_move(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch)

    async def _obscura_on(flag: object, user_id: str | None, default: bool | None = None) -> bool:
        return True

    monkeypatch.setattr(jr, "is_enabled", _obscura_on)
    monkeypatch.setattr(settings, "BROWSER_FALLBACK_HOST_URL", "http://chrome:8930")

    event = await _run_event(h, _request())

    assert h.callbacks.open_fallback_session is None
    assert event["browser"]["engine"] == "chromium"


@pytest.mark.parametrize(("opted_in", "engine"), [(True, "obscura"), (False, "chromium")])
async def test_the_engine_is_the_users_own_obscura_choice(
    monkeypatch: pytest.MonkeyPatch, opted_in: bool, engine: str
) -> None:
    h = _install(monkeypatch)
    asked: list[tuple[object, str | None]] = []

    async def _is_enabled(flag: object, user_id: str | None, default: bool | None = None) -> bool:
        asked.append((flag, user_id))
        return opted_in and flag is FeatureFlag.BROWSER_OBSCURA

    monkeypatch.setattr(jr, "is_enabled", _is_enabled)
    monkeypatch.setattr(settings, "BROWSER_FALLBACK_HOST_URL", "http://chrome:8930")
    h.session.engine = BrowserEngine(engine)

    event = await _run_event(h, _request(user_id=OTHER_USER_ID))

    assert (FeatureFlag.BROWSER_OBSCURA, OTHER_USER_ID) in asked
    assert h.session_kwargs["host_url"] == (PRIMARY_HOST if opted_in else "http://chrome:8930")
    # The engine the run is on is what the host reported for its session.
    assert event["browser"]["engine"] == engine


@pytest.mark.parametrize("opted_in", [True, False])
async def test_jev_operates_the_run_only_by_the_users_own_choice(
    monkeypatch: pytest.MonkeyPatch, opted_in: bool
) -> None:
    h = _install(monkeypatch)
    asked: list[tuple[object, str | None]] = []

    async def _is_enabled(flag: object, user_id: str | None, default: bool | None = None) -> bool:
        asked.append((flag, user_id))
        return opted_in and flag is FeatureFlag.BROWSER_JEV

    monkeypatch.setattr(jr, "is_enabled", _is_enabled)

    event = await _run_event(h, _request(user_id=OTHER_USER_ID))

    assert (FeatureFlag.BROWSER_JEV, OTHER_USER_ID) in asked
    assert h.runner_kwargs["config"].jev is opted_in
    # Jev's own choice, not the engine's: Obscura stays off.
    assert h.session_kwargs["host_url"] == PRIMARY_HOST
    assert event["browser"]["jev"] is opted_in


async def test_a_credential_is_typed_only_on_the_site_named_for_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = _install(monkeypatch)

    await _run(
        h,
        _request(
            task="log in with <secret>password</secret>, then open https://mail.test/inbox",
            start_url="https://mail.test/login",
            secrets={"password": {"value": "hunter2", "site": "shop.test"}},
        ),
    )

    secrets: RunSecrets = h.runner_kwargs["secrets"]
    placeholder = "<secret>password</secret>"
    assert secrets.value_for(placeholder, "https://shop.test/login") == "hunter2"
    # Neither the start page nor a page the task names opens it.
    with pytest.raises(SecretWithheld):
        secrets.value_for(placeholder, "https://mail.test/login")


async def test_the_run_hears_this_jobs_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[str, str]] = []

    async def _waiting(job_id: str) -> bool:
        asked.append(("waiting", job_id))
        return True

    async def _take(job_id: str) -> list[str]:
        asked.append(("take", job_id))
        return ["use the blue one"]

    monkeypatch.setattr(jr, "job_messages_waiting", _waiting)
    monkeypatch.setattr(jr, "take_job_messages", _take)
    h = _install(monkeypatch)
    await _run(h, _request(job_id="job-9"))

    assert await h.callbacks.user_waiting() is True
    assert await h.callbacks.take_user_messages() == ["use the blue one"]
    assert asked == [("waiting", "job-9"), ("take", "job-9")]


async def test_the_actions_a_run_executed_reach_the_event_the_capture_and_the_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = _capture(monkeypatch)

    async def body(h: Harness) -> BrowserResultSnapshot:
        for n in range(3):
            h.runner.ledger.executed(
                ExecutedAction(component=CallComponent.JEV, description=f"CLICK {n}", duration_ms=1)
            )
        return _result(BrowserSessionStatus.COMPLETED, True, "done")

    h = _install(monkeypatch, run_body=body)

    event = await _run_event(h, _request())

    assert event["browser"]["actions"] == 3
    assert captured[0][1].actions == 3
    assert h.record_calls[0]["actions"] == 3


@pytest.mark.parametrize(
    ("recorded", "ended_on"),
    [
        (BrowserJobFinished, BrowserSessionStatus.COMPLETED),
        (BrowserJobStopped, BrowserSessionStatus.CANCELLED),
    ],
)
async def test_the_card_a_run_ends_on_is_its_ending_of_record(
    recorded: type[BrowserJobFinished] | type[BrowserJobStopped], ended_on: BrowserSessionStatus
) -> None:
    """A stop and the run's end race to one record: a run that lost ends on the stop's card, which told the user."""
    published: list[dict[str, object]] = []
    asked: list[BrowserResultSnapshot] = []

    async def _publish(frame: dict[str, object]) -> None:
        published.append(frame)

    async def _record(result: BrowserResultSnapshot) -> BrowserJobFinished | BrowserJobStopped:
        asked.append(result)
        return (
            BrowserJobFinished(result=result)
            if recorded is BrowserJobFinished
            else BrowserJobStopped()
        )

    emitter = jr.ProgressEmitter(
        _publish, jr.BrowserThreadMirror(_publish, "tc-1"), None, _record, None
    )
    answer = BrowserResultSnapshot(
        status=BrowserSessionStatus.COMPLETED, success=True, summary="Booked.", replay_url="r"
    )

    await emitter.emit(answer)

    finished = recorded is BrowserJobFinished
    assert asked == [answer]
    assert emitter.result is not None
    assert (emitter.result.status, emitter.result.replay_url) == (ended_on, "r")
    assert (emitter.result.summary == "Booked.") is finished
    assert emitter.result.success is finished


async def test_a_jobs_result_card_records_its_ending_with_the_result_to_tell() -> None:
    """A worker dying between the record and the end of its feed must still leave the result to tell."""
    request = _request(job_id="job-9")
    answer = BrowserResultSnapshot(
        status=BrowserSessionStatus.COMPLETED, success=True, summary="ok"
    )

    await jr._emitter_for(request, None).emit(answer)

    # The feed was never closed: the record alone gives every reader the result.
    assert await done_state("job-9") == BrowserJobFinished(result=answer)
