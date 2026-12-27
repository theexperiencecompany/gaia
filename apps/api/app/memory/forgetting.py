"""Forget a subject: every note, past message and journal line that gives it away.

One fact ends up in several places, and a person names what they mean, not where it is kept.
Search proposes what may state it, a model call picks what does, and only that goes: the rest
of the chat stays searchable.
"""

import asyncio
from collections.abc import Hashable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import TypeVar

from app.constants.memory import (
    FORGET_CANDIDATES,
    FORGET_MIN_SIMILARITY,
    FORGET_SHOWN_CHARS,
    MEMORY_WRITE_LOCK_KEY,
)
from app.db.vector import memory_chats, memory_vectors
from app.db.vector.memory_chats import PassageSearch
from app.embeddings.engine import active_model, embed_query
from app.memory import pg_store
from app.memory.chat_index import index_missing_chats
from app.memory.consolidation import consolidate_pending
from app.memory.context import invalidate_user_memory_caches
from app.memory.extraction import pick_revealing
from app.memory.locks import memory_lock
from app.memory.management import retire_memory
from app.memory.user_time import local_today
from app.utils.background_tasks import IfCut, spawn_background_task
from app.utils.errors import AppError
from shared.py.wide_events import log

#: What a memory records when the user had it forgotten, unlike the engine's own reasons.
FORGOTTEN_BY_USER = "user_asked"

_Key = TypeVar("_Key", bound=Hashable)


class ForgettingUnavailableError(AppError):
    """No model could say what gives the subject away, so nothing was forgotten."""

    def __init__(self) -> None:
        super().__init__(
            message="Nothing was forgotten: what to forget could not be worked out just now.",
            why="The model that reads the candidates did not answer.",
            fix="Tell the user it did not work, and try once more.",
            status_code=503,
        )


@dataclass(frozen=True)
class Forgotten:
    """How much gave the subject away, and is gone."""

    notes: int = 0
    exchanges: int = 0
    journal_lines: int = 0

    def __bool__(self) -> bool:
        return bool(self.notes or self.exchanges or self.journal_lines)


async def forget_about(user_id: str, subject: str) -> Forgotten:
    """Forget what gives a subject away, wherever memory keeps it."""
    # People ask seconds after saying it: only what is indexed can be found and marked.
    await index_missing_chats(user_id)
    vector = await embed_query(subject)
    # Marked first: what is still being learned from these exchanges is then never stored. What
    # was stored before that is found once its writer lets go of the lock.
    exchanges, days = await _forget_exchanges(user_id, subject, vector)
    async with memory_lock(MEMORY_WRITE_LOCK_KEY.format(user_id=user_id)).hold():
        lines = await _forget_journal(user_id, subject, days | {await local_today(user_id)})
        notes = await _forget_notes(user_id, subject, vector)
    await invalidate_user_memory_caches(user_id)
    # Every prompt quotes the core documents: the usual wait for more changes is too long here.
    spawn_background_task(
        consolidate_pending(user_id), name="memory_forget_consolidation", if_cut=IfCut.LOST
    )
    return Forgotten(notes, exchanges, lines)


async def _forget_exchanges(
    user_id: str, subject: str, vector: list[float]
) -> tuple[int, set[date]]:
    """Forget the exchanges that give it away; return how many, and the days they were on."""
    near = PassageSearch(FORGET_CANDIDATES, min_similarity=FORGET_MIN_SIMILARITY)
    model = active_model().name
    said, whole = await asyncio.gather(
        memory_chats.nearest_said(user_id, model, vector, near),
        memory_chats.nearest_exchanges(user_id, model, vector, near),
    )
    # The message, where it came close, shows the sentence that did.
    found = {(passage.chat[0], passage.seq): passage for passage in [*whole, *said]}
    revealing = await _revealing(
        user_id,
        subject,
        {exchange: passage.excerpt(FORGET_SHOWN_CHARS) for exchange, passage in found.items()},
    )
    await memory_chats.forget_exchanges(user_id, revealing)
    return len(revealing), {found[exchange].chat[1] for exchange in revealing}


async def _forget_journal(user_id: str, subject: str, days: set[date]) -> int:
    lines = dict(await pg_store.get_journal_lines(user_id, days))
    revealing = await _revealing(user_id, subject, lines)
    await pg_store.delete_journal_lines(user_id, revealing)
    return len(revealing)


async def _forget_notes(user_id: str, subject: str, vector: list[float]) -> int:
    near = await memory_vectors.nearest_memories(
        user_id,
        active_model().name,
        vector,
        FORGET_CANDIDATES,
        min_similarity=FORGET_MIN_SIMILARITY,
    )
    revealing = await _revealing(user_id, subject, {str(note.id): note.content for note, _ in near})
    for note in revealing:
        await retire_memory(user_id, note, FORGOTTEN_BY_USER)
    return len(revealing)


async def _revealing(user_id: str, subject: str, records: Mapping[_Key, str]) -> list[_Key]:
    if not records:
        return []
    keys = list(records)
    picked = await pick_revealing(subject, [records[key] for key in keys], user_id=user_id)
    if picked is None:
        raise ForgettingUnavailableError
    return [keys[number - 1] for number in sorted(set(picked)) if 0 < number <= len(keys)]


async def forget_memory(user_id: str, memory_id: str) -> bool:
    """Forget one memory now, and in the background all else that gives it away; False when unknown."""
    memory = await pg_store.get_memory(memory_id, user_id)
    if memory is None or not await retire_memory(user_id, memory_id, FORGOTTEN_BY_USER):
        return False
    spawn_background_task(
        _forget_elsewhere(user_id, memory.content, memory.source_conversation_id),
        name="memory_forget_elsewhere",
        if_cut=IfCut.LOST,
    )
    return True


async def _forget_elsewhere(user_id: str, subject: str, source: str | None) -> None:
    try:
        await forget_about(user_id, subject)
    except ForgettingUnavailableError:
        # The user was told it is gone: better the whole chat it came from than still quoting it.
        log.warning("memory_forgot_whole_chat", user_id=user_id, known_source=source is not None)
        if source:
            await memory_chats.forget_chats(user_id, source)
