"""cancel_named_work: a Stop reaches exactly the work it covers."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import cast

import fakeredis.aioredis
import pytest

from app.agents.core.background import work_cancel
from app.agents.core.background.executor_channel import ExecutorInbox
from app.agents.core.background.executor_progress import progress_key
from app.agents.core.background.run_stop import stop_requested, stopped_by_user
from app.agents.core.background.running_registry import RunningSubagents
from app.agents.core.background.work_cancel import cancel_named_work, stop_idle_browser
from app.constants.agents import PLAYBOOK_REPLAY_STREAM_ID_PREFIX, AgentTag
from app.constants.browser import BrowserEnd
from app.constants.cache import EXECUTOR_BUSY_PREFIX, EXECUTOR_BUSY_TTL
from app.models.agent_models import RunningSubagent
from app.models.conversation_log_models import StopBy
from app.models.work_cancel_models import WorkCancelled
from app.services.browser import sinks
from app.services.browser.ending import Ending
from app.services.browser.names import browser_key
from app.services.browser.sinks import CardSink
from app.services.browser.store import save_record
from shared.py.conversation_wire import ToolDataEntry
from tests.helpers import captured_wide_event
from tests.unit.services.browser.conftest import record
from tests.work_cancel_fakes import (
    APPROVAL,
    EXECUTOR_STREAM,
    EXECUTOR_TASK,
    LEDGER_APPROVAL,
    SUBAGENT_STREAM,
    ApprovalSeams,
    approval_seams,
    claim_subagent,
    seed_live_work,
)

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("fake_redis")]

CONVERSATION = "conv-stop"
USER = "user-1"
LOCK = f"{EXECUTOR_STREAM}:{EXECUTOR_TASK}"


@pytest.fixture
def pending_approvals() -> Iterator[ApprovalSeams]:
    yield from approval_seams(pending=True)


@pytest.fixture
def no_approvals() -> Iterator[ApprovalSeams]:
    yield from approval_seams(pending=False)


APPROVALS = [APPROVAL, LEDGER_APPROVAL]


async def test_a_stops_cancel_reaches_the_named_run_its_queued_work_and_its_approvals(
    fake_redis: fakeredis.aioredis.FakeRedis,
    pending_approvals: ApprovalSeams,
) -> None:
    await seed_live_work(CONVERSATION)

    work = await cancel_named_work(
        CONVERSATION, USER, [EXECUTOR_TASK, "queued-task"], approval_ids=APPROVALS, by=StopBy.USER
    )

    assert work == WorkCancelled(
        executor_stopped=True,
        executor_task_id=EXECUTOR_TASK,
        pending_task_ids=["queued-task"],
        approval_ids=APPROVALS,
    )
    assert await stop_requested(EXECUTOR_STREAM)
    assert await fake_redis.get(f"{EXECUTOR_BUSY_PREFIX}{CONVERSATION}") is None
    # The subagent an earlier turn left running is not named.
    assert not await stop_requested(SUBAGENT_STREAM)
    pending_approvals.ledger.assert_awaited_once_with(CONVERSATION, USER, APPROVALS)


async def test_the_next_run_is_told_the_work_was_stopped_and_what_to_do_instead(
    no_approvals: ApprovalSeams,
) -> None:
    await seed_live_work(CONVERSATION)

    await cancel_named_work(
        CONVERSATION,
        USER,
        [EXECUTOR_TASK],
        approval_ids=[],
        redirect="do gmail instead",
        by=StopBy.USER,
    )

    entries = [(entry.tag, entry.text) for entry in await ExecutorInbox(CONVERSATION).read()]
    assert [tag for tag, _ in entries][-2:] == [
        AgentTag.EXECUTOR_INTERRUPTED,
        AgentTag.USER_INTERJECTION,
    ]
    assert entries[-1][1] == "do gmail instead"


async def test_a_decision_waiting_for_the_stopped_run_goes_with_it(
    no_approvals: ApprovalSeams,
) -> None:
    """Regression for the s11 stop scenario: the yes's ticket outlived the stop and a new run redid the form."""
    await seed_live_work(CONVERSATION)
    inbox = ExecutorInbox(CONVERSATION)
    await inbox.append("ticket", "APPROVAL_READY ap_1", continues=EXECUTOR_TASK)
    await inbox.append("other-ticket", "APPROVAL_READY ap_2", continues="another-task")

    work = await cancel_named_work(
        CONVERSATION, USER, [EXECUTOR_TASK], approval_ids=[], by=StopBy.USER
    )

    left = [
        entry.id for entry in await inbox.read() if entry.tag is not AgentTag.EXECUTOR_INTERRUPTED
    ]
    assert left == ["queued-task", "other-ticket"]
    assert work.pending_task_ids == []


async def test_approvals_close_even_when_no_run_holds_the_lock(
    pending_approvals: ApprovalSeams,
) -> None:
    """A parked approval outlives the busy lock; left pending, Approve revives the stopped work."""
    work = await cancel_named_work(
        CONVERSATION, USER, ["paused-task"], approval_ids=APPROVALS, by=StopBy.USER
    )

    assert work.approval_ids == APPROVALS
    pending_approvals.ledger.assert_awaited_once_with(CONVERSATION, USER, APPROVALS)


async def test_a_cancel_naming_no_approvals_touches_neither_store(
    fake_redis: fakeredis.aioredis.FakeRedis,
    pending_approvals: ApprovalSeams,
) -> None:
    work = await cancel_named_work(
        CONVERSATION, USER, ["gone-task"], approval_ids=[], by=StopBy.USER
    )

    assert work == WorkCancelled()
    assert not work.stopped_anything
    pending_approvals.ledger.assert_not_awaited()
    assert await ExecutorInbox(CONVERSATION).read() == []
    assert await fake_redis.keys("*") == []


async def test_the_stopped_runs_progress_is_dropped(
    fake_redis: fakeredis.aioredis.FakeRedis, no_approvals: ApprovalSeams
) -> None:
    await seed_live_work(CONVERSATION)
    await fake_redis.set(progress_key(CONVERSATION, LOCK), "{}")

    await cancel_named_work(CONVERSATION, USER, [EXECUTOR_TASK], approval_ids=[], by=StopBy.USER)

    assert await fake_redis.get(progress_key(CONVERSATION, LOCK)) is None


async def test_the_subagents_the_stopped_run_dispatched_are_counted_as_stopped(
    fake_redis: fakeredis.aioredis.FakeRedis, no_approvals: ApprovalSeams
) -> None:
    await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}{CONVERSATION}", LOCK, ex=EXECUTOR_BUSY_TTL)
    own = await claim_subagent(CONVERSATION, "own", dispatched_by=EXECUTOR_STREAM)

    work = await cancel_named_work(
        CONVERSATION, USER, [EXECUTOR_TASK], approval_ids=[], by=StopBy.USER
    )

    assert work.subagent_ids == ["own"]
    assert await stop_requested(own)


async def test_the_stop_is_recorded_on_the_wide_event(no_approvals: ApprovalSeams) -> None:
    await seed_live_work(CONVERSATION)

    async with captured_wide_event() as event:
        await cancel_named_work(
            CONVERSATION, USER, [EXECUTOR_TASK, "queued-task"], approval_ids=[], by=StopBy.USER
        )

    assert event["work_cancel"] == {
        "conversation_id": CONVERSATION,
        "executor_stopped": True,
        "pending": 1,
        "subagents": 0,
        "approvals": 0,
        "browser_closed": False,
    }


async def test_naming_only_queued_work_spares_the_run(pending_approvals: ApprovalSeams) -> None:
    await seed_live_work(CONVERSATION)

    work = await cancel_named_work(
        CONVERSATION, USER, ["queued-task"], approval_ids=[], by=StopBy.USER
    )

    assert work == WorkCancelled(executor_spared=True, pending_task_ids=["queued-task"])
    assert not await stop_requested(EXECUTOR_STREAM)
    pending_approvals.ledger.assert_not_awaited()


async def test_a_named_playbook_replay_is_told_to_stop(no_approvals: ApprovalSeams) -> None:
    replay = f"{PLAYBOOK_REPLAY_STREAM_ID_PREFIX}wf-1"

    work = await cancel_named_work(CONVERSATION, USER, [replay], approval_ids=[], by=StopBy.USER)

    assert work.replay_ids == [replay]
    assert await stop_requested(replay)


async def test_naming_detached_work_stops_its_subagent_job_and_replay(
    no_approvals: ApprovalSeams,
) -> None:
    await seed_live_work(CONVERSATION)
    child = await claim_subagent(CONVERSATION, "s2", dispatched_by=SUBAGENT_STREAM)
    replay = f"{PLAYBOOK_REPLAY_STREAM_ID_PREFIX}ex-1"

    work = await cancel_named_work(
        CONVERSATION, USER, [SUBAGENT_STREAM, replay], approval_ids=[], by=StopBy.USER
    )

    assert work == WorkCancelled(
        executor_spared=True,
        subagent_ids=["s1", "s2"],
        replay_ids=[replay],
    )
    assert await stop_requested(SUBAGENT_STREAM)
    assert await stop_requested(child)
    assert await stop_requested(replay)
    assert not await stop_requested(EXECUTOR_STREAM)


@pytest.mark.parametrize(
    ("by", "the_user"), [(StopBy.USER, True), (StopBy.GAIA, False), (None, False)]
)
async def test_the_running_run_learns_who_stopped_it(
    fake_redis: fakeredis.aioredis.FakeRedis,
    no_approvals: ApprovalSeams,
    by: StopBy | None,
    the_user: bool,
) -> None:
    """Its report names the user only when their own Stop ended it."""
    await seed_live_work(CONVERSATION)

    await cancel_named_work(CONVERSATION, USER, [EXECUTOR_TASK], approval_ids=[], by=by)

    assert await stop_requested(EXECUTOR_STREAM)
    assert await stopped_by_user(EXECUTOR_STREAM) is the_user


# --- the conversation's browser -----------------------------------------------------


@dataclass
class _Browser:
    """The browser's one release path, as a Stop reaches it: where each release's card went."""

    open: bool = True
    released: list[tuple[str, BrowserEnd, str]] = field(default_factory=list)
    ended_for: list[str] = field(default_factory=list)
    sinks_built_for: list[tuple[str, ...]] = field(default_factory=list)

    async def end(self, conversation_id: str, ending: Ending, show: CardSink) -> bool:
        self.ended_for.append(conversation_id)
        await show(cast(ToolDataEntry, {}), ending.summary)
        was_open, self.open = self.open, False
        return was_open

    def sink(self, where: str) -> CardSink:
        async def show(entry: ToolDataEntry, words: str) -> None:
            self.released.append((where, BrowserEnd.STOPPED, words))

        return show


@pytest.fixture
def browser(monkeypatch: pytest.MonkeyPatch) -> _Browser:
    fake = _Browser()
    monkeypatch.setattr(work_cancel, "end_browser", fake.end)

    def work_sink(cid: str, task: str) -> CardSink:
        fake.sinks_built_for.append((cid, task))
        return fake.sink(f"work:{task}")

    def notice_sink(cid: str, user: str) -> CardSink:
        fake.sinks_built_for.append((cid, user))
        return fake.sink("notice")

    monkeypatch.setattr(sinks, "work_sink", work_sink)
    monkeypatch.setattr(sinks, "notice_sink", notice_sink)
    return fake


async def _browser_of(task_id: str | None) -> None:
    """Open the conversation's browser, last driven by task_id's run."""
    opened = record(user_id=USER)
    opened.task_id = task_id
    await save_record(CONVERSATION, opened)


async def test_stopping_the_running_executor_closes_its_browser_into_its_works_cards(
    browser: _Browser, no_approvals: ApprovalSeams
) -> None:
    """S10: a Stop cut the run but left its browser open, its card on Working."""
    await _browser_of(EXECUTOR_TASK)
    await seed_live_work(CONVERSATION)

    work = await cancel_named_work(
        CONVERSATION, USER, [EXECUTOR_TASK], approval_ids=[], by=StopBy.USER
    )

    assert work.browser_closed and work.stopped_anything
    assert [where for where, _, _ in browser.released] == [f"work:{EXECUTOR_TASK}"]
    assert browser.ended_for == [CONVERSATION]
    assert browser.sinks_built_for == [(CONVERSATION, EXECUTOR_TASK)]


async def test_stopping_work_that_waits_on_an_approval_closes_the_browser_waiting_with_it(
    browser: _Browser, pending_approvals: ApprovalSeams
) -> None:
    await _browser_of("paused-task")
    work = await cancel_named_work(
        CONVERSATION, USER, ["paused-task"], approval_ids=APPROVALS, by=StopBy.USER
    )

    assert work.browser_closed
    assert [where for where, _, _ in browser.released] == ["notice"]
    assert browser.ended_for == [CONVERSATION]
    assert browser.sinks_built_for == [(CONVERSATION, USER)]


async def test_a_cancel_with_no_run_and_no_approval_has_no_browser_to_close(
    browser: _Browser, no_approvals: ApprovalSeams
) -> None:
    work = await cancel_named_work(
        CONVERSATION, USER, ["queued-task"], approval_ids=[], by=StopBy.USER
    )

    assert not work.browser_closed
    assert browser.ended_for == []


async def test_a_cancel_sparing_the_run_does_not_close_the_browser_for_its_approvals(
    browser: _Browser, pending_approvals: ApprovalSeams
) -> None:
    await _browser_of(EXECUTOR_TASK)
    await seed_live_work(CONVERSATION)

    work = await cancel_named_work(
        CONVERSATION, USER, ["queued-task"], approval_ids=APPROVALS, by=StopBy.USER
    )

    assert not work.browser_closed
    assert browser.ended_for == []


async def test_a_cancel_sparing_the_running_executor_leaves_the_browser_it_drives(
    browser: _Browser, no_approvals: ApprovalSeams
) -> None:
    await _browser_of(EXECUTOR_TASK)
    await seed_live_work(CONVERSATION)

    work = await cancel_named_work(
        CONVERSATION, USER, ["queued-task"], approval_ids=[], by=StopBy.USER
    )

    assert not work.browser_closed
    assert browser.released == []


async def test_a_stop_covering_no_work_closes_the_browser_waiting_between_runs(
    browser: _Browser,
) -> None:
    """S10: with the executor ended on an ask, a Stop reached nothing and the browser waited on."""
    await _browser_of("finished-task")
    assert await stop_idle_browser(CONVERSATION, USER) == WorkCancelled(browser_closed=True)
    assert [where for where, _, _ in browser.released] == ["notice"]
    assert browser.ended_for == [CONVERSATION]
    assert browser.sinks_built_for == [(CONVERSATION, USER)]
    assert await stop_idle_browser(CONVERSATION, USER) == WorkCancelled()


async def test_a_stop_covering_no_work_leaves_a_running_executors_browser(
    browser: _Browser,
) -> None:
    await _browser_of(EXECUTOR_TASK)
    await seed_live_work(CONVERSATION)

    assert await stop_idle_browser(CONVERSATION, USER) == WorkCancelled()
    assert browser.released == []


async def test_cancelling_one_task_leaves_the_browser_another_task_drove(
    browser: _Browser, no_approvals: ApprovalSeams
) -> None:
    """B1: cancelling the running task closed the browser a different, waiting task had left."""
    await seed_live_work(CONVERSATION)
    await _browser_of("waiting-task")

    work = await cancel_named_work(CONVERSATION, USER, [EXECUTOR_TASK], approval_ids=[])

    assert work.executor_stopped and not work.browser_closed
    assert browser.ended_for == []


async def test_a_stop_covering_only_queued_work_closes_the_browser_waiting_between_runs(
    browser: _Browser, no_approvals: ApprovalSeams
) -> None:
    """B1: a Stop that covered queued inbox work cancelled it and left the waiting browser open."""
    await _browser_of("finished-task")

    work = await cancel_named_work(
        CONVERSATION, USER, ["queued-task"], approval_ids=[], by=StopBy.USER
    )

    assert work.browser_closed
    assert [where for where, _, _ in browser.released] == ["notice"]


async def test_the_stop_logs_whether_it_closed_the_browser(
    browser: _Browser, no_approvals: ApprovalSeams
) -> None:
    """B7: the work_cancel event said what a Stop stopped but not whether it closed the browser."""
    await seed_live_work(CONVERSATION)
    await _browser_of(EXECUTOR_TASK)

    async with captured_wide_event() as event:
        await cancel_named_work(
            CONVERSATION, USER, [EXECUTOR_TASK], approval_ids=[], by=StopBy.USER
        )

    assert event["work_cancel"]["browser_closed"] is True


async def test_a_full_stop_closes_every_browser_of_the_chat_a_running_run_does_not_drive(
    browser: _Browser, no_approvals: ApprovalSeams
) -> None:
    """Four forms were being filled: Stop closed one browser and left three open."""
    for name in ("Tally", "Luma"):
        await save_record(browser_key(CONVERSATION, name), record(f"s-{name}", USER))
    await _browser_of(None)

    assert (await stop_idle_browser(CONVERSATION, USER)).browser_closed

    assert sorted(browser.ended_for) == sorted(
        [CONVERSATION, browser_key(CONVERSATION, "Tally"), browser_key(CONVERSATION, "Luma")]
    )


def _filling(stream_id: str) -> RunningSubagent:
    return RunningSubagent(
        subagent_id=stream_id,
        subagent_thread_id=f"spawn_{stream_id}",
        integration_id="spawn",
        agent_name="spawn",
        task_summary="Fill a form",
        started_at="2026-12-31T18:00:00+00:00",
        stream_id=stream_id,
        dispatched_by=EXECUTOR_STREAM,
    )


async def test_stopping_one_subagent_closes_its_browser_into_its_own_work_and_spares_the_others(
    browser: _Browser, no_approvals: ApprovalSeams
) -> None:
    for stream_id in ("subagent_1", "subagent_2"):
        assert await RunningSubagents(CONVERSATION).claim(_filling(stream_id))
        saved = record(f"s-{stream_id}", USER)
        saved.task_id = stream_id
        await save_record(browser_key(CONVERSATION, stream_id), saved)

    await cancel_named_work(CONVERSATION, USER, task_ids=["subagent_2"], approval_ids=[])

    assert browser.ended_for == [browser_key(CONVERSATION, "subagent_2")]
    assert [where for where, _, _ in browser.released] == ["work:subagent_2"]


async def test_a_full_stop_passes_over_a_running_subagents_browser_to_the_ones_left_open(
    browser: _Browser, no_approvals: ApprovalSeams
) -> None:
    assert await RunningSubagents(CONVERSATION).claim(_filling("subagent_1"))
    await _browser_of("subagent_1")
    await save_record(browser_key(CONVERSATION, "Left"), record("s-left", USER))

    await stop_idle_browser(CONVERSATION, USER)

    assert browser.ended_for == [browser_key(CONVERSATION, "Left")]
