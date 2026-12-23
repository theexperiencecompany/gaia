"""A briefing before a meeting: code gathers what is known of the people in it, a model writes it up."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
import re

from app.agents.prompts.meeting_prompts import (
    MEETING_BRIEF_PROMPT,
    MEETING_BRIEF_REJECTED,
    MEETING_BRIEF_UNREADABLE,
    MEETING_LEFT_OVER,
)
from app.constants.email import FREEMAIL_DOMAINS
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.meetings import (
    MEETING_BRIEF_MAX_WORDS,
    MEETING_DESCRIPTION_MAX_CHARS,
    MEETING_MAIL_BACK,
    MEETING_MAIL_MAX_CHARS,
    MEETING_MAIL_READ,
    MEETING_MEMORIES,
    MEETING_PAGES_EACH,
    MEETING_PREP_BODY,
    MEETING_RESEARCHED,
    MEETING_TASKS_READ,
)
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.memory.retrieval import recall
from app.models.calendar_models import GoogleCalendarPerson
from app.models.meeting_models import MeetingBrief
from app.models.task_models import TaskAnswer
from app.services.checked_call import CheckedCall, Rejected, checked_structured_call
from app.services.composio.custom_tools.gmail_constants import GMAIL_FORMAT_FULL
from app.services.hil.utils import untrusted_fence
from app.services.integrations.user_integrations import get_connected_integration_ids
from app.services.mail.mailbox_reader import find_messages, read_messages
from app.services.tasks.engine.delivering import owe_result
from app.services.tasks.jobs.meetings.reading import Meeting, meetings_of
from app.services.tasks.jobs.meetings.reminder import NOTHING_STARTS, joining
from app.services.tasks.jobs.names import JobName
from app.services.tasks.jobs.shape import Job, JobRun, Nothing, Writer
from app.utils.general_utils import clip_text
from app.utils.search import perform_search

MEETING_BRIEF_LABEL = "meeting_brief"
SOLO = "Nobody else is in it"
_ATTEMPTS = 3
_LINK = re.compile(r"https?://[^\s)>\]]+")


@dataclass(frozen=True, slots=True)
class MeetingFacts:
    """A meeting beside all that is known of it, a section each."""

    meeting: Meeting
    known: str


async def _gather(wake: JobRun) -> list[MeetingFacts] | Nothing:
    meetings = await meetings_of(wake)
    if not meetings:
        return Nothing(NOTHING_STARTS)
    shared = [meeting for meeting in meetings if meeting.others]
    if not shared:
        return Nothing(SOLO)
    return list(await asyncio.gather(*(_facts_of(wake, meeting) for meeting in shared)))


async def _facts_of(wake: JobRun, meeting: Meeting) -> MeetingFacts:
    outside = outsiders(meeting.others, own_email=wake.user.email)
    mail, memories, tasks, pages = await asyncio.gather(
        _mail_with(wake, meeting.others),
        _remembered(wake.task.user_id, meeting),
        _tasks_naming(wake.task.user_id, meeting.others),
        asyncio.gather(*(_looked_up(person) for person in outside[:MEETING_RESEARCHED])),
    )
    sections = {
        "WHO IS IN IT": "\n".join(
            f"- {_named(person)} <{person.email}>"
            + (" (from outside)" if person in outside else " (same company)")
            for person in meeting.others
        ),
        "WHAT THE INVITE SAYS": clip_text(meeting.description, MEETING_DESCRIPTION_MAX_CHARS),
        "RECENT MAIL WITH THEM, newest first": mail,
        "WHAT GAIA REMEMBERS": memories,
        "OPEN TASKS THAT NAME THEM": tasks,
        "FROM THE WEB": "\n".join(page for page in pages if page),
    }
    known = "\n\n".join(f"{name}\n{words}" for name, words in sections.items() if words)
    return MeetingFacts(meeting, known)


def outsiders(
    people: Sequence[GoogleCalendarPerson], *, own_email: str
) -> list[GoogleCalendarPerson]:
    """Return who is not at the user's own company; a freemail address says nothing of a company."""
    own = _domain(own_email)
    is_shared = own in FREEMAIL_DOMAINS
    return [person for person in people if is_shared or _domain(person.email or "") != own]


def _domain(address: str) -> str:
    return address.rpartition("@")[2].casefold()


def _named(person: GoogleCalendarPerson) -> str:
    return person.displayName or (person.email or "").partition("@")[0]


async def _mail_with(wake: JobRun, people: Sequence[GoogleCalendarPerson]) -> str:
    """Return the newest mail between the user and these people; empty without Gmail."""
    user_id = wake.task.user_id
    if GMAIL_INTEGRATION_ID not in await get_connected_integration_ids(user_id):
        return ""
    since = int((wake.now - MEETING_MAIL_BACK).timestamp())
    anyone = " OR ".join(f"from:{person.email} OR to:{person.email}" for person in people)
    found = await find_messages(user_id, None, f"after:{since} ({anyone})", limit=MEETING_MAIL_READ)
    return "\n\n".join(
        f"[{message.time}] {message.sender} to {message.to}: {message.subject}\n"
        f"{clip_text(message.body or message.snippet, MEETING_MAIL_MAX_CHARS)}"
        for message in await read_messages(user_id, None, found, GMAIL_FORMAT_FULL)
    )


async def _remembered(user_id: str, meeting: Meeting) -> str:
    query = f"{', '.join(_named(person) for person in meeting.others)}: {meeting.title}"
    found = await recall(user_id, query, limit=MEETING_MEMORIES)
    if not found.has_confident_match:
        return ""
    return "\n".join(f"- {memory.content}" for memory in found.memories)


async def _tasks_naming(user_id: str, people: Sequence[GoogleCalendarPerson]) -> str:
    names = [_named(person).casefold() for person in people]
    open_tasks = await task_repository.list_open(user_id, limit=MEETING_TASKS_READ)
    return "\n".join(
        f"- {task.title}"
        for task in open_tasks
        if any(name in f"{task.title} {task.body or ''}".casefold() for name in names)
    )


async def _looked_up(person: GoogleCalendarPerson) -> str:
    """Return what the web says of someone from outside, by their name and company."""
    company = _domain(person.email or "")
    query = _named(person) if company in FREEMAIL_DOMAINS else f"{_named(person)} {company}"
    found = await perform_search(query, MEETING_PAGES_EACH)
    pages = "\n".join(f"  - {page.title}: {page.content} ({page.url})" for page in found.web)
    return f"- {query}\n{pages}" if pages else ""


async def _decide(wake: JobRun, facts: list[MeetingFacts]) -> list[MeetingBrief]:
    return list(await asyncio.gather(*(_brief(wake, each) for each in facts)))


async def _brief(wake: JobRun, facts: MeetingFacts) -> MeetingBrief:
    fence, meeting = untrusted_fence(), facts.meeting
    own_words = wake.task.body if wake.task.body and wake.task.body != MEETING_PREP_BODY else ""
    here = meeting.starts_at.astimezone(wake.zone)
    parts = [
        f"THE USER\n{wake.user.name or 'Unnamed'} <{wake.user.email}>",
        f"THE USER'S OWN WORDS ON THESE BRIEFINGS\n{own_words}" if own_words else "",
        f"THE MEETING\n{fence}\n{meeting.title}, {here:%A %d %B, %H:%M} for the user\n\n"
        f"{facts.known}\n{fence}",
    ]
    prompt = MEETING_BRIEF_PROMPT + "\n\n".join(part for part in parts if part)

    async def _held(answer: MeetingBrief) -> MeetingBrief | Rejected[MeetingBrief]:
        problems = brief_problems(answer, facts.known, has_own_words=bool(own_words))
        if not problems:
            return answer
        listed = "\n".join(f"- {problem}" for problem in problems)
        return Rejected(problems, MEETING_BRIEF_REJECTED.format(problems=listed))

    return await checked_structured_call(
        wake.task.user_id,
        prompt,
        CheckedCall(
            area="meeting_prep",
            name="brief",
            schema=MeetingBrief,
            label=MEETING_BRIEF_LABEL,
            attempts=_ATTEMPTS,
            check=_held,
            unreadable=lambda problems, reply: MEETING_BRIEF_UNREADABLE.format(
                problems="; ".join(problems), reply=reply
            ),
            salvage=None,
        ),
    )


def brief_problems(answer: MeetingBrief, known: str, *, has_own_words: bool) -> list[str]:
    """List what in a briefing does not hold."""
    words = len(answer.message.split())
    problems = [
        f"the link {link} is not in the facts"
        for link in _LINK.findall(answer.message)
        if link not in known
    ]
    if not words:
        problems.append("message is empty")
    if words > MEETING_BRIEF_MAX_WORDS:
        problems.append(f"message has {words} words, over {MEETING_BRIEF_MAX_WORDS}")
    if answer.work.strip() and not has_own_words:
        problems.append("the user asked for nothing beyond the briefing, so work is empty")
    return problems


@unit_of_work
async def _act(
    wake: JobRun, facts: list[MeetingFacts], briefs: list[MeetingBrief], _writer: Writer
) -> str:
    said = []
    for each, brief in zip(facts, briefs, strict=True):
        meeting = each.meeting
        words = "\n".join(part for part in (brief.message.strip(), joining(meeting)) if part)
        await owe_result(wake.task, [words], wake.message(words, about=meeting.occasion))
        said.append(words)
        if brief.work.strip():
            fence = untrusted_fence()
            left = MEETING_LEFT_OVER.format(
                work=brief.work.strip(), facts=f"{fence}\n{meeting.title}\n{each.known}\n{fence}"
            )
            await task_event_repository.answer(
                wake.task.user_id,
                wake.task.id,
                f"left_over:{meeting.occasion}",
                TaskAnswer(note=left, is_left_over=True),
                wake.now,
            )
    return "\n\n".join(said)


MEETING_PREP_JOB: Job[list[MeetingFacts], list[MeetingBrief]] = Job(
    name=JobName.MEETING_PREP, gather=_gather, decide=_decide, act=_act
)
