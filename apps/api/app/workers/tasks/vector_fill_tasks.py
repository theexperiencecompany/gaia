"""Hourly catch-up that gives every memory, episode, chat, task, canvas, file and published integration a vector.

A vector goes missing when the release that wrote the row predates the pgvector write path
(the deploy window) or when an embed write failed and was left for repair. The fill is idempotent
and writes nothing when nothing is missing.
"""

from app.constants.log_tags import LogTag
from app.db.vector.fill import fill_user_vectors
from app.db.vector.memory_fill import fill_memory_vectors
from app.memory.chat_index import index_missing_chats
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def fill_missing_vectors(_ctx: ArqJobContext) -> str:
    """Embed and write every missing memory and user-data vector under the active model."""
    memories = await fill_memory_vectors(apply=True, only_missing=True)
    user_data = await fill_user_vectors(apply=True, only_missing=True)
    written = {name: tally.written for name, tally in (memories | user_data.tallies).items()}
    written["passages"] = await index_missing_chats()
    log.set(memory_fill=written)
    log.info(f"{LogTag.WORKER} missing vectors filled", **written)
    return " ".join(f"{name}={count}" for name, count in written.items())
