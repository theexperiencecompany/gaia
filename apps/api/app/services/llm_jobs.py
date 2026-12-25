"""Names the job a run's model calls are booked under, once, where the run starts."""

from typing import Final

from app.constants.briefing import BRIEFING_RHYTHM_TASK_KEYS
from app.constants.llm_ledger import LlmJob
from app.db.repositories.tasks import task_repository
from app.models.external_ref_models import ExternalRefSource

#: The calendar's system tasks are keyed "calendar:<what>".
_CALENDAR_KEY_PREFIX = "calendar:"

#: What a task is about decides its job; one about nothing outside is plain task work.
_JOB_BY_SOURCE: Final[dict[ExternalRefSource, LlmJob]] = {
    ExternalRefSource.GMAIL_THREAD: LlmJob.EMAIL_THREAD,
    ExternalRefSource.INBOX_DESK: LlmJob.INBOX_DESK,
    ExternalRefSource.MAIL_QUESTION: LlmJob.INBOX_DESK,
}


async def job_of_run(user_id: str | None, *, task_id: str | None) -> LlmJob:
    """Return the job of a run started on a task, or on none, which is a chat."""
    if task_id is None:
        return LlmJob.CHAT
    task = await task_repository.get(task_id, user_id=user_id) if user_id else None
    if task is None:
        return LlmJob.TASK
    if task.system_key is not None and task.system_key.startswith(_CALENDAR_KEY_PREFIX):
        return LlmJob.MEETING_PREP
    if task.system_key in BRIEFING_RHYTHM_TASK_KEYS:
        return LlmJob.BRIEF
    source = task.external_ref_source
    return LlmJob.TASK if source is None else _JOB_BY_SOURCE.get(source, LlmJob.TASK)
