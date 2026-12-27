"""todo_wake: the tracked todo or workflow run a finished work reports, read back from the log."""

import pytest

from app.models.conversation_log_models import (
    Batch,
    Entry,
    LoggedEntry,
    TodoWoke,
    WorkFinished,
    WorkflowFired,
    WorkOutcome,
    WorkStarted,
)
from app.services.conversation.todo_wake import nothing_to_report, todo_runs_reported
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from tests.unit.services.conversation.log_helpers import (
    at,
    fired,
    logged,
    todo_run,
    user,
    workflow_run,
)
from tests.unit.services.conversation.runtime_doubles import FakeClock, InMemoryConversationLog

pytestmark = pytest.mark.unit

CONVERSATION = "conv-todo"
USER = "user-1"


def _work_finished(
    entry_id: str,
    task_id: str,
    *,
    nothing_for_user: bool,
    outcome: WorkOutcome = WorkOutcome.DONE,
    awaits_decision: bool = False,
) -> WorkFinished:
    return WorkFinished(
        id=entry_id,
        task_id=task_id,
        outcome=outcome,
        report="report",
        nothing_for_user=nothing_for_user,
        awaits_decision=awaits_decision,
    )


def _workflow_fired(entry_id: str, trigger: Trigger) -> WorkflowFired:
    run = workflow_run().model_copy(
        update={
            "attribution": Attribution(
                actor=Actor.USER if trigger is Trigger.INTERACTIVE else Actor.AGENT,
                trigger=trigger,
                surface=EntrySurface.WEB if trigger is Trigger.INTERACTIVE else EntrySurface.WORKER,
            )
        }
    )
    return WorkflowFired(id=entry_id, run=run)


async def _log(*entries: Entry) -> tuple[InMemoryConversationLog, list[LoggedEntry]]:
    log = InMemoryConversationLog(FakeClock())
    appended = [(await log.append(CONVERSATION, USER, entry)).logged for entry in entries]
    return log, appended


def _batch(*waking: LoggedEntry) -> Batch:
    return Batch(start=waking[0].seq, end=waking[-1].seq, waking=waking, first_at=at(1))


async def test_finished_work_reports_the_todo_run_that_woke_it_and_skips_work_it_never_logged() -> (
    None
):
    run = todo_run()
    log, [_, _, _, done] = await _log(
        user("u0"),
        TodoWoke(id="tw1", run=run),
        WorkStarted(id="work:t1", task_id="t1", cause_through=2, answers=("tw1",)),
        _work_finished("f1", "t1", nothing_for_user=True),
    )
    unlogged = logged(9, _work_finished("f9", "t9", nothing_for_user=True))

    reported = await todo_runs_reported(log, CONVERSATION, USER, _batch(unlogged, done))

    assert reported == [(done.entry, run)]


async def test_a_todo_run_that_found_nothing_has_nothing_to_report() -> None:
    log, [_, _, done] = await _log(
        TodoWoke(id="tw1", run=todo_run()),
        WorkStarted(id="work:t1", task_id="t1", cause_through=1, answers=("tw1",)),
        _work_finished("f1", "t1", nothing_for_user=True),
    )

    assert await nothing_to_report(log, CONVERSATION, USER, _batch(done)) is True


async def test_a_batch_holding_a_message_beside_the_todo_run_needs_a_reply() -> None:
    log, [asked] = await _log(user("u1"))

    assert await todo_runs_reported(log, CONVERSATION, USER, _batch(asked)) == []
    assert await nothing_to_report(log, CONVERSATION, USER, _batch(asked)) is False


async def test_work_that_answers_no_todo_reports_none_even_after_one_woke() -> None:
    log, [_, _, done] = await _log(
        TodoWoke(id="tw1", run=todo_run()),
        WorkStarted(id="work:t1", task_id="t1", cause_through=1, answers=()),
        _work_finished("f1", "t1", nothing_for_user=True),
    )

    assert await todo_runs_reported(log, CONVERSATION, USER, _batch(done)) == []


async def test_chat_work_with_a_result_of_its_own_needs_a_reply() -> None:
    log, [_, _, done] = await _log(
        user("u0"),
        WorkStarted(id="work:t1", task_id="t1", cause_through=1, answers=("u0",)),
        _work_finished("f1", "t1", nothing_for_user=True),
    )

    assert await nothing_to_report(log, CONVERSATION, USER, _batch(done)) is False


async def test_a_todo_run_that_did_not_declare_it_needs_a_reply() -> None:
    log, [_, _, done] = await _log(
        TodoWoke(id="tw1", run=todo_run()),
        WorkStarted(id="work:t1", task_id="t1", cause_through=1, answers=("tw1",)),
        _work_finished("f1", "t1", nothing_for_user=False),
    )

    assert await nothing_to_report(log, CONVERSATION, USER, _batch(done)) is False


@pytest.mark.parametrize("trigger", [Trigger.SCHEDULE, Trigger.INTEGRATION_TRIGGER])
async def test_an_automated_workflow_run_that_found_nothing_has_nothing_to_report(
    trigger: Trigger,
) -> None:
    log, [_, _, done] = await _log(
        _workflow_fired("wf1", trigger),
        WorkStarted(id="work:t1", task_id="t1", cause_through=1, answers=("wf1",)),
        _work_finished("f1", "t1", nothing_for_user=True),
    )

    assert await nothing_to_report(log, CONVERSATION, USER, _batch(done)) is True


async def test_a_manual_workflow_run_always_needs_a_reply() -> None:
    log, [_, _, done] = await _log(
        _workflow_fired("wf1", Trigger.INTERACTIVE),
        WorkStarted(id="work:t1", task_id="t1", cause_through=1, answers=("wf1",)),
        _work_finished("f1", "t1", nothing_for_user=True),
    )

    assert await nothing_to_report(log, CONVERSATION, USER, _batch(done)) is False


async def test_a_scheduled_workflow_with_something_for_user_needs_a_reply() -> None:
    log, [_, _, done] = await _log(
        fired("wf1"),
        WorkStarted(id="work:t1", task_id="t1", cause_through=1, answers=("wf1",)),
        _work_finished("f1", "t1", nothing_for_user=False),
    )

    assert await nothing_to_report(log, CONVERSATION, USER, _batch(done)) is False


@pytest.mark.parametrize(
    ("outcome", "awaits_decision"),
    [(WorkOutcome.FAILED, False), (WorkOutcome.DONE, True)],
    ids=["failed", "awaits-decision"],
)
async def test_unfinished_or_asking_workflow_work_still_needs_a_reply(
    outcome: WorkOutcome, awaits_decision: bool
) -> None:
    log, [_, _, done] = await _log(
        fired("wf1"),
        WorkStarted(id="work:t1", task_id="t1", cause_through=1, answers=("wf1",)),
        _work_finished(
            "f1", "t1", nothing_for_user=True, outcome=outcome, awaits_decision=awaits_decision
        ),
    )

    assert await nothing_to_report(log, CONVERSATION, USER, _batch(done)) is False


async def test_a_mixed_batch_of_user_message_and_silent_workflow_needs_a_reply() -> None:
    log, [_, _, done, asked] = await _log(
        fired("wf1"),
        WorkStarted(id="work:t1", task_id="t1", cause_through=1, answers=("wf1",)),
        _work_finished("f1", "t1", nothing_for_user=True),
        user("u1"),
    )

    assert await nothing_to_report(log, CONVERSATION, USER, _batch(done, asked)) is False
