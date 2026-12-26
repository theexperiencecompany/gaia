"""What the agent is handed when it does a task's run, and how each way it can end is kept."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.agents.core.background.todo_run import (
    ExecutorBusyError,
    FinishedTodoRun,
    PausedTodoRun,
    TodoRunCancelledError,
    TodoRunFailedError,
    TodoRunRequest,
    TodoRunStuckError,
)
from app.constants.notifications import ProactiveMessageClass
from app.constants.task_work import TaskWakeKind
from app.constants.tasks import (
    CONTINUE_TASK_RUN,
    TASK_CHAT_BUSY_WAIT,
    TASK_RUN_LONGEST,
    TASK_RUN_SUMMARY_MAX_CHARS,
    RunCause,
    TaskAssignee,
    TaskDelivery,
    TriggerKind,
    TriggerSetter,
)
from app.models.conversation_log_models import TodoRun
from app.models.external_ref_models import ExternalRefSource
from app.models.playbook_models import PlaybookDocument, ToolStep
from app.models.task_models import (
    RunResult,
    TaskDocument,
    TaskEventDocument,
    TaskRunDocument,
    TaskTriggerDocument,
)
from app.models.task_record_models import RunRecord
from app.models.todo_wake_models import TodoRunWake
from app.models.typed_answer import TypedAnswer
from app.models.workflow_execution_models import RecordedCall, RunEndReason
from app.models.workflow_models import TriggerType
from app.services.hil.their_words import TheirWords
from app.services.tasks.engine import agent
from app.services.tasks.engine.agent import do_with_agent, go_on_with_agent
from app.services.tasks.engine.shortcuts import Replayed
from app.utils.general_utils import clip_text
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.conversation_wire import ReplyOutcome
from tests.factories import make_authenticated_user, stable_object_id
from tests.unit.services.conversation.log_helpers import logged, todo_woke

ME, TASK = stable_object_id("me"), stable_object_id("task")
AT = datetime(2026, 12, 1, 9, tzinfo=UTC)
USER = make_authenticated_user()
WORDS = TheirWords(("Task: Chase the rent",))
READ, SENT = RecordedCall(tool_name="GMAIL_FETCH"), RecordedCall(tool_name="GMAIL_SEND")
AT_WORK = worker_context(Trigger.SCHEDULE)

A_TASK = TaskDocument(
    id=TASK,
    user_id=ME,
    title="Chase the rent",
    assignee=TaskAssignee.GAIA,
    reads_only_from_apps=True,
    external_ref_source=ExternalRefSource.GMAIL_THREAD,
    external_ref_id="t-1",
)
A_RUN = TaskRunDocument(
    id="r1",
    user_id=ME,
    task_id=TASK,
    cause=RunCause.SCHEDULE,
    status="running",
    started_at=AT,
    lease_expires_at=AT,
)
ONCE = TaskTriggerDocument(
    id="once", user_id=ME, task_id=TASK, kind=TriggerKind.AT, set_by=TriggerSetter.USER, run_at=AT
)
DAILY = TaskTriggerDocument(
    id="daily",
    user_id=ME,
    task_id=TASK,
    kind=TriggerKind.SCHEDULE,
    set_by=TriggerSetter.USER,
    cron="0 9 * * *",
)
MAIL = TaskTriggerDocument(
    id="mail",
    user_id=ME,
    task_id=TASK,
    kind=TriggerKind.EVENT,
    set_by=TriggerSetter.USER,
    trigger_name="gmail_new_message",
    integration_id="gmail",
)
WOKEN = TodoRun(
    todo_id=TASK,
    run_id="r1",
    title="Chase the rent",
    trigger_type=TriggerType.SCHEDULE,
    runs_once=True,
    wake=TodoRunWake(kind=TaskWakeKind.SCHEDULE, trigger_names=[], approval_summary=None),
    attribution=AT_WORK.attribution,
)
PAUSED = PausedTodoRun(
    todo_id=TASK,
    user_id=ME,
    todo_run=WOKEN,
    task="Go on with it",
    conversation_id="c1",
    task_id="work",
    woke=logged(1, todo_woke("w1")),
    paused_stream_id="stream",
    root_request_id="request",
    answered=TypedAnswer(question="Which flat?", words="The one in Alfama"),
)
FOUND = FinishedTodoRun(
    run_id="r1",
    todo_id=TASK,
    user_id=ME,
    conversation_id="c1",
    trigger_type=TriggerType.SCHEDULE,
    result_text="  They paid.  ",
    write_up="They paid.",
    reply=ReplyOutcome.ANSWERED,
    record=RunRecord(log="Read the mail", now_true="It is paid."),
)
PLAYBOOK = PlaybookDocument(
    task_id=TASK,
    user_id=ME,
    task_hash="words",
    description="Read the mail",
    steps=[ToolStep(id="mail", tool=READ.tool_name)],
    created_at=AT,
    updated_at=AT,
)
STOPPED = RunResult(
    status="stopped",
    end_reason=RunEndReason.STOPPED_BY_USER,
    changed_something=False,
    error_message="You stopped it",
    trace=[READ],
    conversation_id="c1",
)
BUSY = RunResult(
    status="skipped",
    end_reason=RunEndReason.OVERLAPPED,
    changed_something=False,
    summary="Skipped: you were talking to GAIA in this task's chat",
    again_at=AT + TASK_CHAT_BUSY_WAIT,
)


def _event(trigger_id: str, **fields: object) -> TaskEventDocument:
    given = {"id": "e1", "user_id": ME, "task_id": TASK, "event_key": "k", "payload": {}}
    return TaskEventDocument.model_validate({**given, "trigger_id": trigger_id, **fields})


@pytest.fixture
def world() -> Iterator[SimpleNamespace]:
    """Return what surrounds the hand-over: the executor, the queue, the chat's hold and the record."""
    seams = SimpleNamespace(
        executor=AsyncMock(return_value=FOUND),
        queue=AsyncMock(),
        hold=AsyncMock(),
        end_work=AsyncMock(),
        chat=AsyncMock(return_value="c1"),
        trusted=AsyncMock(return_value=None),
        replay=AsyncMock(),
        triggers=[ONCE],
        deliver=AsyncMock(return_value=TaskDelivery.NOW),
        now=AsyncMock(return_value=A_TASK),
    )

    async def _only_reads(tool: str) -> bool:
        return tool == f"{ME}/{READ.tool_name}"

    async def _triggers(user_id: str, task_ids: list[str]) -> dict[str, list[TaskTriggerDocument]]:
        assert (user_id, task_ids) == (ME, [TASK])
        return {TASK: seams.triggers} if seams.triggers else {}

    with (
        patch.object(agent, "run_on_executor", seams.executor),
        patch.object(agent, "enqueue_worker_job", seams.queue),
        patch.object(agent.RedisPoolManager, "get_pool", AsyncMock(return_value="pool")),
        patch.object(agent, "hold_paused_work", seams.hold),
        patch.object(agent, "end_paused_work", seams.end_work),
        patch.object(agent, "get_or_create_task_conversation", seams.chat),
        patch.object(agent, "deliver", seams.deliver),
        patch.object(agent, "as_read", AsyncMock(return_value="They paid.")),
        patch.object(agent, "trusted_playbook", seams.trusted),
        patch.object(agent, "replay", seams.replay),
        patch.object(agent, "brief_run", AsyncMock(return_value="Chase it")),
        patch.object(agent, "require_owner", AsyncMock(side_effect={ME: USER}.__getitem__)),
        patch.object(agent, "words_for_task", AsyncMock(return_value=WORDS)),
        patch.object(agent, "read_run_record", AsyncMock(side_effect={"r1": [READ]}.__getitem__)),
        patch.object(agent, "resolve_tool", AsyncMock(side_effect=lambda *of: "/".join(of))),
        patch.object(agent, "reads_only", _only_reads),
        patch.object(agent.task_trigger_repository, "for_tasks", _triggers),
        patch.object(agent.task_repository, "get", seams.now),
        analytics_context(AT_WORK),
        time_machine.travel(AT, tick=False),
    ):
        yield seams


def _handed(world: SimpleNamespace) -> TodoRunRequest:
    world.executor.assert_awaited_once()
    request = world.executor.await_args.args[0]
    assert isinstance(request, TodoRunRequest)
    return request


def _answer(**payload: object) -> TaskEventDocument:
    return TaskEventDocument(
        id="e1", user_id=ME, task_id=TASK, event_key="k", ready_at=AT, payload=payload
    )


async def test_a_new_run_starts_afresh_with_all_its_task_holds(world: SimpleNamespace) -> None:
    await do_with_agent(A_TASK, A_RUN, [])

    request = _handed(world)
    assert request == TodoRunRequest(
        user=USER,
        todo_run=WOKEN,
        task="Chase it",
        conversation_id="c1",
        fresh_thread=True,
        their_words=WORDS,
        task_run_id="r1",
        on_paused=request.on_paused,
        apps_read_only=True,
        integration_ids=["gmail"],
    )
    world.chat.assert_awaited_once_with(ME, TASK, "Chase the rent")
    world.trusted.assert_not_awaited()


async def test_a_run_says_what_woke_it_and_whether_that_could_not_wait(
    world: SimpleNamespace,
) -> None:
    world.triggers = [ONCE, MAIL]
    woke = [_event("mail"), _event("once"), _event("mail", interrupts_because="It is urgent")]

    await do_with_agent(A_TASK, A_RUN, [*woke, _event("taken away since")])

    named = _handed(world).todo_run
    assert named.wake.kind is TaskWakeKind.TRIGGER
    assert named.wake.trigger_names == ["at", "gmail_new_message"]
    assert named.trigger_type is TriggerType.TODO_TRIGGER
    assert named.message_class is ProactiveMessageClass.URGENT


async def test_a_task_nothing_starts_is_run_when_they_ask(world: SimpleNamespace) -> None:
    world.triggers = []

    await do_with_agent(A_TASK, A_RUN.model_copy(update={"cause": RunCause.MANUAL}), [])

    named = _handed(world).todo_run
    assert (named.trigger_type, named.wake.trigger_names) == (TriggerType.MANUAL, [])
    assert named.message_class is ProactiveMessageClass.ROUTINE


async def test_a_playbook_that_holds_does_the_run_without_the_agent(world: SimpleNamespace) -> None:
    world.triggers, world.trusted.return_value = [DAILY], PLAYBOOK
    world.replay.return_value = Replayed(finished=FOUND, trace=[READ, SENT])
    events = [_event("daily")]

    assert await do_with_agent(A_TASK, A_RUN, events) == RunResult(
        status="success",
        summary="They paid.",
        trace=[READ, SENT],
        conversation_id="c1",
        delivery=TaskDelivery.NOW,
        told="They paid.",
        record=FOUND.record,
    )

    world.trusted.assert_awaited_once_with(A_TASK, A_RUN, events)
    [playbook, task, run, given, named, chat_id] = world.replay.await_args.args
    assert (playbook, task, run, given, chat_id) == (PLAYBOOK, A_TASK, A_RUN, events, "c1")
    assert (named.run_id, named.runs_once) == ("r1", False)
    world.deliver.assert_awaited_once_with(A_TASK, FOUND, is_repeating=True)
    world.executor.assert_not_awaited()


async def test_a_playbook_that_did_not_hold_leaves_the_run_to_the_agent(
    world: SimpleNamespace,
) -> None:
    world.triggers, world.trusted.return_value = [DAILY], PLAYBOOK
    world.replay.return_value = "ALREADY RAN: one mail read"

    await do_with_agent(A_TASK, A_RUN, [])

    request = _handed(world)
    assert request.task == "Chase it\n\nALREADY RAN: one mail read"
    assert (request.conversation_id, request.todo_run.run_id) == ("c1", "r1")
    world.deliver.assert_awaited_once_with(A_TASK, FOUND, is_repeating=True)


async def test_a_repeating_task_with_no_playbook_is_told_only_its_task(
    world: SimpleNamespace,
) -> None:
    world.triggers = [DAILY]

    await do_with_agent(A_TASK, A_RUN, [])

    assert _handed(world).task == "Chase it"
    world.replay.assert_not_awaited()


@pytest.mark.parametrize(
    ("stopped_by", "ended"),
    [
        (ExecutorBusyError(), BUSY),
        (TodoRunCancelledError(), STOPPED),
    ],
    ids=["its chat is busy", "they stopped it"],
)
async def test_a_playbook_that_is_cut_short_ends_the_run_as_the_agent_would(
    world: SimpleNamespace, stopped_by: Exception, ended: RunResult
) -> None:
    world.triggers, world.trusted.return_value = [DAILY], PLAYBOOK
    world.replay.side_effect = stopped_by

    assert await do_with_agent(A_TASK, A_RUN, []) == ended
    world.executor.assert_not_awaited()


async def test_an_answer_goes_on_in_the_chat_that_asked(world: SimpleNamespace) -> None:
    typed = {"question": "Send it?", "words": "yes"}
    answer = _answer(note="Approved.", conversation_id="c9", approved="Sent it", answered=typed)

    await do_with_agent(A_TASK, A_RUN.model_copy(update={"cause": RunCause.RESUME}), [answer])

    request = _handed(world)
    assert (request.conversation_id, request.fresh_thread, request.continues) == ("c9", False, None)
    assert request.todo_run.wake == TodoRunWake(
        kind=TaskWakeKind.APPROVAL, trigger_names=[], approval_summary="Sent it", answered="yes"
    )
    assert request.answered == TypedAnswer(question="Send it?", words="yes")
    world.chat.assert_not_awaited()


async def test_an_answer_no_chat_asked_for_starts_afresh_in_the_tasks_own(
    world: SimpleNamespace,
) -> None:
    resumed = A_RUN.model_copy(update={"cause": RunCause.RESUME})

    await do_with_agent(A_TASK, resumed, [_answer(note="Gmail is connected.")])

    request = _handed(world)
    assert (request.conversation_id, request.fresh_thread) == ("c1", True)
    world.chat.assert_awaited_once_with(ME, TASK, "Chase the rent")


async def test_a_run_past_its_time_slot_goes_on_from_where_it_stopped(
    world: SimpleNamespace,
) -> None:
    world.triggers = [DAILY]

    await go_on_with_agent(PAUSED, A_TASK, A_RUN, None)

    request = _handed(world)
    assert (request.task, request.todo_run, request.conversation_id) == (
        "Go on with it",
        WOKEN,
        "c1",
    )
    assert (request.continues, request.fresh_thread) == (PAUSED, False)
    assert request.answered == PAUSED.answered
    world.deliver.assert_awaited_once_with(A_TASK, FOUND, is_repeating=True)


async def test_a_run_that_runs_out_of_its_slot_is_queued_to_go_on_at_once(
    world: SimpleNamespace,
) -> None:
    async def _runs_out(request: TodoRunRequest) -> None:
        await request.on_paused(PAUSED)

    world.executor.side_effect = _runs_out

    assert await do_with_agent(A_TASK, A_RUN, []) is None

    at_once = timedelta(0)
    world.hold.assert_awaited_once_with("c1", "work", at_once)
    world.queue.assert_awaited_once_with("pool", CONTINUE_TASK_RUN, PAUSED, _defer_by=at_once)


async def test_what_a_run_found_is_delivered_and_kept_with_what_it_did(
    world: SimpleNamespace,
) -> None:
    assert await do_with_agent(A_TASK, A_RUN, []) == RunResult(
        status="success",
        summary="They paid.",
        trace=[READ],
        conversation_id="c1",
        delivery=TaskDelivery.NOW,
        told="They paid.",
        record=FOUND.record,
    )
    world.now.assert_awaited_once_with(TASK, user_id=ME)
    world.deliver.assert_awaited_once_with(A_TASK, FOUND, is_repeating=False)


async def test_a_run_whose_task_was_deleted_meanwhile_tells_nobody(world: SimpleNamespace) -> None:
    asked = FOUND.model_copy(update={"result_text": "x" * 3000, "asked": True})
    world.executor.return_value, world.now.return_value = asked, None

    ended = await do_with_agent(A_TASK, A_RUN, [])

    assert ended is not None
    assert (ended.delivery, ended.is_waiting) == (None, True)
    assert ended.summary == clip_text("x" * 3000, TASK_RUN_SUMMARY_MAX_CHARS)
    world.deliver.assert_not_awaited()


async def test_a_run_that_waits_for_an_approval_says_so(world: SimpleNamespace) -> None:
    world.executor.return_value = None

    assert await do_with_agent(A_TASK, A_RUN, []) == RunResult(
        status="success",
        is_waiting=True,
        summary="Waiting for your approval",
        trace=[READ],
        conversation_id="c1",
    )


@pytest.mark.parametrize(
    ("trace", "changed"),
    [
        ([READ], False),
        ([READ, SENT], True),
        ([], False),
        ([RecordedCall(tool_name="retrieve_tools"), RecordedCall(tool_name="plan_steps")], False),
    ],
    ids=["it only read", "it sent something", "it did nothing", "it only got ready"],
)
async def test_a_run_that_broke_is_safe_to_try_again_only_if_it_changed_nothing(
    world: SimpleNamespace, trace: list[RecordedCall], changed: bool
) -> None:
    world.executor.side_effect = TodoRunFailedError("the model is down")

    with patch.object(agent, "read_run_record", AsyncMock(return_value=trace)):
        ended = await do_with_agent(A_TASK, A_RUN, [])

    assert ended == RunResult(
        status="failed",
        end_reason=RunEndReason.AGENT_ERROR,
        changed_something=changed,
        error_message="the model is down",
        trace=trace,
        conversation_id="c1",
    )


async def test_a_run_that_got_stuck_says_so_to_the_user(world: SimpleNamespace) -> None:
    world.executor.side_effect = TodoRunStuckError("the run stalled with no report")
    ended = await do_with_agent(A_TASK, A_RUN, [])
    assert ended is not None
    assert ended.summary == "I got stuck and stopped."


async def test_a_run_they_stopped_is_never_tried_again(world: SimpleNamespace) -> None:
    world.executor.side_effect = TodoRunCancelledError()

    assert await do_with_agent(A_TASK, A_RUN, []) == STOPPED


async def test_a_new_run_starts_over_once_its_chat_is_free(world: SimpleNamespace) -> None:
    world.executor.side_effect = ExecutorBusyError()

    assert await do_with_agent(A_TASK, A_RUN, []) == BUSY
    world.queue.assert_not_awaited()


async def test_a_run_that_was_under_way_waits_for_its_chat(world: SimpleNamespace) -> None:
    world.executor.side_effect = ExecutorBusyError()
    long_ago = A_RUN.model_copy(update={"started_at": AT - TASK_RUN_LONGEST})

    assert await go_on_with_agent(PAUSED, A_TASK, long_ago, None) is None

    world.hold.assert_awaited_once_with("c1", "work", TASK_CHAT_BUSY_WAIT)
    world.queue.assert_awaited_once_with(
        "pool", CONTINUE_TASK_RUN, PAUSED, _defer_by=TASK_CHAT_BUSY_WAIT
    )


async def test_a_run_whose_chat_never_frees_gives_up_and_closes_its_work(
    world: SimpleNamespace,
) -> None:
    world.executor.side_effect = ExecutorBusyError()
    too_long = A_RUN.model_copy(update={"started_at": AT - TASK_RUN_LONGEST - timedelta(seconds=1)})

    with pytest.raises(
        TodoRunFailedError, match=r"^its chat stayed busy, so it could never go on$"
    ):
        await go_on_with_agent(PAUSED, A_TASK, too_long, None)

    world.end_work.assert_awaited_once_with("c1", ME, "work", "stream")
    world.queue.assert_not_awaited()
