"""Sending the mail GAIA drafted for a thread, once the user said yes to the words they were shown.

A yes is held for a moment, so it can be taken back. What goes out is only ever that draft: one
changed since, by the user in Gmail or by GAIA for newer mail, stays where it is.
"""

from datetime import UTC, datetime, time, timedelta

from app.agents.tools.execute.dispatch import ToolSpace, dispatch_config_for, dispatch_tool
from app.constants.hil import GMAIL_SEND_DRAFT_TOOL
from app.constants.mail_threads import ASK_AGAIN_HOUR, GMAIL_UPDATE_DRAFT_TOOL
from app.constants.tasks import SEND_HOLD, TaskFlag
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.execute_models import AllowedEffect, DispatchErrorKind, Exposure
from app.models.mail_thread_models import MailThread
from app.models.outbox_models import Owed, TaskDraftSend
from app.models.task_ask_models import AskDraft, KeptAsk, KeptAskUpdate
from app.models.task_models import TaskDocument, TaskUpdate
from app.services.mail.thread_reader import read_head
from app.services.tasks.errors import changed_in_gmail, nothing_asked, task_not_found
from app.services.tasks.jobs.mail_thread.drafts import saved_draft, update_draft_arguments
from app.services.tasks.jobs.mail_thread.facts import thread_of
from app.services.tasks.jobs.mail_thread.standing import DraftStanding, read_standing
from app.services.tasks.keeping_up import count, state_changed
from app.utils.timezone import Timezone
from shared.py.analytics.catalog.tasks import TaskAskAnswered, TaskAskPutOff

_NOT_TAKEN = "Gmail didn't send this. Try again."
_CHANGED = "You changed this mail in Gmail, so it wasn't sent from here."
#: Nobody knows whether these went through, so what Gmail holds is read again before the next try.
_UNSURE = frozenset({DispatchErrorKind.TIMEOUT, DispatchErrorKind.INTERRUPTED})


class DraftSendUnsureError(Exception):
    """Gmail did not say whether a mail went out; the next try looks before it sends."""


async def say_yes(user_id: str, task_id: str, words: str | None) -> None:
    """Send a task's draft in a moment, in the user's own words when they changed them.

    Raises when nothing waits to be sent, or the draft in Gmail is no longer the one they read.
    """
    task = await task_repository.get(task_id, user_id=user_id)
    if task is None:
        raise task_not_found(task_id)
    standing = await _standing_of(task)
    if standing is None:
        raise nothing_asked()
    if standing is not DraftStanding.OURS:
        raise changed_in_gmail()
    await _hold(task, words)


@unit_of_work
async def _hold(seen: TaskDocument, words: str | None) -> None:
    task = await task_repository.lock(seen.id, user_id=seen.user_id)
    ask = await task_ask_repository.get(seen.id, user_id=seen.user_id)
    if task is None or task.completed_at is not None or ask is None or ask.draft is None:
        raise nothing_asked()
    held = await task_ask_repository.hold_to_send(ask, _in_their_words(ask.draft, words))
    if held is None or held.send_at is None:
        # A second press of the same button is the same yes.
        return
    await outbox_repository.add(
        [
            Owed(
                payload=TaskDraftSend(user_id=task.user_id, task_id=task.id, send_at=held.send_at),
                key=f"{task.id}:{held.send_at.isoformat()}",
                wait=SEND_HOLD,
            )
        ],
        user_id=task.user_id,
    )
    count(
        task.user_id,
        TaskAskAnswered(is_reworded=held.draft is not None and held.draft.is_reworded),
    )
    state_changed(task.user_id)


def _in_their_words(draft: AskDraft, words: str | None) -> AskDraft:
    said = (words or "").strip()
    if not said or said == draft.body.strip():
        return draft
    return draft.model_copy(update={"body": said, "is_reworded": True})


@unit_of_work
async def take_back(user_id: str, task_id: str) -> None:
    """Undo a yes that is still held; refused once the mail is on its way."""
    if not await task_ask_repository.take_back(user_id, task_id):
        raise nothing_asked()
    state_changed(user_id)


@unit_of_work
async def put_off(user_id: str, task_id: str, timezone: str, now: datetime) -> None:
    """Leave an ask out of what waits for the user until tomorrow morning."""
    tomorrow = now.astimezone(Timezone.parse_strict(timezone).tzinfo) + timedelta(days=1)
    kept = await task_ask_repository.update(
        task_id,
        user_id=user_id,
        update=KeptAskUpdate(
            remind_at=datetime.combine(
                tomorrow.date(), time(ASK_AGAIN_HOUR), tzinfo=tomorrow.tzinfo
            ).astimezone(UTC)
        ),
    )
    if kept is None:
        raise nothing_asked()
    count(user_id, TaskAskPutOff())
    state_changed(user_id)


async def send_held(owed: TaskDraftSend) -> None:
    """Send a draft whose hold is over, if the yes to it still stands."""
    task = await task_repository.get(owed.task_id, user_id=owed.user_id)
    ask = await task_ask_repository.get(owed.task_id, user_id=owed.user_id)
    if task is None or ask is None or ask.draft is None or ask.send_at != owed.send_at:
        return
    standing = await _standing_of(task)
    if standing is None:
        await task_ask_repository.delete(task.id, user_id=task.user_id)
        return
    if standing is DraftStanding.THEIRS:
        await _put_back(ask, _CHANGED)
        return
    if standing is DraftStanding.OURS and not await _send(task, ask.draft):
        await _put_back(ask, _NOT_TAKEN)
        return
    # No draft is left once it went out, by an earlier try or by the user themselves.
    await _is_out(task, ask.draft)


async def _standing_of(task: TaskDocument) -> DraftStanding | None:
    """Tell whose the draft for a task's thread is now, as Gmail holds it; None when there is no thread or never was a draft."""
    kept = await task_repository.mail_thread(task.id)
    if kept is None or kept.draft is None:
        return None
    head = await read_head(task.user_id, thread_of(task), task.external_ref_account)
    return await read_standing(task, kept, head) if head is not None else None


async def _send(task: TaskDocument, draft: AskDraft) -> bool:
    """Put the user's words into the draft when they changed them, and send it; False when Gmail refused."""
    kept = await task_repository.mail_thread(task.id)
    if kept is None or kept.draft is None:
        return False
    if draft.is_reworded:
        written = await _call(
            task,
            GMAIL_UPDATE_DRAFT_TOOL,
            update_draft_arguments(draft, kept.draft, thread_of(task)),
        )
        if written is None:
            return False
        await _note_rewording(task, kept, draft, written)
    return await _call(task, GMAIL_SEND_DRAFT_TOOL, {"draft_id": kept.draft.draft_id}) is not None


@unit_of_work
async def _note_rewording(
    task: TaskDocument, kept: MailThread, draft: AskDraft, written: object
) -> None:
    """Keep the reworded draft as GAIA's own, so the next try does not take it for a change of the user's."""
    if kept.draft is None:
        return
    saved = saved_draft(written, answers=kept.draft.draft_for, is_new_mail=kept.draft.is_new_mail)
    await task_repository.keep_mail_thread(task.id, kept.model_copy(update={"draft": saved}))
    await task_ask_repository.update(
        task.id,
        user_id=task.user_id,
        update=KeptAskUpdate(draft=draft.model_copy(update={"is_reworded": False})),
    )


async def _call(task: TaskDocument, tool: str, data: dict[str, object]) -> object | None:
    """Make one call the user said yes to; None when the app refused it."""
    result = await dispatch_tool(
        user_id=task.user_id,
        tool_name=tool,
        data=data,
        config=await dispatch_config_for(task.user_id),
        account=task.external_ref_account,
        space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
    )
    if result.ok:
        return result.output or {}
    if result.error is not None and result.error.kind in _UNSURE:
        raise DraftSendUnsureError(tool)
    return None


@unit_of_work
async def _put_back(ask: KeptAsk, problem: str) -> None:
    """Show the ask again with why it did not go out."""
    await task_ask_repository.update(
        ask.task_id, user_id=ask.user_id, update=KeptAskUpdate(send_at=None, problem=problem)
    )
    state_changed(ask.user_id)


@unit_of_work
async def _is_out(task: TaskDocument, draft: AskDraft) -> None:
    """Have the thread wait for an answer; the look its own message starts says the rest."""
    await task_ask_repository.delete(task.id, user_id=task.user_id)
    await task_repository.update(
        task.id,
        user_id=task.user_id,
        update=TaskUpdate(
            flags=[TaskFlag.WAITING_FOR_REPLY], waiting_for=f"{draft.to_name} to answer"
        ),
    )
    state_changed(task.user_id)
