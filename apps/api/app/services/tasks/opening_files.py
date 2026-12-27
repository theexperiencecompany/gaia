"""Opening a file of what a task asks, for the user or for whoever holds a link from a message.

A file opens only while the ask that carries it waits for the user, and only by its id on that
very ask: nothing else of theirs is reached through it.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from app.constants.ask_files import FILE_WORDS_MAX_CHARS, FILES_READ_TO_ANSWER, PAGES_AT_ONCE
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.task_asks import task_ask_repository
from app.models.ask_file_models import AskFile
from app.models.task_models import TaskAsk
from app.services.files.look import pictures, words_in
from app.services.hil.call_files import call_of, source_of
from app.services.tasks.ask_files import left_out_of
from app.services.tasks.asks import asks_of
from app.services.tasks.errors import file_not_there
from app.services.tasks.made_files import read_made
from app.utils.errors import AppError
from app.utils.general_utils import clip_text
from shared.py.wide_events import log


@dataclass(frozen=True, slots=True)
class OpenedFile:
    """A file of an ask with its bytes."""

    file: AskFile
    data: bytes


async def open_file(user_id: str, task_id: str, file_id: str) -> OpenedFile:
    """Return a file of what a task asks right now; raise for any other, whoever's it is."""
    ask = (await asks_of(user_id, datetime.now(UTC))).get(task_id)
    if ask is None:
        raise file_not_there()
    file = next((each for each in files_on(ask) if each.id == file_id and each.can_open), None)
    if file is None:
        raise file_not_there()
    try:
        return OpenedFile(file, await _bytes_of(user_id, task_id, file_id))
    except (LookupError, ValueError, OSError) as gone:
        raise file_not_there() from gone


def files_on(ask: TaskAsk) -> list[AskFile]:
    """Return every file an ask shows: what GAIA made, and what its calls would send."""
    return [*ask.files, *(file for action in ask.actions for file in action.files)]


async def words_of(user_id: str, task_id: str, files: Sequence[AskFile]) -> str:
    """Return what is written in the files of an ask, each under its name; one nobody can read by its name alone."""
    read = files[:FILES_READ_TO_ANSWER]
    said = await asyncio.gather(*(_words_of(user_id, task_id, file) for file in read))
    said += [None] * (len(files) - len(read))
    return "\n\n".join(
        f"{file.name}:\n{words}" if words else f"{file.name}: (nothing in it could be read)"
        for file, words in zip(files, said, strict=True)
    )


async def _words_of(user_id: str, task_id: str, file: AskFile) -> str | None:
    if not file.can_open or file.artifact is not None:
        return None
    try:
        data = await _bytes_of(user_id, task_id, file.id)
    except (LookupError, ValueError, OSError, AppError) as gone:
        log.warning("ask_file.not_read", error_type=type(gone).__name__)
        return None
    return clip_text(await words_in(file.name, file.type, data) or "", FILE_WORDS_MAX_CHARS)


async def _bytes_of(user_id: str, task_id: str, file_id: str) -> bytes:
    approval_id, _, _ = file_id.partition(".")
    row = await approval_ledger_repository.get_by_approval_id(approval_id)
    if row is not None and row.user_id == user_id:
        [own_id] = left_out_of(approval_id, [file_id])
        return await source_of(user_id, call_of(row)).read(own_id)
    kept = await task_ask_repository.get(task_id, user_id=user_id)
    made = next((each for each in kept.files if each.id == file_id), None) if kept else None
    if made is None:
        raise LookupError(file_id)
    return await read_made(user_id, made)


async def pages_of(user_id: str, task_id: str, file_id: str, most: int) -> list[str]:
    """Return a file of what a task asks as pictures of its first pages."""
    opened = await open_file(user_id, task_id, file_id)
    return await pictures(opened.file.render, opened.data, min(most, PAGES_AT_ONCE))
