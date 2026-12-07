from app.constants.memory import MemorySourceType
from app.memory.engine import memory_engine
from app.memory.ingestion import RetainedMemory
from app.services.analytics_service import capture
from shared.py.analytics import UserId
from shared.py.analytics.catalog.memory import MemoryCreated


async def add_user_memory(
    user_id: str,
    content: str,
    *,
    category_path: str | None = None,
    source_type: MemorySourceType,
) -> RetainedMemory:
    """Store one memory the user asked to keep and count it; the add_memory agent tool is not counted."""
    retained = await memory_engine.retain_single(
        user_id, content, category_path=category_path, source_type=source_type
    )
    capture(UserId(user_id), MemoryCreated())
    return retained
