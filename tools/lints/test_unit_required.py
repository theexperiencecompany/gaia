"""unit-required: repository writes a function reaches with no slow call between them need one unit_of_work."""

from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
import unit_required

_REPOSITORIES = """
from sqlalchemy import update as sql_update


class PostgresRepository:
    async def _insert(self, doc):
        return await self._one(pg_insert(self._table).values(doc))

    async def create(self, doc):
        return await self._insert(doc)


class NotesRepository(PostgresRepository):
    async def get(self, note_id):
        return await self._one(select(self._table))

    async def archive(self, note_id):
        await self._run(update(self._table).values(archived=True))

    async def rename(self, note_id, title):
        await self._run(sql_update(self._table).values(title=title))

    async def purge(self, user_id):
        await self._run(text("DELETE FROM notes WHERE user_id = :u"))


note_repository = NotesRepository()
"""

_HELPERS = """
import asyncio
from abc import ABC, abstractmethod

from e2b import AsyncSandbox
import httpx

from app.db.repositories.errors import RepositoryError
from app.db.repositories.notes import note_repository
from app.db.unit_of_work import unit_of_work


async def save(note_id):
    await note_repository.create(note_id)


@unit_of_work
async def save_both(note_id):
    await note_repository.create(note_id)
    await note_repository.archive(note_id)


async def fetch(url):
    return await httpx.get(url)


async def fetch_then_save(note_id):
    await fetch(note_id)
    await note_repository.create(note_id)


Box: TypeAlias = AsyncSandbox | NoteStore


class Store(ABC):
    @abstractmethod
    async def keep(self, note_id): ...


class NoteStore(Store):
    async def keep(self, note_id):
        await fetch(note_id)

"""


def _tree(tmp_path: Path, service: str) -> list[Path]:
    repos = tmp_path / "app/db/repositories/notes.py"
    repos.parent.mkdir(parents=True)
    repos.write_text(_REPOSITORIES, encoding="utf-8")
    path = tmp_path / "app/services/notes_service.py"
    path.parent.mkdir(parents=True)
    path.write_text(service, encoding="utf-8")
    return [path]


def _flagged(tmp_path: Path, body: str) -> list[str]:
    source = (
        _HELPERS
        + "async def operation(note_id, user_id, flag, pool, store: Store, box: Box):\n"
        + body
    )
    return [v.detail for v in unit_required.check(_tree(tmp_path, source))]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "    await note_repository.create(note_id)\n    await note_repository.archive(note_id)\n",
            id="inherited-and-own-writes",
        ),
        pytest.param(
            "    await note_repository.archive(note_id)\n    await note_repository.purge(user_id)\n",
            id="raw-sql-write",
        ),
        pytest.param(
            "    await note_repository.archive(note_id)\n    await note_repository.rename(note_id, 't')\n",
            id="aliased-sql-builder",
        ),
        pytest.param(
            "    if flag:\n        await note_repository.archive(note_id)\n"
            "    await note_repository.purge(user_id)\n",
            id="optional-write-then-write",
        ),
        pytest.param(
            "    await save(note_id)\n    await note_repository.archive(note_id)\n",
            id="through-a-helper",
        ),
        pytest.param(
            "    await save_both(note_id)\n    await save(note_id)\n",
            id="a-unit-then-a-helper-write",
        ),
        pytest.param(
            "    try:\n        await note_repository.create(note_id)\n"
            "    finally:\n        await note_repository.purge(user_id)\n",
            id="write-then-finally-write",
        ),
        pytest.param(
            "    try:\n        await note_repository.create(note_id)\n"
            "    except ValueError:\n        raise\n    await note_repository.archive(note_id)\n",
            id="a-handler-that-re-raises-is-no-boundary",
        ),
        pytest.param(
            "    await fetch(note_id)\n    await note_repository.create(note_id)\n"
            "    await note_repository.archive(note_id)\n",
            id="a-slow-call-before-both-writes",
        ),
    ],
)
def test_writes_with_nothing_slow_between_them_outside_a_unit_are_flagged(
    tmp_path: Path, body: str
) -> None:
    assert len(_flagged(tmp_path, body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "    @unit_of_work\n    async def both():\n        await note_repository.create(note_id)\n"
            "        await save(note_id)\n\n    await both()\n",
            id="inside-a-unit",
        ),
        pytest.param("    await save_both(note_id)\n", id="a-helper-that-holds-its-own-unit"),
        pytest.param(
            "    if flag:\n        await note_repository.archive(note_id)\n"
            "    else:\n        await note_repository.purge(user_id)\n",
            id="exclusive-arms",
        ),
        pytest.param(
            "    if flag:\n        await note_repository.archive(note_id)\n        return\n"
            "    await note_repository.purge(user_id)\n",
            id="early-return",
        ),
        pytest.param(
            "    for n in note_id:\n        await note_repository.archive(n)\n",
            id="one-write-per-item",
        ),
        pytest.param(
            "    await note_repository.get(note_id)\n    await note_repository.archive(note_id)\n",
            id="read-then-write",
        ),
        pytest.param(
            "    await note_repository.create(note_id)\n    await fetch(note_id)\n"
            "    await note_repository.archive(note_id)\n",
            id="slow-call-between",
        ),
        pytest.param(
            "    await note_repository.create(note_id)\n    await box.commands.run('ls')\n"
            "    await note_repository.archive(note_id)\n",
            id="a-call-on-a-parameter-typed-as-a-slow-client-between",
        ),
        pytest.param(
            "    await note_repository.create(note_id)\n    await fetch_then_save(note_id)\n",
            id="a-helper-that-may-wait-on-slow-work",
        ),
        pytest.param(
            "    await note_repository.create(note_id)\n    await store.keep(note_id)\n"
            "    await note_repository.archive(note_id)\n",
            id="slow-through-the-override-of-an-abstract-method",
        ),
        pytest.param(
            "    await note_repository.create(note_id)\n    await pool.enqueue_job('x', note_id)\n"
            "    await note_repository.archive(note_id)\n",
            id="job-enqueue-between",
        ),
        pytest.param(
            "    try:\n        await note_repository.create(note_id)\n"
            "    except RepositoryError:\n        pass\n    await note_repository.archive(note_id)\n",
            id="a-recovered-write-commits-alone",
        ),
        pytest.param(
            "    await note_repository.create(note_id)\n    asyncio.create_task(save(note_id))\n",
            id="a-coroutine-handed-off",
        ),
        pytest.param(
            "    await note_repository.create(note_id)\n    await asyncio.sleep(1)\n"
            "    await note_repository.archive(note_id)\n",
            id="sleep-between",
        ),
    ],
)
def test_writes_that_commit_together_or_across_a_slow_call_are_clean(
    tmp_path: Path, body: str
) -> None:
    assert _flagged(tmp_path, body) == []


def test_an_unawaited_slow_call_is_no_boundary(tmp_path: Path) -> None:
    body = (
        "    await note_repository.create(note_id)\n    client = httpx.AsyncClient()\n"
        "    await note_repository.archive(note_id)\n"
    )
    assert len(_flagged(tmp_path, body)) == 1


def test_the_finding_names_both_writes_and_the_fix(tmp_path: Path) -> None:
    files = _tree(
        tmp_path,
        _HELPERS
        + "async def operation(note_id):\n    await save(note_id)\n"
        + "    await note_repository.archive(note_id)\n",
    )
    [violation] = unit_required.check(files)
    assert "operation() reaches repository writes" in violation.detail
    assert "(save, note_repository.archive)" in violation.detail
    assert "unit_of_work" in violation.fix
