"""The background half of a memory import."""

from collections.abc import Mapping
from dataclasses import replace

from app.constants.timeline import Why
from app.models.timeline_models import Outcome, done, nothing
from app.services.memory_import_service import run_memory_import
from shared.py.analytics.catalog.memory import MemoryImportSource
from shared.py.wide_events import MemoryContext, UserContext, log


async def import_memories(
    ctx: Mapping[str, object],  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    user_id: str,
    source: str,
    content: str,
) -> Outcome:
    """Save what another assistant remembered about the user; the job's result is what changed."""
    log.set(
        user=UserContext(id=user_id),
        memory=MemoryContext(operation="import", content_length=len(content)),
    )
    imported = await run_memory_import(user_id, MemoryImportSource(source), content)
    log.set(
        memory=MemoryContext(
            operation="import",
            new_count=imported.added,
            updated_count=imported.updated,
            result_count=imported.added + imported.updated,
            success=True,
        )
    )
    counts = imported.model_dump()
    changed = done(**counts) if any(counts.values()) else nothing(Why.NOTHING_NEW)
    return replace(changed, returned=imported)
