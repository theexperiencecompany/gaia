"""A run done from its playbook, as work of the task's own chat: what it holds, says and leaves behind."""

from collections.abc import Awaitable, Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.agents.core.background.executor_queue import build_lock_value
from app.agents.core.background.todo_run import (
    ExecutorBusyError,
    FinishedTodoRun,
    TodoRunCancelledError,
)
from app.constants.agents import AgentTag
from app.constants.notifications import ProactiveMessageClass
from app.constants.tasks import RunCause, TaskAssignee
from app.models.conversation_log_models import Notice, TodoWoke, WorkOutcome
from app.models.playbook_models import PlaybookDocument, ToolStep
from app.models.task_models import TaskDocument, TaskEventDocument, TaskRunDocument
from app.models.workflow_execution_models import RecordedCall, RunMode, RunPathReason
from app.models.workflow_models import TriggerType
from app.services.conversation.work_log import WorkReport
from app.services.tasks.engine import shortcuts
from app.services.tasks.engine.shortcuts import Replayed, replay
from app.services.workflow.playbook.evaluator import PlaybookUser
from app.services.workflow.playbook.runner import PlaybookRunResult, ReplayFire
from shared.py.conversation_wire import ReplyOutcome, ToolDataEntry
from tests.factories import make_authenticated_user, stable_object_id
from tests.unit.services.conversation.log_helpers import todo_run

ME, TASK = stable_object_id("me"), stable_object_id("task")
AT = datetime(2026, 12, 1, 9, tzinfo=UTC)
READ = RecordedCall(tool_name="GMAIL_FETCH")
CARDS = [ToolDataEntry(tool_name="email_fetch_data", data={})]
A_TASK = TaskDocument(
    id=TASK, user_id=ME, title="Log orders", body="Log every order", assignee=TaskAssignee.GAIA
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
NAMED = todo_run().model_copy(
    update={
        "run_id": "r1",
        "trigger_type": TriggerType.SCHEDULE,
        "message_class": ProactiveMessageClass.URGENT,
    }
)
PLAYBOOK = PlaybookDocument(
    task_id=TASK,
    user_id=ME,
    task_hash="words",
    description="Read the orders",
    steps=[ToolStep(id="mail", tool="GMAIL_FETCH")],
    created_at=AT,
    updated_at=AT,
)
GOOD = PlaybookRunResult(ok=True, text="Two new orders.", trace=[READ])


@pytest.fixture
def world() -> Iterator[SimpleNamespace]:
    """Return what a replay works through: the chat's lock and log, the replay itself, and its verdict."""
    seams = SimpleNamespace(
        user=make_authenticated_user(email="me@acme.dev", name="Me", timezone="Asia/Kolkata"),
        claim=AsyncMock(return_value=True),
        accept=AsyncMock(
            return_value=SimpleNamespace(appended=SimpleNamespace(logged="the wake as logged"))
        ),
        carried=AsyncMock(return_value=True),
        alive=AsyncMock(return_value="beating"),
        run=AsyncMock(return_value=GOOD),
        ended=[],
        closed=AsyncMock(),
        released=AsyncMock(),
        cards=AsyncMock(return_value=CARDS),
        judge=AsyncMock(return_value=True),
        note=AsyncMock(),
        seed=AsyncMock(),
    )

    async def _finish(alive: object, finish: Awaitable[None]) -> None:
        seams.ended.append(alive)
        await finish

    with (
        patch.object(
            shortcuts, "require_owner", AsyncMock(side_effect=lambda id_: {ME: seams.user}[id_])
        ),
        patch.object(shortcuts, "claim_conversation", seams.claim),
        patch.object(shortcuts, "accept", seams.accept),
        patch.object(shortcuts, "runtime_ports", lambda: "ports"),
        patch.object(shortcuts, "record_work_carried", seams.carried),
        patch.object(shortcuts, "keep_alive", seams.alive),
        patch.object(shortcuts, "run_playbook", seams.run),
        patch.object(shortcuts, "finish_while_alive", _finish),
        patch.object(shortcuts, "record_work_finished", seams.closed),
        patch.object(shortcuts, "release_lock_if_owned", seams.released),
        patch.object(shortcuts, "build_playbook_tool_data", seams.cards),
        patch.object(shortcuts, "_judge", seams.judge),
        patch.object(shortcuts, "_note", seams.note),
        patch.object(shortcuts, "seed_run_record", seams.seed),
        patch.object(shortcuts, "uuid4", lambda: SimpleNamespace(hex="1")),
    ):
        yield seams


def _event(**payload: object) -> TaskEventDocument:
    return TaskEventDocument(
        id="e1", user_id=ME, task_id=TASK, trigger_id="t", event_key="k", payload=payload
    )


async def _replay(*events: TaskEventDocument, task: TaskDocument = A_TASK) -> Replayed | str:
    return await replay(PLAYBOOK, task, A_RUN, events, NAMED, "c1")


async def test_a_run_its_playbook_did_is_said_in_the_tasks_chat_and_handed_on_to_deliver(
    world: SimpleNamespace,
) -> None:
    assert await _replay(_event(order="17")) == Replayed(
        FinishedTodoRun(
            run_id="r1",
            todo_id=TASK,
            user_id=ME,
            conversation_id="c1",
            trigger_type=TriggerType.SCHEDULE,
            result_text="Two new orders.",
            write_up="Two new orders.",
            reply=ReplyOutcome.ANSWERED,
            message_class=ProactiveMessageClass.URGENT,
        ),
        [READ],
    )

    world.run.assert_awaited_once_with(
        PLAYBOOK,
        user=PlaybookUser(email="me@acme.dev", name="Me", timezone="Asia/Kolkata"),
        conversation_id="c1",
        stream_id="playbook_1",
        fire=ReplayFire(trigger={"trigger_data": {"order": "17"}}, instructions="Log every order"),
    )
    world.judge.assert_awaited_once_with(PLAYBOOK, A_RUN, GOOD)
    [woke, said] = [call.args for call in world.accept.await_args_list]
    assert woke == ("ports", "c1", ME, TodoWoke(id="todo:r1:replay", run=NAMED))
    assert said == (
        "ports",
        "c1",
        ME,
        Notice(
            id="playbook:r1",
            text="Two new orders.",
            origin=f'task "Log orders" (id {TASK}), done from its playbook',
        ),
    )
    world.seed.assert_not_awaited()


async def test_it_holds_the_chat_from_its_first_call_until_its_end_is_logged(
    world: SimpleNamespace,
) -> None:
    await _replay()

    lock = build_lock_value("playbook_1", "playbook_1")
    world.claim.assert_awaited_once_with("c1", lock)
    world.carried.assert_awaited_once_with(
        "c1", ME, "playbook_1", "the wake as logged", detached=True, exclusive=True
    )
    world.alive.assert_awaited_once_with("c1", lock)
    assert world.ended == ["beating"]
    world.cards.assert_awaited_once_with([READ], ME, PLAYBOOK)
    world.closed.assert_awaited_once_with(
        "c1",
        ME,
        "playbook_1",
        WorkOutcome.DONE,
        WorkReport(text="", tool_data=CARDS, nothing_for_user=True),
    )
    world.released.assert_awaited_once_with("c1", "playbook_1", "playbook_1")


async def test_a_person_with_no_name_or_zone_and_a_task_that_is_its_title_replay_too(
    world: SimpleNamespace,
) -> None:
    world.user = make_authenticated_user(email="", name=None, timezone=None)

    await _replay(task=A_TASK.model_copy(update={"body": None}))

    asked = world.run.await_args.kwargs
    assert asked["user"] == PlaybookUser(email="", name="", timezone="UTC")
    assert asked["fire"] == ReplayFire(trigger={}, instructions="Log orders")


async def test_an_event_that_said_nothing_is_an_empty_one(world: SimpleNamespace) -> None:
    await _replay(_event())

    assert world.run.await_args.kwargs["fire"].trigger == {"trigger_data": {}}


@pytest.mark.parametrize(
    ("result", "outcome", "note"),
    [
        (
            PlaybookRunResult(
                ok=False, failure="FETCH is down", trace=[READ], completed=["read a", "read b"]
            ),
            WorkOutcome.FAILED,
            "The playbook for this task was replayed first and it stopped partway.\n\n"
            "FETCH is down\n",
        ),
        (
            PlaybookRunResult(
                ok=True, suspect="It found nothing", trace=[READ], completed=["read a", "read b"]
            ),
            WorkOutcome.DONE,
            "It ran to the end, but its result was not trusted, for this reason:\n"
            "It found nothing\n",
        ),
    ],
    ids=["it stopped", "it is not believed"],
)
async def test_the_agent_is_told_what_a_playbook_already_did_and_why_it_takes_over(
    world: SimpleNamespace, result: PlaybookRunResult, outcome: WorkOutcome, note: str
) -> None:
    world.run.return_value, world.judge.return_value = result, False

    told = await _replay()

    assert isinstance(told, str)
    assert note in told
    assert "\n- read a\n- read b\n" in told
    assert told.startswith(f"<{AgentTag.PLAYBOOK_FALLBACK}>")
    world.seed.assert_awaited_once_with("r1", [READ])
    assert world.closed.await_args.args[3] is outcome
    # Nothing is said for it: the agent's own reply is the run's.
    assert world.accept.await_count == 1


async def test_a_replay_they_stop_ends_the_run_there(world: SimpleNamespace) -> None:
    world.run.return_value = PlaybookRunResult(ok=False, stopped=True, trace=[READ])

    with pytest.raises(
        TodoRunCancelledError, match=r"^the user stopped the replay in conversation c1$"
    ):
        await _replay()

    assert world.closed.await_args.args[3] is WorkOutcome.CANCELLED
    world.note.assert_awaited_once_with(
        A_RUN, RunMode.REPLAY, RunPathReason.STOPPED_BY_USER, PLAYBOOK
    )
    world.judge.assert_not_awaited()


async def test_a_chat_something_runs_in_is_left_alone(world: SimpleNamespace) -> None:
    world.claim.return_value = False

    with pytest.raises(ExecutorBusyError, match=r"^something already runs in conversation c1$"):
        await _replay()

    world.accept.assert_not_awaited()
    world.released.assert_not_awaited()


async def test_a_chat_other_work_holds_is_given_back(world: SimpleNamespace) -> None:
    world.carried.return_value = False

    with pytest.raises(ExecutorBusyError, match=r"^other work holds conversation c1$"):
        await _replay()

    world.run.assert_not_awaited()
    world.released.assert_awaited_once_with("c1", "playbook_1", "playbook_1")


async def test_a_replay_that_crashes_is_logged_as_failed_and_frees_the_chat(
    world: SimpleNamespace,
) -> None:
    world.run.side_effect = RuntimeError("the server is going down")

    with pytest.raises(RuntimeError, match="going down"):
        await _replay()

    world.cards.assert_awaited_once_with([], ME, PLAYBOOK)
    assert world.closed.await_args.args[3] is WorkOutcome.FAILED
    world.released.assert_awaited_once()
