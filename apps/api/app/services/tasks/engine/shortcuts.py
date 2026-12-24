"""How a repeating task's run is done: from its playbook when that still holds, else by GAIA's agent.

A playbook is the calls earlier runs made, written down so later runs repeat them without reasoning
the work out. It only saves work: whatever goes wrong with it, the agent does the run instead,
told what already happened so nothing is done twice. It is written after runs, never during one
(app/services/workflow/playbook/learner.py).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from app.agents.core.background.executor_queue import (
    build_lock_value,
    claim_conversation,
    finish_while_alive,
    keep_alive,
    release_lock_if_owned,
)
from app.agents.core.background.todo_run import (
    ExecutorBusyError,
    FinishedTodoRun,
    TodoRunCancelledError,
)
from app.agents.prompts.playbook_prompts import (
    PLAYBOOK_FALLBACK_TEMPLATE,
    PLAYBOOK_SUSPECT_FALLBACK_TEMPLATE,
)
from app.agents.tools.run_record import seed_run_record
from app.constants.agents import PLAYBOOK_REPLAY_STREAM_ID_PREFIX, AgentTag, wrap_agent_payload
from app.db.repositories.playbooks import playbook_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.unit_of_work import unit_of_work
from app.models.conversation_log_models import Notice, TodoRun, TodoWoke, WorkOutcome
from app.models.playbook_models import PlaybookDocument, PlaybookRunOutcome, PlaybookRunStatus
from app.models.task_models import (
    TaskDocument,
    TaskEventDocument,
    TaskRunDocument,
    TaskRunUpdate,
)
from app.models.user_models import AuthenticatedUser
from app.models.workflow_execution_models import RecordedCall, RunMode, RunPathReason
from app.services.conversation.log import accept
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.work_log import (
    WorkReport,
    record_work_carried,
    record_work_finished,
)
from app.services.workflow.playbook.cards import build_playbook_tool_data
from app.services.workflow.playbook.evaluator import PlaybookUser
from app.services.workflow.playbook.lifecycle import is_broken, is_given_up
from app.services.workflow.playbook.metrics import record_replay
from app.services.workflow.playbook.runner import (
    PlaybookRunResult,
    ReplayFire,
    completed_block,
    run_playbook,
)
from app.services.workflow.playbook.task_hash import task_hash
from app.utils.auth_utils import require_owner
from app.utils.timezone import Timezone
from shared.py.conversation_wire import ReplyOutcome
from shared.py.wide_events import log


@dataclass(frozen=True)
class Replayed:
    """A run its playbook did: what to deliver, and the calls it made."""

    finished: FinishedTodoRun
    trace: list[RecordedCall]


@unit_of_work
async def trusted_playbook(
    task: TaskDocument, run: TaskRunDocument, events: Sequence[TaskEventDocument]
) -> PlaybookDocument | None:
    """Return the playbook that may do this run, noting on the run why when none may.

    One written for other words is dropped; one whose newest replay broke waits to be written again.
    """
    words = task_hash(task.title, task.body)
    await task_run_repository.update(
        run.id, user_id=run.user_id, update=TaskRunUpdate(task_hash=words)
    )
    playbook = await playbook_repository.get_for_task(task.id, task.user_id)
    if playbook is None:
        await _note(run, RunMode.AGENT, RunPathReason.NO_PLAYBOOK)
        return None
    if playbook.task_hash != words:
        await _drop(playbook, "other_words")
        await _note(run, RunMode.AGENT, RunPathReason.STALE_WORKFLOW_HASH)
        return None
    if is_broken(playbook):
        await _note(run, RunMode.AGENT, RunPathReason.PLAYBOOK_BROKEN, playbook)
        return None
    if len(events) > 1:
        # Its calls are about one event; several at once need someone to read them.
        await _note(run, RunMode.AGENT, RunPathReason.SEVERAL_EVENTS)
        return None
    return playbook


async def replay(
    playbook: PlaybookDocument,
    task: TaskDocument,
    run: TaskRunDocument,
    events: Sequence[TaskEventDocument],
    todo_run: TodoRun,
    chat_id: str,
) -> Replayed | str:
    """Do a run from its playbook; a note for the agent when it stopped or is not to be trusted.

    Raises ExecutorBusyError when something else runs in the task's chat, and
    TodoRunCancelledError when the user stopped it.
    """
    user = await require_owner(task.user_id)
    result = await _replay_in_chat(playbook, task, events, todo_run, chat_id, user)
    if result.stopped:
        await _note(run, RunMode.REPLAY, RunPathReason.STOPPED_BY_USER, playbook)
        raise TodoRunCancelledError(f"the user stopped the replay in conversation {chat_id}")
    if await _judge(playbook, run, result):
        await accept(
            runtime_ports(),
            chat_id,
            task.user_id,
            Notice(
                id=f"playbook:{run.id}",
                text=result.text,
                origin=f'task "{task.title}" (id {task.id}), done from its playbook',
            ),
        )
        return Replayed(_finished(todo_run, task, chat_id, result), result.trace)
    # The agent finishes this run knowing what was already done, and its record opens with it.
    await seed_run_record(run.id, result.trace)
    return _what_already_ran(result)


async def _replay_in_chat(
    playbook: PlaybookDocument,
    task: TaskDocument,
    events: Sequence[TaskEventDocument],
    todo_run: TodoRun,
    chat_id: str,
    user: AuthenticatedUser,
) -> PlaybookRunResult:
    """Replay as work of the task's chat: nothing runs beside it, and a Stop there ends it."""
    work_id = f"{PLAYBOOK_REPLAY_STREAM_ID_PREFIX}{uuid4().hex}"
    lock = build_lock_value(work_id, work_id)
    if not await claim_conversation(chat_id, lock):
        raise ExecutorBusyError(f"something already runs in conversation {chat_id}")
    try:
        woke = await accept(
            runtime_ports(),
            chat_id,
            task.user_id,
            TodoWoke(id=f"todo:{todo_run.run_id}:replay", run=todo_run),
        )
        if not await record_work_carried(
            chat_id, task.user_id, work_id, woke.appended.logged, detached=True, exclusive=True
        ):
            raise ExecutorBusyError(f"other work holds conversation {chat_id}")
        alive = await keep_alive(chat_id, lock)
        result: PlaybookRunResult | None = None
        try:
            result = await run_playbook(
                playbook,
                user=PlaybookUser(
                    email=user.email or "",
                    name=user.name or "",
                    timezone=user.timezone or Timezone.utc().value,
                ),
                conversation_id=chat_id,
                stream_id=work_id,
                fire=ReplayFire(
                    trigger={"trigger_data": events[0].payload or {}} if events else {},
                    instructions=task.body or task.title,
                ),
            )
            return result
        finally:
            await finish_while_alive(alive, _close_work(playbook, chat_id, work_id, result))
    finally:
        await release_lock_if_owned(chat_id, work_id, work_id)


async def _close_work(
    playbook: PlaybookDocument, chat_id: str, work_id: str, result: PlaybookRunResult | None
) -> None:
    """Log the replay's end with the cards of its calls; its words reach the user as a notice."""
    if result is None or not (result.ok or result.stopped):
        outcome = WorkOutcome.FAILED
    else:
        outcome = WorkOutcome.CANCELLED if result.stopped else WorkOutcome.DONE
    cards = await build_playbook_tool_data(
        result.trace if result is not None else [], playbook.user_id, playbook
    )
    await record_work_finished(
        chat_id,
        playbook.user_id,
        work_id,
        outcome,
        WorkReport(text="", tool_data=cards, nothing_for_user=True),
    )


@unit_of_work
async def _judge(
    playbook: PlaybookDocument, run: TaskRunDocument, result: PlaybookRunResult
) -> bool:
    """Record how a replay went on its playbook and on the run; return whether to deliver it."""
    if result.unsettled:
        await _note(run, RunMode.REPLAY_FALLBACK, RunPathReason.REPLAY_STOPPED, playbook)
        return False
    status = PlaybookRunStatus.SUCCESS
    if not result.ok:
        status = PlaybookRunStatus.FAILED
    elif result.suspect:
        status = PlaybookRunStatus.SUSPECT
    record_replay(status)
    updated = await playbook_repository.record_run_outcome(
        playbook.task_id,
        playbook.user_id,
        PlaybookRunOutcome(status, reason=result.failure or result.suspect),
        playbook_id=playbook.playbook_id,
        revision=playbook.revision,
    )
    if status is PlaybookRunStatus.SUCCESS:
        await _note(run, RunMode.REPLAY, RunPathReason.WORKFLOW_HASH_MATCH, playbook)
        return True
    why = RunPathReason.REPLAY_STOPPED if not result.ok else RunPathReason.REPLAY_SUSPECT
    await _note(run, RunMode.REPLAY_FALLBACK, why, playbook)
    if updated is not None and is_given_up(updated):
        await _drop(updated, "given_up")
    return False


async def _drop(playbook: PlaybookDocument, why: Literal["other_words", "given_up"]) -> None:
    """Drop this very body of a playbook; one written again meanwhile stays."""
    removed = await playbook_repository.delete_revision(
        playbook.task_id,
        playbook.user_id,
        playbook_id=playbook.playbook_id,
        revision=playbook.revision,
    )
    log.set_ns("playbook", dropped=removed, dropped_because=why)


async def _note(
    run: TaskRunDocument,
    mode: RunMode,
    why: RunPathReason,
    playbook: PlaybookDocument | None = None,
) -> None:
    """Write on the run how it is done and why, where a later job that goes on with it reads it."""
    playbook_id = playbook.playbook_id if playbook is not None else None
    log.set_ns("playbook", mode=mode.value, reason=why.value, playbook_id=playbook_id)
    await task_run_repository.update(
        run.id,
        user_id=run.user_id,
        update=TaskRunUpdate(run_mode=mode, playbook_id=playbook_id, playbook_reason=why),
    )


def _finished(
    todo_run: TodoRun, task: TaskDocument, chat_id: str, result: PlaybookRunResult
) -> FinishedTodoRun:
    return FinishedTodoRun(
        run_id=todo_run.run_id,
        todo_id=task.id,
        user_id=task.user_id,
        conversation_id=chat_id,
        trigger_type=todo_run.trigger_type,
        result_text=result.text,
        write_up=result.text,
        reply=ReplyOutcome.ANSWERED,
        message_class=todo_run.message_class,
    )


def _what_already_ran(result: PlaybookRunResult) -> str:
    """Tell the agent what a replay did before it stopped, or before it was not believed."""
    completed = completed_block(result.completed)
    if result.ok:
        said = PLAYBOOK_SUSPECT_FALLBACK_TEMPLATE.format(
            reason=result.suspect or "no reason was recorded", completed=completed
        )
    else:
        said = PLAYBOOK_FALLBACK_TEMPLATE.format(
            failure=result.failure or "The replay stopped without saying why.",
            completed=completed,
        )
    return wrap_agent_payload(AgentTag.PLAYBOOK_FALLBACK, said)
