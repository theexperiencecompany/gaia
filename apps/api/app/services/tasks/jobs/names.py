"""Which fixed job does a task's runs, told from its row alone; the jobs themselves sit on the agent stack."""

from enum import StrEnum

from app.constants.meetings import (
    MEETING_PREP_KEY,
    MEETING_REMINDER_BODY,
    MEETING_REMINDER_KEY,
)
from app.models.external_ref_models import ExternalRefSource
from app.models.task_models import TaskDocument


class JobName(StrEnum):
    """A kind of task code does itself, with a model only for the judging and writing."""

    MAIL_THREAD = "mail_thread"
    INBOX_DESK = "inbox_desk"
    SAME_QUESTION = "same_question"
    MEETING_PREP = "meeting_prep"
    MEETING_REMINDER = "meeting_reminder"


_BY_SUBJECT: dict[ExternalRefSource, JobName] = {
    ExternalRefSource.GMAIL_THREAD: JobName.MAIL_THREAD,
    ExternalRefSource.INBOX_DESK: JobName.INBOX_DESK,
    ExternalRefSource.MAIL_QUESTION: JobName.SAME_QUESTION,
}


_BY_KEY: dict[str, JobName] = {
    MEETING_PREP_KEY: JobName.MEETING_PREP,
    MEETING_REMINDER_KEY: JobName.MEETING_REMINDER,
}


def job_name_of(task: TaskDocument) -> JobName | None:
    """Name the job that does a task's runs; None for one GAIA's agent does."""
    if task.external_ref_source is not None:
        return _BY_SUBJECT.get(task.external_ref_source)
    if task.system_key == MEETING_REMINDER_KEY and task.body != MEETING_REMINDER_BODY:
        # Code writes the one form; a user with words of their own on it has them read.
        return None
    return _BY_KEY.get(task.system_key) if task.system_key is not None else None
