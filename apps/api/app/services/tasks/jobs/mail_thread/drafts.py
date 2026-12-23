"""Changing the reply draft on a followed thread, and only while it is still GAIA's."""

from dataclasses import dataclass
from email.utils import getaddresses

from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.constants.mail_threads import (
    GMAIL_CREATE_DRAFT_TOOL,
    GMAIL_DELETE_DRAFT_TOOL,
    GMAIL_UPDATE_DRAFT_TOOL,
)
from app.models.composio_schemas.gmail import GmailMessageView
from app.models.mail_thread_models import DraftChange, MailDecision, SavedDraft, ThreadState
from app.models.task_models import TaskDocument
from app.services.composio.custom_tools.gmail_constants import GMAIL_DRAFT_LABEL, GMAIL_SENT_LABEL
from app.services.mail.own_mail import mailbox
from app.services.mail.thread_reader import read_head
from app.services.tasks.jobs.mail_thread.facts import MailFacts
from app.services.tasks.jobs.mail_thread.standing import DraftStanding, draft_standing
from app.services.tasks.jobs.shape import NeedsApprovalError, Writer


@dataclass(frozen=True, slots=True)
class DraftResult:
    """The draft GAIA now has on the thread, and what is left for the user to allow."""

    saved: SavedDraft | None
    needs_a_yes: str | None = None


class _SavedMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str


class _SavedReply(BaseModel):
    """The draft as Gmail saved it."""

    model_config = ConfigDict(extra="ignore")

    id: str
    message: _SavedMessage


class _Envelope(BaseModel):
    """What Composio wraps a tool's answer in."""

    model_config = ConfigDict(extra="ignore")

    data: _SavedReply


#: What the draft tools send back, wrapped or not.
_SENT_BACK: TypeAdapter[_Envelope | _SavedReply] = TypeAdapter(_Envelope | _SavedReply)


async def change_draft(
    facts: MailFacts, decision: MailDecision, writer: Writer, *, thread_id: str
) -> DraftResult:
    """Bring the thread's draft in line with the decision, touching only what is still GAIA's."""
    ours = facts.kept.draft if facts.kept is not None else None
    if facts.standing not in (DraftStanding.OURS, DraftStanding.TURNED_DOWN):
        # Once edited it is theirs for good.
        ours = None
    writes = decision.draft is DraftChange.WRITE
    removes = ours is not None and (
        decision.draft is DraftChange.REMOVE or _is_answered(ours, decision, facts)
    )
    is_gaias_to_change = facts.standing in (DraftStanding.NONE, DraftStanding.OURS)
    if not is_gaias_to_change or writer.wake.task.reads_only_from_apps:
        return DraftResult(ours)
    if not (writes or removes):
        # One that still fits now answers the newest message.
        return DraftResult(ours and ours.model_copy(update={"draft_for": facts.newest.id}))
    if not await _stands_as_read(facts, writer.wake.task, thread_id):
        # The user touched it while the model thought: what they did stays.
        return DraftResult(ours)
    if writes:
        return await _write(facts, decision, writer, thread_id=thread_id, replaces=ours)
    return DraftResult(None) if ours is None else await _remove(ours, writer)


def _is_answered(ours: SavedDraft, decision: MailDecision, facts: MailFacts) -> bool:
    """Whether nobody waits for a draft any more: all is done, or the user answered in words of their own."""
    if decision.state is ThreadState.WAITING_FOR_REPLY or facts.newest.is_own:
        # A nudge answers the user's own last message; anything else was a reply now sent.
        return ours.draft_for != facts.newest.id
    return decision.state is ThreadState.DONE


async def _stands_as_read(facts: MailFacts, task: TaskDocument, thread_id: str) -> bool:
    """Whether the thread's draft is still as it was when the look began.

    Gmail cannot change a draft only if it is untouched, so it is asked right before.
    """
    head = await read_head(task.user_id, thread_id, task.external_ref_account)
    return head is not None and draft_standing(facts.kept, head) is facts.standing


async def _remove(ours: SavedDraft, writer: Writer) -> DraftResult:
    try:
        await writer.write(
            GMAIL_DELETE_DRAFT_TOOL,
            {"draft_id": ours.draft_id},
            account=writer.wake.task.external_ref_account,
        )
    except NeedsApprovalError:
        return DraftResult(
            ours,
            f"Delete GAIA's own unsent Gmail draft {ours.draft_id}: no reply is owed any more.",
        )
    return DraftResult(None)


async def _write(
    facts: MailFacts,
    decision: MailDecision,
    writer: Writer,
    *,
    thread_id: str,
    replaces: SavedDraft | None,
) -> DraftResult:
    to = addressed_to(facts)
    body = decision.draft_text.strip()
    data: dict[str, object] = {
        "body": body,
        "is_html": False,
        "thread_id": thread_id,
        "subject": to.subject,
        "recipient_email": to.to[0],
        "extra_recipients": list(to.to[1:]),
        "cc": list(to.cc),
    }
    tool = GMAIL_CREATE_DRAFT_TOOL
    if replaces is not None:
        tool, data = GMAIL_UPDATE_DRAFT_TOOL, {**data, "draft_id": replaces.draft_id}
    try:
        sent_back = await writer.write(tool, data, account=writer.wake.task.external_ref_account)
    except NeedsApprovalError:
        return DraftResult(replaces, f'Save this reply to {to.to[0]} as a Gmail draft:\n"{body}"')
    reply = _saved_reply(sent_back)
    return DraftResult(
        SavedDraft(draft_id=reply.id, draft_message_id=reply.message.id, draft_for=facts.newest.id)
    )


def _saved_reply(sent_back: object) -> _SavedReply:
    read = _SENT_BACK.validate_python(sent_back)
    return read.data if isinstance(read, _Envelope) else read


@dataclass(frozen=True, slots=True)
class Addressed:
    """Who a reply goes to, and under what subject."""

    to: tuple[str, ...]
    cc: tuple[str, ...]
    subject: str


def addressed_to(facts: MailFacts) -> Addressed:
    """Address a reply as the thread does: to whoever wrote last, or again to whom the user wrote.

    Everyone else on that message stays in copy; the user's own addresses are left out.
    """
    sent = [m for m in facts.messages if GMAIL_DRAFT_LABEL not in m.labels]
    last = next((m for m in reversed(sent) if m.id == facts.newest.id), sent[-1])
    own = {mailbox(m.sender) for m in facts.messages if GMAIL_SENT_LABEL in m.labels}
    own |= {mailbox(m.sender) for m in facts.messages if GMAIL_DRAFT_LABEL in m.labels}
    if facts.newest.is_own:
        to, cc = _people(last.to), _people(last.cc)
    else:
        to, cc = _answers_go_to(last), [*_people(last.to), *_people(last.cc)]
        if facts.own_address is not None:
            own.add(facts.own_address)
    kept_to = tuple(dict.fromkeys(each for each in to if each not in own))
    if not kept_to:
        raise ValueError("nobody on the thread to write to")
    subject = last.subject.strip()
    return Addressed(
        to=kept_to,
        cc=tuple(dict.fromkeys(each for each in cc if each not in own and each not in kept_to)),
        subject=subject if subject.casefold().startswith("re:") else f"Re: {subject}",
    )


def _answers_go_to(message: GmailMessageView) -> list[str]:
    """Return where a message asks to be answered: its Reply-To, else its sender."""
    asked = next((h.value for h in message.headers if h.name.casefold() == "reply-to"), None)
    return _people(asked or "") or [mailbox(message.sender)]


def _people(header: str) -> list[str]:
    return [address.casefold() for _, address in getaddresses([header]) if address]
