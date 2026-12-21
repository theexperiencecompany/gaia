"""work_log: background work's entries on the conversation log, and what each write hands back."""

from collections.abc import Sequence

import fakeredis.aioredis
import pytest

from app.agents.core.background.executor_queue import build_lock_value
from app.constants.cache import EXECUTOR_BUSY_PREFIX
from app.models.agent_config import StepTurnRef
from app.models.conversation_frame_models import EntryFrame
from app.models.conversation_log_models import (
    MadeInApp,
    StopBy,
    StopRequested,
    WorkFinished,
    WorkOutcome,
    WorkStarted,
)
from app.models.work_cancel_models import WorkCancelled
from app.services.conversation import work_log
from app.services.conversation.log import accept
from app.services.conversation.runtime import install_runtime_ports
from app.services.conversation.work_log import (
    Continuing,
    WorkReport,
    approvals_awaited_by,
    record_approval_requested,
    record_gaia_stop,
    record_user_stop,
    record_work_carried,
    record_work_finished,
    record_work_started,
    work_of_run,
)
from shared.py.conversation_wire import ImageData, ToolDataEntry
from tests.helpers import captured_wide_event
from tests.unit.services.conversation.log_helpers import asked, stop, user
from tests.unit.services.conversation.runtime_doubles import (
    CONVERSATION,
    USER,
    EffectCall,
    Runtime,
)


@pytest.fixture
def rt() -> Runtime:
    runtime = Runtime()
    install_runtime_ports(runtime.ports)
    return runtime


async def step_answering(rt: Runtime, *message_ids: str) -> StepTurnRef:
    """Log the messages and claim the step that answers them, as the comms run holds it."""
    for message_id in message_ids:
        await accept(rt.ports, CONVERSATION, USER, user(message_id))
    claim = await rt.log.claim(CONVERSATION, USER)
    assert claim is not None
    return {
        "epoch": claim.epoch,
        "batch_start": 1,
        "cause_through": len(message_ids),
        "answers": list(message_ids),
        "asked": True,
    }


async def stored_ids(rt: Runtime) -> list[str]:
    return [logged.entry.id for logged in await rt.entries()]


async def test_started_work_is_logged_with_the_step_it_answers_and_published(
    rt: Runtime,
) -> None:
    step = await step_answering(rt, "u1", "u2")
    rt.frames.published.clear()
    rt.frames.conversations.clear()
    assert await record_work_started(step, CONVERSATION, USER, "t1", handoff="call-1")
    expected = WorkStarted(
        id="work:t1", task_id="t1", cause_through=2, answers=("u1", "u2"), handoff="call-1"
    )
    stored = (await rt.entries())[-1]
    assert stored.entry == expected
    assert rt.frames.published[0] == EntryFrame(seq=stored.seq, at=stored.at, entry=expected)
    assert set(rt.frames.conversations) == {CONVERSATION}


async def test_work_handed_to_a_run_the_log_never_had_is_refused(rt: Runtime) -> None:
    step = await step_answering(rt, "u1")
    async with captured_wide_event() as event:
        assert not await record_work_started(step, CONVERSATION, USER, "t2", joins="unlogged-run")
    assert await stored_ids(rt) == ["u1"]
    assert event["warnings"] == [
        {
            "msg": "work not started: the conversation log refused its WorkStarted",
            "conversation_id": CONVERSATION,
            "task_id": "t2",
            "joins": "unlogged-run",
            "reason": "EntryRejected",
            "error_type": "EntryRejected",
            "error": "task_not_live",
        }
    ]


async def test_work_a_stop_refuses_never_dispatches_even_when_it_joins_a_run(
    rt: Runtime,
) -> None:
    step = await step_answering(rt, "u1")
    await accept(rt.ports, CONVERSATION, USER, stop("s1"))
    async with captured_wide_event() as event:
        assert not await record_work_started(step, CONVERSATION, USER, "t2", joins="t0")
    assert [w["reason"] for w in event["warnings"]] == ["EntryRejected"]


async def test_work_under_a_lost_claim_never_dispatches_even_when_it_joins_a_run(
    rt: Runtime,
) -> None:
    step = await step_answering(rt, "u1")
    step["epoch"] += 1
    async with captured_wide_event() as event:
        assert not await record_work_started(step, CONVERSATION, USER, "t2", joins="t0")
    assert [w["reason"] for w in event["warnings"]] == ["ClaimLost"]


async def test_finished_work_is_logged_with_its_report_under_the_users_conversation(
    rt: Runtime,
) -> None:
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    assert await record_work_carried(CONVERSATION, USER, "t1")
    shown: ToolDataEntry = {"tool_name": "weather", "data": {"city": "Pune"}}
    image = ImageData(url="https://img", prompt="a map")
    made = MadeInApp(
        tool="GMAIL_CREATE_EMAIL_DRAFT", arguments={"body": "hi"}, returned={"id": "r"}
    )
    report = WorkReport(
        text="done it",
        tool_data=[shown],
        made=[made],
        note="checked",
        nothing_for_user=True,
        image=image,
        awaits_decision=True,
    )
    await record_work_finished(
        CONVERSATION, USER, "t1", WorkOutcome.DONE, report, continued_by_decision=True
    )
    assert (await rt.entries())[-1].entry == WorkFinished(
        id="work:t1:finished",
        task_id="t1",
        outcome=WorkOutcome.DONE,
        report="done it",
        made=(made,),
        tool_data=(shown,),
        note="checked",
        nothing_for_user=True,
        image=image,
        continued_by_decision=True,
        awaits_decision=True,
    )


async def test_lost_work_is_logged_under_its_own_id_so_a_late_result_is_never_its_duplicate(
    rt: Runtime,
) -> None:
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    assert await record_work_carried(CONVERSATION, USER, "t1")
    await record_work_finished(CONVERSATION, USER, "t1", WorkOutcome.LOST, WorkReport(text=""))
    assert (await rt.entries())[-1].entry == WorkFinished(
        id="work:t1:lost", task_id="t1", outcome=WorkOutcome.LOST, report=""
    )


async def test_work_that_carries_on_ended_work_names_it_and_answers_nothing_new(
    rt: Runtime,
) -> None:
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    assert await record_work_carried(CONVERSATION, USER, "t2", Continuing("t1"))
    assert (await rt.entries())[-1].entry == WorkStarted(
        id="work:t2", task_id="t2", cause_through=1, cause_from=1, continues="t1"
    )


async def test_carried_work_with_no_cause_is_caused_by_everything_logged(rt: Runtime) -> None:
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    await accept(rt.ports, CONVERSATION, USER, user("u2"))
    assert await record_work_carried(CONVERSATION, USER, "t1", detached=True, exclusive=True)
    assert (await rt.entries())[-1].entry == WorkStarted(
        id="work:t1", task_id="t1", cause_through=2, cause_from=2, detached=True, exclusive=True
    )


@pytest.mark.regression
async def test_carried_work_in_an_empty_conversation_starts_and_a_later_stop_cancels_it(
    rt: Runtime,
) -> None:
    # Sentry GAIA-BACKEND-49K: a playbook replay into a brand-new workflow conversation.
    assert await record_work_carried(CONVERSATION, USER, "t1", detached=True, exclusive=True)
    assert (await rt.entries())[-1].entry == WorkStarted(
        id="work:t1", task_id="t1", cause_through=0, cause_from=0, detached=True, exclusive=True
    )
    assert await record_user_stop(CONVERSATION, USER, "s1") == WorkCancelled(
        pending_task_ids=["t1"]
    )
    assert (await rt.log.state(CONVERSATION, USER)).work == ()


async def test_carried_work_answering_a_cause_names_it(rt: Runtime) -> None:
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    cause = (await accept(rt.ports, CONVERSATION, USER, user("u2"))).appended.logged
    await accept(rt.ports, CONVERSATION, USER, user("u3"))
    assert await record_work_carried(CONVERSATION, USER, "t1", cause, detached=True, exclusive=True)
    assert (await rt.entries())[-1].entry == WorkStarted(
        id="work:t1",
        task_id="t1",
        cause_through=2,
        cause_from=2,
        answers=("u2",),
        detached=True,
        exclusive=True,
    )


async def test_started_work_begins_where_the_steps_batch_begins(rt: Runtime) -> None:
    step = await step_answering(rt, "u1", "u2")
    step["batch_start"] = 2
    assert await record_work_started(step, CONVERSATION, USER, "t1")
    started = (await rt.entries())[-1].entry
    assert isinstance(started, WorkStarted)
    assert started.cause_from == 2


async def test_finished_work_adds_the_cards_its_conversations_files_still_need(
    rt: Runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: ToolDataEntry = {"tool_name": "weather", "data": {"city": "Pune"}}
    missed: ToolDataEntry = {"tool_name": "artifact", "data": {"event": "remove", "path": "a.txt"}}

    async def reconcile(
        user_id: str, conversation_id: str, cards: Sequence[ToolDataEntry]
    ) -> tuple[ToolDataEntry, ...]:
        return (
            (missed,)
            if (user_id, conversation_id, [*cards]) == (USER, CONVERSATION, [shown])
            else ()
        )

    monkeypatch.setattr(work_log, "reconcile_artifacts", reconcile)
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    assert await record_work_carried(CONVERSATION, USER, "t1")
    report = WorkReport(text="done it", tool_data=[shown])
    await record_work_finished(CONVERSATION, USER, "t1", WorkOutcome.DONE, report)
    finished = (await rt.entries())[-1].entry
    assert isinstance(finished, WorkFinished)
    assert finished.tool_data == (shown, missed)


async def test_carried_work_a_stop_refuses_is_reported_and_never_dispatches(
    rt: Runtime,
) -> None:
    cause = (await accept(rt.ports, CONVERSATION, USER, user("u1"))).appended.logged
    await accept(rt.ports, CONVERSATION, USER, stop("s1"))
    async with captured_wide_event() as event:
        assert not await record_work_carried(CONVERSATION, USER, "t1", cause)
    assert await stored_ids(rt) == ["u1", "s1"]
    assert event["warnings"] == [
        {
            "msg": "carried work not started: the conversation log refused its WorkStarted",
            "conversation_id": CONVERSATION,
            "task_id": "t1",
            "reason": "cause_stopped",
            "error_type": "EntryRejected",
            "error": "cause_stopped",
        }
    ]


@pytest.fixture
async def busy_lock(fake_redis: fakeredis.aioredis.FakeRedis) -> fakeredis.aioredis.FakeRedis:
    return fake_redis


async def test_a_run_on_its_own_detached_stream_is_its_own_work(
    rt: Runtime, busy_lock: fakeredis.aioredis.FakeRedis
) -> None:
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    assert await record_work_carried(CONVERSATION, USER, "stream-1", detached=True)
    assert await work_of_run(CONVERSATION, USER, "stream-1") == "stream-1"


async def test_a_run_belongs_to_the_logged_work_holding_the_conversation(
    rt: Runtime, busy_lock: fakeredis.aioredis.FakeRedis
) -> None:
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    assert await record_work_carried(CONVERSATION, USER, "t1")
    assert (await rt.entries())[-1].entry == WorkStarted(
        id="work:t1", task_id="t1", cause_through=1
    )
    await busy_lock.set(f"{EXECUTOR_BUSY_PREFIX}{CONVERSATION}", build_lock_value("s9", "t1"))
    assert await work_of_run(CONVERSATION, USER, "s9") == "t1"


@pytest.mark.parametrize("holder", [None, build_lock_value("s9", "not-logged")])
async def test_a_run_with_no_logged_work_is_refused(
    rt: Runtime, busy_lock: fakeredis.aioredis.FakeRedis, holder: str | None
) -> None:
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    assert await record_work_carried(CONVERSATION, USER, "t1")
    if holder is not None:
        await busy_lock.set(f"{EXECUTOR_BUSY_PREFIX}{CONVERSATION}", holder)
    with pytest.raises(LookupError) as raised:
        await work_of_run(CONVERSATION, USER, "s9")
    assert str(raised.value) == f"run s9 is no logged work in conversation {CONVERSATION}"


async def test_gaias_stop_covers_what_came_before_its_batch_and_cancels_that_work(
    rt: Runtime,
) -> None:
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    assert await record_work_carried(CONVERSATION, USER, "t0")
    asked = (await accept(rt.ports, CONVERSATION, USER, user("u2"))).appended.logged
    claim = await rt.log.claim(CONVERSATION, USER)
    assert claim is not None
    step: StepTurnRef = {
        "epoch": claim.epoch,
        "batch_start": asked.seq,
        "cause_through": asked.seq,
        "answers": ["u2"],
        "asked": True,
    }
    rt.frames.conversations.clear()
    rt.effects.addressed.clear()
    cancelled = await record_gaia_stop(step, CONVERSATION, USER, "x")
    assert cancelled == WorkCancelled(pending_task_ids=["t0"])
    assert rt.effects.addressed == [(CONVERSATION, USER)]
    assert (await rt.entries())[-1].entry == StopRequested(
        id="stop:x", by=StopBy.GAIA, covers_through=asked.seq - 1
    )
    assert set(rt.frames.conversations) == {CONVERSATION}


async def test_gaias_stop_with_nothing_running_cancels_nothing(rt: Runtime) -> None:
    step = await step_answering(rt, "u1")
    rt.effects.addressed.clear()
    assert await record_gaia_stop(step, CONVERSATION, USER, "x") == WorkCancelled()
    assert [call.name for call in rt.effects.calls if call.name == "cancel_work"] == []
    assert EffectCall("stop_browser") in rt.effects.calls
    assert rt.effects.addressed == [(CONVERSATION, USER)]


async def test_live_work_lists_only_the_approvals_its_own_tasks_wait_on(rt: Runtime) -> None:
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    for task_id in ("t1", "t2"):
        assert await record_work_carried(CONVERSATION, USER, task_id)
    for task_id, approval_id in (("t1", "b"), ("t1", "a"), ("t2", "c")):
        await record_approval_requested(
            CONVERSATION, USER, asked(f"ask:{approval_id}", task_id, approval_id)
        )
    assert await approvals_awaited_by(CONVERSATION, USER, {"t1"}) == ["a", "b"]
    assert await approvals_awaited_by(CONVERSATION, USER, {"t3"}) == []


async def test_work_under_a_claim_the_step_no_longer_holds_is_refused_and_logs_nothing(
    rt: Runtime,
) -> None:
    step = await step_answering(rt, "u1")
    step["epoch"] += 1

    assert not await record_work_started(step, CONVERSATION, USER, "task-1")
    assert await stored_ids(rt) == ["u1"]
