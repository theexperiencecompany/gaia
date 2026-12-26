"""The tasks page: the list, a task's panel, its runs, and every edit the page makes."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.v1.dependencies.oauth_dependencies import (
    get_user_id,
    get_user_timezone_from_preferences,
)
from app.decorators import tiered_rate_limit
from app.schemas.tasks import (
    ChecklistItemCreateRequest,
    ChecklistItemUpdateRequest,
    TaskAnswerRequest,
    TaskConversationResponse,
    TaskCreateRequest,
    TaskDecideRequest,
    TaskDetailResponse,
    TaskElsewhereRequest,
    TaskInsteadRequest,
    TaskListResponse,
    TaskRewriteRequest,
    TaskRewriteResponse,
    TaskRunListResponse,
    TaskSendRequest,
    TaskSnoozeRequest,
    TaskUpdateRequest,
    TriggerInput,
    WatchReadRequest,
    WatchReadResponse,
)
from app.services.briefing.errors import refuse_a_missing_brief
from app.services.system_workflows.provisioner import reset_to_default
from app.services.tasks import allowing, making, reading, rewriting, talking, writing
from app.services.tasks.engine.jobs import enqueue_run
from app.services.tasks.engine.snoozing import snooze
from app.services.tasks.engine.starting import run_now
from app.services.tasks.errors import nothing_asked
from app.services.tasks.instead import do_instead
from app.services.tasks.jobs.mail_thread import sending
from app.services.tasks.resending import leave_out
from app.services.tasks.watching import rehoming
from app.services.tasks.watching.planning import read_sentence
from shared.py.wide_events import log

router = APIRouter(prefix="/tasks")

UserId = Annotated[str, Depends(get_user_id)]
UserTimezone = Annotated[str, Depends(get_user_timezone_from_preferences)]
#: The plan allowance every write counts against, shared with the to-dos these replace.
_WRITES = "task_operations"


@router.get("")
async def list_tasks(
    user_id: UserId,
    timezone: UserTimezone,
    search: Annotated[str | None, Query(max_length=200)] = None,
    include_done: bool = False,
    done_before: datetime | None = None,
) -> TaskListResponse:
    """List open tasks and those finished today; done_before pages back through finished ones."""
    log.set(user={"id": user_id}, user_task={"operation": "list", "is_search": search is not None})
    page = await reading.list_tasks(
        user_id, timezone, search=search, include_done=include_done, done_before=done_before
    )
    log.set_ns("user_task", result_count=len(page.tasks))
    return page


@router.post("", status_code=status.HTTP_201_CREATED)
@tiered_rate_limit(_WRITES)
async def create_task(
    request: TaskCreateRequest, user_id: UserId, timezone: UserTimezone
) -> TaskDetailResponse:
    """Make a task: the user's own, or one for GAIA."""
    log.set(
        user={"id": user_id},
        user_task={
            "operation": "create",
            "assignee": request.assignee.value,
            "trigger_kinds": [trigger.kind.value for trigger in request.triggers],
        },
    )
    await refuse_a_missing_brief(user_id, request.delivery)
    task = await making.make_task(user_id, request, timezone)
    log.set_ns("user_task", id=task.id)
    if request.starts_now:
        await _start(user_id, task.id)
    return await reading.get_task(user_id, task.id)


async def _start(user_id: str, task_id: str) -> None:
    """Run a task now. The outbox owes the job too; handing it over here only spares the user the wait."""
    run = await run_now(user_id, task_id, datetime.now(UTC))
    await enqueue_run(run.id)


@router.post("/watch")
@tiered_rate_limit(_WRITES)
async def read_watch_sentence(
    request: WatchReadRequest, user_id: UserId, timezone: UserTimezone
) -> WatchReadResponse:
    """Read "tell me when ..." as a watch to confirm, checking GAIA can really see it."""
    log.set(
        user={"id": user_id},
        user_task={"operation": "read_watch", "has_url": request.url is not None},
    )
    return await read_sentence(user_id, request, timezone)


@router.get("/{task_id}")
async def get_task(task_id: str, user_id: UserId) -> TaskDetailResponse:
    """Open a task."""
    log.set(user={"id": user_id}, user_task={"operation": "get", "id": task_id})
    return await reading.get_task(user_id, task_id)


@router.patch("/{task_id}")
@tiered_rate_limit(_WRITES)
async def update_task(
    task_id: str, request: TaskUpdateRequest, user_id: UserId, timezone: UserTimezone
) -> TaskDetailResponse:
    """Edit a task, tick it, or switch it off. Fields left out stay; null clears one."""
    log.set(
        user={"id": user_id},
        user_task={
            "operation": "update",
            "id": task_id,
            "fields": sorted(request.model_fields_set),
        },
    )
    await writing.update_task(user_id, task_id, request, timezone)
    return await reading.get_task(user_id, task_id)


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
@tiered_rate_limit(_WRITES)
async def delete_task(task_id: str, user_id: UserId) -> None:
    """Delete a task and its subtasks."""
    log.set(user={"id": user_id}, user_task={"operation": "delete", "id": task_id})
    await writing.delete_task(user_id, task_id)


@router.post("/{task_id}/snooze")
@tiered_rate_limit(_WRITES)
async def snooze_reminder(
    task_id: str, rang: TaskSnoozeRequest, user_id: UserId, timezone: UserTimezone
) -> TaskDetailResponse:
    """Have a reminder that just rang ring again in an hour; asking twice about one ring does it once."""
    log.set(user={"id": user_id}, user_task={"operation": "snooze", "id": task_id})
    again_id = await snooze(user_id, task_id, rang.notification_id, timezone)
    return await reading.get_task(user_id, again_id)


@router.post("/{task_id}/runs", status_code=status.HTTP_201_CREATED)
@tiered_rate_limit(_WRITES)
async def run_task(task_id: str, user_id: UserId) -> TaskDetailResponse:
    """Run a task now."""
    log.set(user={"id": user_id}, user_task={"operation": "run", "id": task_id})
    await _start(user_id, task_id)
    return await reading.get_task(user_id, task_id)


@router.post("/{task_id}/answer")
@tiered_rate_limit(_WRITES)
async def answer_task(
    task_id: str, request: TaskAnswerRequest, user_id: UserId
) -> TaskDetailResponse:
    """Answer the question a task is waiting on; it counts in a few seconds unless taken back."""
    log.set(user={"id": user_id}, user_task={"operation": "answer", "id": task_id})
    await talking.answer(user_id, task_id, request.text)
    return await reading.get_task(user_id, task_id)


@router.delete("/{task_id}/answer")
@tiered_rate_limit(_WRITES)
async def take_back_task_answer(task_id: str, user_id: UserId) -> TaskDetailResponse:
    """Undo an answer while it is still held."""
    log.set(user={"id": user_id}, user_task={"operation": "take_back_answer", "id": task_id})
    if not await talking.take_back(user_id, task_id):
        raise nothing_asked()
    return await reading.get_task(user_id, task_id)


@router.post("/{task_id}/ask/send")
@tiered_rate_limit(_WRITES)
async def send_task_draft(
    task_id: str, request: TaskSendRequest, user_id: UserId
) -> TaskDetailResponse:
    """Say yes to the mail a task has ready; it goes out in a few seconds unless taken back."""
    log.set(
        user={"id": user_id},
        user_task={"operation": "send", "id": task_id, "is_reworded": request.words is not None},
    )
    await sending.say_yes(user_id, task_id, request.words)
    return await reading.get_task(user_id, task_id)


@router.delete("/{task_id}/ask/send")
@tiered_rate_limit(_WRITES)
async def take_back_task_draft(task_id: str, user_id: UserId) -> TaskDetailResponse:
    """Undo a yes while the mail is still held."""
    log.set(user={"id": user_id}, user_task={"operation": "take_back", "id": task_id})
    await sending.take_back(user_id, task_id)
    return await reading.get_task(user_id, task_id)


@router.post("/{task_id}/ask/decide")
@tiered_rate_limit(_WRITES)
async def decide_task_approvals(
    task_id: str, request: TaskDecideRequest, user_id: UserId
) -> TaskDetailResponse:
    """Say yes or no to what a task stopped at; it counts in a few seconds unless taken back."""
    log.set(
        user={"id": user_id},
        user_task={
            "operation": "decide",
            "id": task_id,
            "decision": request.decision,
            "count": len(request.approval_ids),
            "is_reworded": request.words is not None or bool(request.words_for),
        },
    )
    await allowing.answer_soon(user_id, task_id, request)
    return await reading.get_task(user_id, task_id)


@router.post("/{task_id}/ask/instead")
@tiered_rate_limit(_WRITES)
async def do_this_instead(
    task_id: str, request: TaskInsteadRequest, user_id: UserId
) -> TaskDetailResponse:
    """Tell a task what to do in place of what it stopped at: a yes with a change, or a no with something else."""
    log.set(
        user={"id": user_id},
        user_task={"operation": "instead", "id": task_id, "count": len(request.approval_ids)},
    )
    await do_instead(user_id, task_id, request.approval_ids, request.words)
    return await reading.get_task(user_id, task_id)


@router.post("/{task_id}/ask/leave-out")
@tiered_rate_limit(_WRITES)
async def leave_undelivered_out(task_id: str, user_id: UserId) -> TaskDetailResponse:
    """Leave out the mails of a task that reached nobody, which finishes it when nothing else is left."""
    log.set(user={"id": user_id}, user_task={"operation": "leave_out", "id": task_id})
    await leave_out(user_id, task_id)
    return await reading.get_task(user_id, task_id)


@router.post("/{task_id}/ask/rewrite")
@tiered_rate_limit(_WRITES)
async def rewrite_task_text(
    task_id: str, request: TaskRewriteRequest, user_id: UserId
) -> TaskRewriteResponse:
    """Change one text GAIA wrote the way the user says; nothing is sent, and nothing is kept until they say yes."""
    log.set(user={"id": user_id}, user_task={"operation": "rewrite", "id": task_id})
    return TaskRewriteResponse(text=await rewriting.rewrite(user_id, task_id, request))


@router.delete("/{task_id}/ask/decide")
@tiered_rate_limit(_WRITES)
async def take_back_task_decision(task_id: str, user_id: UserId) -> TaskDetailResponse:
    """Undo a yes or a no while it is still held."""
    log.set(user={"id": user_id}, user_task={"operation": "take_back_decision", "id": task_id})
    await allowing.take_back(user_id, task_id)
    return await reading.get_task(user_id, task_id)


@router.post("/{task_id}/ask/elsewhere")
@tiered_rate_limit(_WRITES)
async def watch_elsewhere(
    task_id: str, request: TaskElsewhereRequest, user_id: UserId, timezone: UserTimezone
) -> TaskDetailResponse:
    """Have a watch that can't see its page look at another one: the one GAIA found, or one they name."""
    log.set(
        user={"id": user_id},
        user_task={"operation": "watch_elsewhere", "id": task_id, "is_theirs": bool(request.where)},
    )
    await rehoming.watch_elsewhere(user_id, task_id, request.where, timezone)
    return await reading.get_task(user_id, task_id)


@router.post("/{task_id}/ask/again")
@tiered_rate_limit(_WRITES)
async def ask_task_question_again(task_id: str, user_id: UserId) -> TaskDetailResponse:
    """Have GAIA ask what the user never answered again, with what holds now."""
    log.set(user={"id": user_id}, user_task={"operation": "ask_again", "id": task_id})
    await talking.ask_again(user_id, task_id)
    return await reading.get_task(user_id, task_id)


@router.post("/{task_id}/ask/tomorrow")
@tiered_rate_limit(_WRITES)
async def put_task_ask_off(
    task_id: str, user_id: UserId, timezone: UserTimezone
) -> TaskDetailResponse:
    """Leave what a task asks for tomorrow morning; news on it brings it back sooner."""
    log.set(user={"id": user_id}, user_task={"operation": "put_off", "id": task_id})
    await sending.put_off(user_id, task_id, timezone, datetime.now(UTC))
    return await reading.get_task(user_id, task_id)


@router.post("/{task_id}/ask/read")
@tiered_rate_limit(_WRITES)
async def mark_task_result_read(task_id: str, user_id: UserId) -> TaskDetailResponse:
    """Say that what a finished task made was read, so it no longer waits."""
    log.set(user={"id": user_id}, user_task={"operation": "mark_read", "id": task_id})
    await writing.mark_read(user_id, task_id)
    return await reading.get_task(user_id, task_id)


@router.post("/{task_id}/conversation")
@tiered_rate_limit(_WRITES)
async def open_task_conversation(task_id: str, user_id: UserId) -> TaskConversationResponse:
    """Open the chat about a task, making it when nothing was said there yet."""
    log.set(user={"id": user_id}, user_task={"operation": "open_conversation", "id": task_id})
    return TaskConversationResponse(conversation_id=await talking.open_chat(user_id, task_id))


@router.post("/{task_id}/reset")
@tiered_rate_limit(_WRITES)
async def reset_task(task_id: str, user_id: UserId) -> TaskDetailResponse:
    """Put a task GAIA set up back to how it was made."""
    log.set(user={"id": user_id}, user_task={"operation": "reset", "id": task_id})
    await reset_to_default(user_id, task_id)
    return await reading.get_task(user_id, task_id)


@router.get("/{task_id}/runs")
async def list_task_runs(
    task_id: str, user_id: UserId, before: datetime | None = None
) -> TaskRunListResponse:
    """List what GAIA did for a task, newest run first."""
    log.set(user={"id": user_id}, user_task={"operation": "list_runs", "id": task_id})
    return await reading.list_runs(user_id, task_id, before=before)


@router.post("/{task_id}/triggers", status_code=status.HTTP_201_CREATED)
@tiered_rate_limit(_WRITES)
async def add_task_trigger(
    task_id: str, request: TriggerInput, user_id: UserId, timezone: UserTimezone
) -> TaskDetailResponse:
    """Give a task one more thing that starts it."""
    log.set(
        user={"id": user_id},
        user_task={"operation": "add_trigger", "id": task_id, "kind": request.kind.value},
    )
    await making.add_trigger(user_id, task_id, request, timezone)
    return await reading.get_task(user_id, task_id)


@router.put("/{task_id}/triggers/{trigger_id}")
@tiered_rate_limit(_WRITES)
async def replace_task_trigger(
    task_id: str,
    trigger_id: str,
    request: TriggerInput,
    user_id: UserId,
    timezone: UserTimezone,
) -> TaskDetailResponse:
    """Change when a task starts."""
    log.set(
        user={"id": user_id},
        user_task={"operation": "replace_trigger", "id": task_id, "kind": request.kind.value},
    )
    await making.replace_trigger(user_id, task_id, trigger_id, request, timezone)
    return await reading.get_task(user_id, task_id)


@router.delete("/{task_id}/triggers/{trigger_id}")
@tiered_rate_limit(_WRITES)
async def remove_task_trigger(task_id: str, trigger_id: str, user_id: UserId) -> TaskDetailResponse:
    """Take a trigger off a task."""
    log.set(user={"id": user_id}, user_task={"operation": "remove_trigger", "id": task_id})
    await writing.remove_trigger(user_id, task_id, trigger_id)
    return await reading.get_task(user_id, task_id)


@router.post("/{task_id}/checklist", status_code=status.HTTP_201_CREATED)
@tiered_rate_limit(_WRITES)
async def add_task_checklist_item(
    task_id: str, request: ChecklistItemCreateRequest, user_id: UserId
) -> TaskDetailResponse:
    """Add a line to a task's checklist."""
    log.set(user={"id": user_id}, user_task={"operation": "add_checklist_item", "id": task_id})
    await writing.add_checklist_item(user_id, task_id, request.title)
    return await reading.get_task(user_id, task_id)


@router.patch("/{task_id}/checklist/{item_id}")
@tiered_rate_limit(_WRITES)
async def edit_task_checklist_item(
    task_id: str, item_id: str, request: ChecklistItemUpdateRequest, user_id: UserId
) -> TaskDetailResponse:
    """Rename, tick or move one line, leaving the others alone."""
    log.set(user={"id": user_id}, user_task={"operation": "edit_checklist_item", "id": task_id})
    await writing.edit_checklist_item(user_id, task_id, item_id, request)
    return await reading.get_task(user_id, task_id)


@router.delete("/{task_id}/checklist/{item_id}")
@tiered_rate_limit(_WRITES)
async def remove_task_checklist_item(
    task_id: str, item_id: str, user_id: UserId
) -> TaskDetailResponse:
    """Take a line off a task's checklist."""
    log.set(user={"id": user_id}, user_task={"operation": "remove_checklist_item", "id": task_id})
    await writing.remove_checklist_item(user_id, task_id, item_id)
    return await reading.get_task(user_id, task_id)
