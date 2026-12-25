"""What one look at a followed thread is decided on, read by code before any model is asked."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.mail_threads import (
    FIRST_LOOK_NEWS,
    MAIL_BODY_MAX_CHARS,
    MAIL_MESSAGES_READ,
)
from app.constants.task_work import (
    CANVAS_CURRENT_STATE_SECTION,
    CANVAS_KEY_DETAILS_SECTION,
    CANVAS_STANDING_RULES_SECTION,
)
from app.constants.tasks import RunCause, TaskDocumentKind
from app.constants.waits import WaiterKind
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.tasks import task_repository
from app.models.composio_schemas.gmail import GmailAttachmentMetadata, GmailMessageView
from app.models.mail_thread_models import MailThread
from app.models.task_models import TaskAnswer, TaskDocument
from app.models.user_instructions_models import GLOBAL_INSTRUCTIONS_SCOPE
from app.services.briefing.held import next_brief_at
from app.services.calendar_free_times import Span, free_times
from app.services.canvas_markdown import section_body
from app.services.composio.custom_tools.gmail_constants import GMAIL_DRAFT_LABEL, GMAIL_SENT_LABEL
from app.services.integrations.integration_accounts import get_account_record, primary_account
from app.services.mail.email_verdict import user_profile
from app.services.mail.own_mail import mailbox
from app.services.mail.thread_reader import HeadMessage, read_head, read_whole
from app.services.question_service import open_question_of
from app.services.tasks.jobs.mail_thread.standing import DraftStanding, read_standing
from app.services.tasks.jobs.shape import JobRun, Nothing
from app.services.user_instructions_service import get_all_instructions
from app.utils.general_utils import clip_text

GONE = "Gmail no longer has this thread"
GOING_OUT = "The user's reply is on its way"
OWN_MAIL = "This is mail GAIA sent itself"
QUIET = "Nothing new on the thread"


@dataclass(frozen=True, slots=True)
class MailFacts:
    """A thread as it is now, beside what earlier looks left."""

    newest: HeadMessage
    kept: MailThread | None
    standing: DraftStanding
    #: Mail came, either way, that no look has dealt with.
    is_news: bool
    nudge_due: bool
    #: The user, or GAIA in a chat with them, wanted a look now.
    was_asked_for: bool
    #: What the user answered to the last question.
    answers: tuple[str, ...]
    #: What GAIA asked before and still waits to hear.
    open_question: str | None
    messages: list[GmailMessageView]
    #: The new mail GAIA drafted for the thread, and what was written on it since.
    new_mail: list[GmailMessageView]
    #: The user's own words on how this is done, the most specific last.
    instructions: tuple[str, ...]
    notes: str
    about_user: str
    free: list[Span] | None
    #: The address of the mailbox the thread is in, when it is known.
    own_address: str | None
    #: When the user next hears of everything in their brief; None when they get none.
    next_brief: datetime | None


def thread_of(task: TaskDocument) -> str:
    """Return the id of the thread a task is about."""
    if task.external_ref_id is None:
        raise ValueError(f"task {task.id} follows no thread")
    return task.external_ref_id


async def gather(wake: JobRun) -> MailFacts | Nothing:
    """Read the thread's head, and the rest only when something on it asks for a decision."""
    task = wake.task
    head = await read_head(task.user_id, thread_of(task), task.external_ref_account)
    if head is None or head.newest is None:
        return Nothing(GONE, is_over=True)
    if head.is_only_gaias:
        return Nothing(OWN_MAIL, is_over=True)
    if (ask := await task_ask_repository.get(task.id, user_id=task.user_id)) and ask.send_at:
        # The mail they just said yes to stays as they read it; its own message starts the next look.
        return Nothing(GOING_OUT)
    kept = await task_repository.mail_thread(task.id)
    is_news = _is_news(wake, head.newest, kept)
    nudge_due = _is_nudge_due(wake, head.newest, kept)
    answers = _answers(wake)
    standing = await read_standing(task, kept, head)
    was_sent = standing is DraftStanding.SENT
    was_asked_for = wake.run.cause is RunCause.MANUAL or (
        _is_a_look_of_somebodys(wake, head.newest, kept) and not (is_news or nudge_due or was_sent)
    )
    if not (is_news or nudge_due or was_sent or answers or was_asked_for or kept is None):
        return Nothing(QUIET)
    messages = await read_whole(task.user_id, thread_of(task), task.external_ref_account)
    if messages is None:
        return Nothing(GONE, is_over=True)
    (instructions, notes), about_user, free, question = await asyncio.gather(
        _their_words(task),
        user_profile(task.user_id),
        free_times(task.user_id, wake.zone, wake.now),
        open_question_of(task.user_id, WaiterKind.TASK, task.id),
    )
    return MailFacts(
        newest=head.newest,
        kept=kept,
        standing=standing,
        is_news=is_news,
        nudge_due=nudge_due,
        was_asked_for=was_asked_for,
        answers=answers,
        open_question=question.subject_name if question is not None else None,
        messages=messages,
        new_mail=await _new_mail(task, kept),
        instructions=instructions,
        notes=notes,
        about_user=about_user,
        free=free,
        own_address=await _own_address(task),
        next_brief=await next_brief_at(task.user_id),
    )


async def _new_mail(task: TaskDocument, kept: MailThread | None) -> list[GmailMessageView]:
    opened = kept.draft.draft_thread_id if kept is not None and kept.draft is not None else None
    if opened is None:
        return []
    return await read_whole(task.user_id, opened, task.external_ref_account) or []


async def _own_address(task: TaskDocument) -> str | None:
    """Return the mail address of the account the thread is in."""
    record = await get_account_record(task.user_id, GMAIL_INTEGRATION_ID)
    if record is None:
        return None
    account = (
        record.find_account(task.external_ref_account)
        if task.external_ref_account is not None
        else primary_account(record)
    )
    names = [account.label, *account.identity.values()] if account is not None else []
    return next((mailbox(name) for name in names if name and "@" in name), None)


def _is_news(wake: JobRun, newest: HeadMessage, kept: MailThread | None) -> bool:
    """Whether mail came that no look has dealt with; on a thread never read before, only fresh mail is news."""
    if kept is None:
        return newest.at > wake.now - FIRST_LOOK_NEWS
    return kept.last_message_id != newest.id


def _is_nudge_due(wake: JobRun, newest: HeadMessage, kept: MailThread | None) -> bool:
    """Whether the look planned for an unanswered message of the user's has come."""
    if wake.run.cause is not RunCause.SCHEDULE or not newest.is_own or kept is None:
        return False
    return kept.last_message_id == newest.id and kept.nudged_for != newest.id


def _is_a_look_of_somebodys(wake: JobRun, newest: HeadMessage, kept: MailThread | None) -> bool:
    """Whether the user, or GAIA in a chat with them, planned the look: the mail code itself only plans a nudge."""
    if wake.run.cause is not RunCause.SCHEDULE or kept is None:
        return False
    # A nudge that broke off once it was written is tried again with nothing left to do.
    return not (wake.run.retry_of_id is not None and kept.nudged_for == newest.id)


def _answers(wake: JobRun) -> tuple[str, ...]:
    if wake.run.cause is not RunCause.RESUME:
        return ()
    return tuple(TaskAnswer.model_validate(event.payload).note for event in wake.events)


async def _their_words(task: TaskDocument) -> tuple[tuple[str, ...], str]:
    """Return the user's instructions for this thread, and what earlier looks noted about it."""
    saved = await get_all_instructions(task.user_id)
    canvas = await _canvas(task.id)
    parents = await _canvas(task.parent_id) if task.parent_id is not None else None
    said = (
        saved.get(GLOBAL_INSTRUCTIONS_SCOPE),
        saved.get(GMAIL_INTEGRATION_ID),
        section_body(parents, CANVAS_STANDING_RULES_SECTION),
        section_body(canvas, CANVAS_STANDING_RULES_SECTION),
        task.body,
    )
    noted = (
        section_body(canvas, CANVAS_KEY_DETAILS_SECTION),
        section_body(canvas, CANVAS_CURRENT_STATE_SECTION),
    )
    return tuple(part for part in said if part), "\n".join(part for part in noted if part)


async def _canvas(task_id: str) -> str | None:
    notes = await task_repository.notes(task_id)
    return next((note.body for note in notes if note.kind is TaskDocumentKind.CANVAS), None)


def written_out(messages: Sequence[GmailMessageView]) -> str:
    """Write a thread out for a reader, newest message last."""
    return "\n\n".join(_message(message) for message in messages[-MAIL_MESSAGES_READ:])


def _message(message: GmailMessageView) -> str:
    whose = "the user's unsent DRAFT" if GMAIL_DRAFT_LABEL in message.labels else ""
    if not whose and GMAIL_SENT_LABEL in message.labels:
        whose = "sent by the user"
    head = [
        f"From: {message.sender}" + (f" ({whose})" if whose else ""),
        f"To: {message.to}",
        f"Cc: {message.cc}" if message.cc else "",
        f"Date: {message.time}",
        f"Subject: {message.subject}",
        f"Attachments: {', '.join(map(file_name, message.attachments))}"
        if message.attachments
        else "",
    ]
    words = clip_text(message.body or message.snippet, MAIL_BODY_MAX_CHARS)
    return "\n".join([*(line for line in head if line), "", words])


def file_name(attachment: GmailAttachmentMetadata) -> str:
    return attachment["filename"] or "unnamed"


def written_times(free: list[Span] | None) -> str:
    """Write the user's free times out, a line a day."""
    if free is None:
        return "Their calendar cannot be read. When a reply turns on a time, ask them whether it suits."
    if not free:
        return "None in the days ahead."
    days: dict[str, list[str]] = {}
    for starts, ends in free:
        days.setdefault(f"{starts:%a %d %b}", []).append(f"{_clock(starts)}-{_clock(ends)}")
    return "\n".join(f"{day}: free {', '.join(spans)}" for day, spans in days.items())


def _clock(moment: datetime) -> str:
    return moment.strftime("%H:%M")
