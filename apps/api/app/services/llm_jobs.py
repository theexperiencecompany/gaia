"""Names the job a run's model calls are booked under, once, where the run starts."""

from typing import Final

from app.constants.briefing import DAILY_BRIEFING_WORKFLOW_KEY, WEEKLY_DIGEST_WORKFLOW_KEY
from app.constants.llm_ledger import LlmJob
from app.db.repositories.todos import todo_repository
from app.db.repositories.workflows import workflow_repository
from app.models.todo_models import ExternalRefSource

#: The calendar's system workflows are keyed "calendar:<what>".
_CALENDAR_KEY_PREFIX = "calendar:"
_BRIEF_KEYS = frozenset({DAILY_BRIEFING_WORKFLOW_KEY, WEEKLY_DIGEST_WORKFLOW_KEY})

#: What a tracked todo is about decides its job; one about nothing outside is plain todo work.
_JOB_BY_TODO_SOURCE: Final[dict[ExternalRefSource, LlmJob]] = {
    ExternalRefSource.GMAIL_THREAD: LlmJob.EMAIL_THREAD,
    ExternalRefSource.INBOX_DESK: LlmJob.INBOX_DESK,
    ExternalRefSource.DAY_REVIEW: LlmJob.DAY_REVIEW,
}


async def job_of_run(
    user_id: str | None, *, workflow_id: str | None, todo_id: str | None
) -> LlmJob:
    """Return the job of a run started on a workflow, a tracked todo, or neither, which is a chat."""
    if workflow_id:
        return await _workflow_job(user_id, workflow_id)
    if todo_id:
        return await _todo_job(user_id, todo_id)
    return LlmJob.CHAT


async def _workflow_job(user_id: str | None, workflow_id: str) -> LlmJob:
    workflow = await workflow_repository.get_for_user(workflow_id, user_id) if user_id else None
    key = workflow.system_workflow_key if workflow else None
    if key is not None and key.startswith(_CALENDAR_KEY_PREFIX):
        return LlmJob.MEETING_PREP
    return LlmJob.BRIEF if key in _BRIEF_KEYS else LlmJob.WORKFLOW


async def _todo_job(user_id: str | None, todo_id: str) -> LlmJob:
    todo = await todo_repository.get(todo_id, user_id=user_id) if user_id else None
    source = todo.external_ref.source if todo and todo.external_ref else None
    return _JOB_BY_TODO_SOURCE.get(source, LlmJob.TODO) if source else LlmJob.TODO
