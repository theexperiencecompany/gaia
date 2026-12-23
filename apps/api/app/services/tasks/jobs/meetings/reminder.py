"""A heads-up before a meeting: its title, its time and where to join, written by code."""

from datetime import tzinfo

from app.db.unit_of_work import unit_of_work
from app.services.tasks.engine.delivering import owe_result
from app.services.tasks.jobs.meetings.reading import Meeting, meetings_of
from app.services.tasks.jobs.names import JobName
from app.services.tasks.jobs.shape import Job, JobRun, Nothing, Writer

NOTHING_STARTS = "The meeting was cancelled or moved"


async def _gather(wake: JobRun) -> list[Meeting] | Nothing:
    return await meetings_of(wake) or Nothing(NOTHING_STARTS)


async def _decide(wake: JobRun, meetings: list[Meeting]) -> list[tuple[Meeting, str]]:
    """Write each reminder; nothing about one needs judging, so no model is asked."""
    return [(meeting, reminder(meeting, wake.zone)) for meeting in meetings]


def reminder(meeting: Meeting, zone: tzinfo) -> str:
    """Write the heads-up, on the user's clock."""
    at = f"{meeting.starts_at.astimezone(zone):%I:%M %p}".removeprefix("0")
    return "\n".join(line for line in (f"{meeting.title} · {at}", joining(meeting)) if line)


def joining(meeting: Meeting) -> str:
    """Say how to get there: a link to join, or the place."""
    if not meeting.where:
        return ""
    return f"Join: {meeting.where}" if "://" in meeting.where else f"At: {meeting.where}"


@unit_of_work
async def _act(
    wake: JobRun, _meetings: list[Meeting], reminders: list[tuple[Meeting, str]], _writer: Writer
) -> str:
    for meeting, words in reminders:
        await owe_result(wake.task, [words], wake.message(words, about=meeting.occasion))
    return "\n".join(words for _, words in reminders)


MEETING_REMINDER_JOB: Job[list[Meeting], list[tuple[Meeting, str]]] = Job(
    name=JobName.MEETING_REMINDER, gather=_gather, decide=_decide, act=_act
)
