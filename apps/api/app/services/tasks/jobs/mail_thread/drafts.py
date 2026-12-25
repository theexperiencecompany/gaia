"""Changing the draft for a followed thread, and only while it is still GAIA's.

A thread has one draft at a time: a reply on it, or a new mail to somebody it sent the user on to.
"""

from dataclasses import dataclass
from email.utils import getaddresses
import re

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.constants.mail_threads import (
    GMAIL_CREATE_DRAFT_TOOL,
    GMAIL_DELETE_DRAFT_TOOL,
    GMAIL_UPDATE_DRAFT_TOOL,
)
from app.models.composio_schemas.gmail import GmailMessageView
from app.models.mail_thread_models import DraftChange, MailDecision, SavedDraft, ThreadState
from app.models.task_ask_models import AskDraft
from app.models.task_models import TaskDocument
from app.services.composio.custom_tools.gmail_constants import GMAIL_DRAFT_LABEL, GMAIL_SENT_LABEL
from app.services.mail.own_mail import mailbox
from app.services.mail.thread_reader import read_head
from app.services.tasks.jobs.mail_thread.facts import MailFacts
from app.services.tasks.jobs.mail_thread.standing import DraftStanding, read_standing
from app.services.tasks.jobs.shape import NeedsApprovalError, Writer

#: What mail programs put before the subject of an answer or a passed-on mail.
#: What people and companies write after their name and a comma.
_SUFFIXES = frozenset(
    [
        "phd",
        "md",
        "dds",
        "jd",
        "mba",
        "cpa",
        "esq",
        "pe",
        "rn",
        "jr",
        "sr",
        "ii",
        "iii",
        "iv",
        "inc",
        "llc",
        "llp",
        "ltd",
        "plc",
        "corp",
        "co",
        "gmbh",
        "ag",
        "sa",
        "bv",
    ]
)
_ANSWERED = re.compile(r"^(?:(?:re|fwd?)\s*:\s*)+", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class DraftResult:
    """The draft GAIA now has for the thread, and what is left for the user to allow."""

    saved: SavedDraft | None
    needs_a_yes: str | None = None
    #: The mail as it was just written; None when this look wrote none.
    written: AskDraft | None = None


@dataclass(frozen=True, slots=True)
class Addressed:
    """Who a mail goes to, and under what subject."""

    to: tuple[str, ...]
    cc: tuple[str, ...]
    subject: str


class _SavedMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    thread_id: str | None = Field(default=None, alias="threadId")


class _SavedReply(BaseModel):
    """The draft as Gmail saved it."""

    model_config = ConfigDict(extra="ignore")

    id: str
    message: _SavedMessage


class _Envelope(BaseModel):
    """What Composio wraps a tool's answer in."""

    model_config = ConfigDict(extra="ignore")

    data: _SavedReply


#: Nothing of the user's is in the way of a draft.
_FREE_TO_CHANGE = frozenset({DraftStanding.NONE, DraftStanding.OURS, DraftStanding.SENT})
#: What the draft tools send back, wrapped or not.
_SENT_BACK: TypeAdapter[_Envelope | _SavedReply] = TypeAdapter(_Envelope | _SavedReply)


async def change_draft(
    facts: MailFacts, decision: MailDecision, writer: Writer, *, thread_id: str
) -> DraftResult:
    """Bring the thread's draft in line with the decision, touching only what is still GAIA's."""
    ours = kept_draft(facts)
    writes = decision.draft is DraftChange.WRITE
    removes = ours is not None and (
        decision.draft is DraftChange.REMOVE or is_answered(ours, decision, facts)
    )
    is_gaias_to_change = facts.standing in _FREE_TO_CHANGE
    if not is_gaias_to_change or writer.wake.task.reads_only_from_apps:
        return DraftResult(ours)
    if not (writes or removes):
        # One that still fits now answers the newest message.
        return DraftResult(ours and ours.model_copy(update={"draft_for": facts.newest.id}))
    is_reply = writes and not decision.write_to.strip()
    if not await _stands_as_read(facts, writer.wake.task, thread_id, is_reply=is_reply):
        # The user touched it while the model thought: what they did stays.
        return DraftResult(ours)
    if not writes:
        return DraftResult(None) if ours is None else await _remove(ours, writer)
    if ours is not None and (ours.draft_thread_id is None) is bool(decision.write_to.strip()):
        # A reply and a new mail are on threads of their own, so one never becomes the other.
        removed = await _remove(ours, writer)
        if removed.needs_a_yes:
            return removed
        ours = None
    return await _write(facts, decision, writer, thread_id=thread_id, replaces=ours)


def kept_draft(facts: MailFacts) -> SavedDraft | None:
    """Return the draft GAIA keeps in mind; a reply the user edited is theirs for good."""
    kept = facts.kept.draft if facts.kept is not None else None
    if kept is None or facts.standing in (DraftStanding.NONE, DraftStanding.SENT):
        return None
    # Edited or not, a new mail is waited for until they send it.
    is_waited_for = kept.draft_thread_id is not None
    return kept if is_waited_for or facts.standing is not DraftStanding.THEIRS else None


def is_answered(ours: SavedDraft, decision: MailDecision, facts: MailFacts) -> bool:
    """Whether nobody waits for a draft any more: all is done, or the user answered in words of their own."""
    if ours.draft_thread_id is not None:
        # What the user writes on this thread is no word to whoever the new mail is for.
        return decision.state is ThreadState.DONE
    if decision.state is ThreadState.WAITING_FOR_REPLY or facts.newest.is_own:
        # A nudge answers the user's own last message; anything else was a reply now sent.
        return ours.draft_for != facts.newest.id
    return decision.state is ThreadState.DONE


async def _stands_as_read(
    facts: MailFacts, task: TaskDocument, thread_id: str, *, is_reply: bool
) -> bool:
    """Whether the thread's draft is still as it was when the look began, with none of the user's in a reply's place.

    Gmail cannot change a draft only if it is untouched, so it is asked right before.
    """
    head = await read_head(task.user_id, thread_id, task.external_ref_account)
    if head is None or await read_standing(task, facts.kept, head) is not facts.standing:
        return False
    ours = kept_draft(facts)
    is_on_thread = ours is not None and ours.draft_thread_id is None
    return not is_reply or is_on_thread or head.draft_message_id is None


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
    write_to = decision.write_to.strip()
    is_new_mail = bool(write_to)
    to = new_mail_to(write_to, facts) if is_new_mail else addressed_to(facts)
    body = decision.draft_text.strip()
    data = _arguments(body, to)
    opened = replaces.draft_thread_id if replaces is not None else None
    if on_thread := opened if is_new_mail else thread_id:
        data["thread_id"] = on_thread
    tool = GMAIL_CREATE_DRAFT_TOOL
    if replaces is not None:
        tool, data = GMAIL_UPDATE_DRAFT_TOOL, {**data, "draft_id": replaces.draft_id}
    try:
        sent_back = await writer.write(tool, data, account=writer.wake.task.external_ref_account)
    except NeedsApprovalError:
        what = f'new mail "{to.subject}"' if is_new_mail else "reply"
        return DraftResult(replaces, f'Save this {what} to {to.to[0]} as a Gmail draft:\n"{body}"')
    return DraftResult(
        saved_draft(sent_back, answers=facts.newest.id, is_new_mail=is_new_mail),
        written=AskDraft(
            to_name=(name := _name_of(to.to[0], facts)),
            call_name=_called(name),
            to=list(to.to),
            cc=list(to.cc),
            subject=to.subject,
            body=body,
        ),
    )


def draft_as_read(facts: MailFacts) -> AskDraft | None:
    """Return the unsent mail on the thread, or on the one a new mail opens, as Gmail holds it."""
    unsent = [m for m in (*facts.messages, *facts.new_mail) if GMAIL_DRAFT_LABEL in m.labels]
    if not unsent or not (to := _people(unsent[-1].to)):
        return None
    mail = unsent[-1]
    return AskDraft(
        to_name=(name := _name_of(to[0], facts)),
        call_name=_called(name),
        to=to,
        cc=_people(mail.cc),
        subject=mail.subject,
        body=(mail.body or mail.snippet).strip(),
    )


def update_draft_arguments(draft: AskDraft, saved: SavedDraft, thread_id: str) -> dict[str, object]:
    """Return what the draft tools take to hold these words, for the same people as before."""
    return {
        **_arguments(draft.body, Addressed(tuple(draft.to), tuple(draft.cc), draft.subject)),
        "thread_id": saved.draft_thread_id or thread_id,
        "draft_id": saved.draft_id,
    }


def _arguments(body: str, to: Addressed) -> dict[str, object]:
    return {
        "body": body,
        "is_html": False,
        "subject": to.subject,
        "recipient_email": to.to[0],
        "extra_recipients": list(to.to[1:]),
        "cc": list(to.cc),
    }


def saved_draft(sent_back: object, *, answers: str, is_new_mail: bool) -> SavedDraft:
    """Return the draft as Gmail saved it, from what its draft tools sent back."""
    read = _SENT_BACK.validate_python(sent_back)
    saved = read.data if isinstance(read, _Envelope) else read
    if is_new_mail and saved.message.thread_id is None:
        raise ValueError("Gmail saved a new mail without saying on which thread")
    return SavedDraft(
        draft_id=saved.id,
        draft_message_id=saved.message.id,
        draft_for=answers,
        draft_thread_id=saved.message.thread_id if is_new_mail else None,
    )


def new_mail_to(address: str, facts: MailFacts) -> Addressed:
    """Address a new mail about what the thread is about, to somebody who is not on it."""
    return Addressed((mailbox(address),), (), _ANSWERED.sub("", facts.messages[-1].subject.strip()))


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


def participants(facts: MailFacts) -> frozenset[str]:
    """Return the address of everyone a message on the thread is from, to or in copy to."""
    return frozenset(
        address
        for message in facts.messages
        for header in (message.sender, message.to, message.cc)
        for address in _people(header)
    )


def _answers_go_to(message: GmailMessageView) -> list[str]:
    """Return where a message asks to be answered: its Reply-To, else its sender."""
    asked = next((h.value for h in message.headers if h.name.casefold() == "reply-to"), None)
    return _people(asked or "") or [mailbox(message.sender)]


def _name_of(address: str, facts: MailFacts) -> str:
    """Return who an address belongs to, as the newest mail with their name on it writes it."""
    named = (
        name
        for message in reversed(facts.messages)
        for header in (message.sender, message.to, message.cc)
        for name, found in getaddresses([header])
        if name and found.casefold() == address
    )
    return next(named, address)


def _called(name: str) -> str:
    """Return what somebody is called in a sentence: their first name past any title, or all of an address."""
    if "@" in name:
        return name
    parts = [part for part in map(str.strip, name.split(",")) if not _is_a_suffix(part)]
    if len(parts) not in (1, 2):
        return name
    # "Whitlock, Dana" is how some address books write it.
    given = parts[-1]
    return next((word for word in given.split() if not word.endswith(".")), given)


def _is_a_suffix(part: str) -> bool:
    """Whether what follows a comma in a name is a degree or a company's form, like "PhD" or "Inc."."""
    return part.replace(".", "").casefold() in _SUFFIXES


def _people(header: str) -> list[str]:
    return [address.casefold() for _, address in getaddresses([header]) if address]
