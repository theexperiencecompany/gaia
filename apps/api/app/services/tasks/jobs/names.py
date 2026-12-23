"""Which fixed job does a task's runs, told from its row alone; the jobs themselves sit on the agent stack."""

from enum import StrEnum

from app.models.external_ref_models import ExternalRefSource
from app.models.task_models import TaskDocument


class JobName(StrEnum):
    """A kind of task code does itself, with a model only for the judging and writing."""

    MAIL_THREAD = "mail_thread"
    INBOX_DESK = "inbox_desk"


_BY_SUBJECT: dict[ExternalRefSource, JobName] = {
    ExternalRefSource.GMAIL_THREAD: JobName.MAIL_THREAD,
    ExternalRefSource.INBOX_DESK: JobName.INBOX_DESK,
}


def job_name_of(task: TaskDocument) -> JobName | None:
    """Name the job that does a task's runs; None for one GAIA's agent does."""
    source = task.external_ref_source
    return _BY_SUBJECT.get(source) if source is not None else None
