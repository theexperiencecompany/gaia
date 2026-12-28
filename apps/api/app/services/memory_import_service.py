"""Bring over what another assistant (ChatGPT, Claude) remembers about the user.

The user pastes that assistant's own list; a background job reads it in parts,
because a long list handed to one extraction comes back with facts missing. An
import is only its ARQ job: how it ended is the job's result, so nothing is stored.
"""

from uuid import UUID, uuid4

from arq.jobs import Job, JobStatus

from app.constants.memory import (
    MEMORY_IMPORT_MAX_CHARS,
    MEMORY_IMPORT_PART_CHARS,
    MEMORY_IMPORT_TASK,
    MemoryImportStatus,
    MemorySourceType,
)
from app.db.repositories.users import user_repository
from app.memory.engine import memory_engine
from app.models.memory_models import (
    ImportedMemories,
    ImportMemoriesRequest,
    MemoryImportResponse,
)
from app.services.analytics_service import capture
from app.services.files.file_utils import chunk_markdown
from app.utils.errors import create_error
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from app.workers.task_envelope import OWNER_LEAVING_RESULT
from shared.py.analytics import UserId
from shared.py.analytics.catalog.memory import MemoryImported, MemoryImportSource

_EXTRACTION_HINTS = (
    "This is not a conversation. It is the list of what another AI assistant remembers "
    "about the user, which the user pasted so you know it too. Whatever it calls them "
    '("User", "you", "I", their name), every line is about the user and first-hand. '
    "Go line by line and extract every fact: leaving one out loses it for good. "
    "Instructions to that assistant about how to answer or behave are the user's standing "
    "preferences: write each as what they want from an answer ('Sam wants answers without "
    "emojis', not 'Sam does not use emojis') and leave that assistant's name out. A date at "
    "the start of a line is when it was noted, not when it happened. Nothing here happened "
    "today: emit no episode entries and no agenda updates."
)


def _job_id(user_id: str, import_id: UUID) -> str:
    # The user is part of the id, so nobody can ask about another person's import.
    return f"{MEMORY_IMPORT_TASK}:{user_id}:{import_id}"


async def start_memory_import(user_id: str, request: ImportMemoriesRequest) -> MemoryImportResponse:
    """Queue the import of a pasted list; a 422 says so when it is too long for one."""
    if len(request.content) > MEMORY_IMPORT_MAX_CHARS:
        raise create_error(
            message="That list is too long to import in one go. Import it in two halves.",
            fix=f"Paste at most {MEMORY_IMPORT_MAX_CHARS} characters at a time",
            status_code=422,
        )
    import_id = uuid4()
    pool = await RedisPoolManager.get_pool()
    await enqueue_worker_job(
        pool,
        MEMORY_IMPORT_TASK,
        user_id,
        request.source.value,
        request.content,
        _job_id=_job_id(user_id, import_id),
    )
    return MemoryImportResponse(import_id=import_id, status=MemoryImportStatus.RUNNING)


async def get_memory_import(user_id: str, import_id: UUID) -> MemoryImportResponse:
    """How far the user's import has got; 404 once its result has expired."""
    job = Job(_job_id(user_id, import_id), redis=await RedisPoolManager.get_pool())
    # The status first: a job that ends between the two reads has its result by then.
    status = await job.status()
    ended = await job.result_info()
    if ended is None:
        if status is JobStatus.not_found:
            raise create_error(
                message="That import is no longer available",
                fix="Look through your memories, or import the list again",
                status_code=404,
            )
        return MemoryImportResponse(import_id=import_id, status=MemoryImportStatus.RUNNING)
    if not ended.success or ended.result == OWNER_LEAVING_RESULT:
        return MemoryImportResponse(import_id=import_id, status=MemoryImportStatus.FAILED)
    imported = ImportedMemories.model_validate(ended.result)
    return MemoryImportResponse(
        import_id=import_id,
        status=MemoryImportStatus.DONE,
        added=imported.added,
        updated=imported.updated,
    )


async def run_memory_import(
    user_id: str, source: MemoryImportSource, content: str
) -> ImportedMemories:
    """Read the pasted list into the user's memory: every part at once, then saved together.

    Safe to run again after it failed: what is already saved comes back a duplicate.
    """
    user = await user_repository.get(user_id)
    retained = await memory_engine.retain(
        user_id,
        [
            {"role": "user", "content": part}
            for part in chunk_markdown(content, max_chunk_chars=MEMORY_IMPORT_PART_CHARS)
        ],
        source_type=MemorySourceType.MANUAL,
        user_name=user.name if user else None,
        extraction_hints=_EXTRACTION_HINTS,
        read_apart=True,
    )
    imported = ImportedMemories(added=retained.new, updated=retained.updated + retained.extended)
    capture(
        UserId(user_id),
        MemoryImported(source=source, added_count=imported.added, updated_count=imported.updated),
    )
    return imported
