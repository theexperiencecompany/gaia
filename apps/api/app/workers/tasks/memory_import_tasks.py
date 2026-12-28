"""The background half of a memory import."""

from collections.abc import Mapping

from app.models.memory_models import ImportedMemories
from app.services.memory_import_service import run_memory_import
from shared.py.analytics.catalog.memory import MemoryImportSource
from shared.py.wide_events import MemoryContext, UserContext, log


async def import_memories(
    ctx: Mapping[str, object],  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    user_id: str,
    source: str,
    content: str,
) -> ImportedMemories:
    """Save what another assistant remembered about the user; the result is what changed."""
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
    return imported
