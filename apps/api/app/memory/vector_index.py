"""The fast lane's hosted-model vectors for each new memory, where the deployment embeds with another model.

On GAIA Cloud the memory embedder is the hosted model, so ingestion already wrote
these vectors; on a self-host with an OpenAI key, memories are embedded twice:
locally for deep recall, hosted for the fast lane.
"""

from collections.abc import Sequence
import uuid

from app.constants.memory import MEMORY_VECTOR_MODEL
from app.memory import hosted_embeddings, vector_store
from app.memory.embeddings import active_model
from shared.py.wide_events import log


async def index_memories(user_id: str, memories: Sequence[tuple[uuid.UUID, str]]) -> None:
    """Store hosted-model vectors for freshly written memories the active model did not cover.

    The memory rows are already committed and stay the source of truth, so a
    failure here is logged and left for reembed_memories, which fills every live
    memory without a vector, rather than failing the write that produced it.
    """
    if (
        not memories
        or active_model().name == MEMORY_VECTOR_MODEL
        or not hosted_embeddings.configured()
    ):
        return
    try:
        vectors = await hosted_embeddings.embed_documents([content for _, content in memories])
        await vector_store.upsert_memories(
            user_id,
            MEMORY_VECTOR_MODEL,
            [(memory_id, vector) for (memory_id, _), vector in zip(memories, vectors, strict=True)],
        )
    except Exception as e:
        log.error(
            "Indexing memory vectors failed; reembed_memories repairs it",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
            memory_count=len(memories),
        )
