"""unit-required: two repository writes on one path need a unit_of_work around them."""

from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
import unit_required

_REPOSITORIES = """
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

    async def purge(self, user_id):
        await self._run(text("DELETE FROM notes WHERE user_id = :u"))


note_repository = NotesRepository()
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
    files = _tree(tmp_path, "async def operation(note_id, user_id, flag):\n" + body)
    return [v.detail for v in unit_required.check(files)]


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
            "    try:\n        await note_repository.create(note_id)\n"
            "    except ValueError:\n        await note_repository.purge(user_id)\n        raise\n",
            id="compensating-delete",
        ),
        pytest.param(
            "    if flag:\n        await note_repository.archive(note_id)\n"
            "    await note_repository.purge(user_id)\n",
            id="optional-write-then-write",
        ),
    ],
)
def test_two_writes_on_one_path_outside_a_unit_are_flagged(tmp_path: Path, body: str) -> None:
    assert len(_flagged(tmp_path, body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "    async with unit_of_work():\n        await note_repository.create(note_id)\n"
            "        await note_repository.archive(note_id)\n",
            id="inside-a-unit",
        ),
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
    ],
)
def test_writes_that_cannot_land_half_way_are_clean(tmp_path: Path, body: str) -> None:
    assert _flagged(tmp_path, body) == []


def test_a_phased_function_is_exempt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(unit_required.PHASED, "services/notes_service.py::operation", "a reason")
    body = "    await note_repository.create(note_id)\n    await note_repository.archive(note_id)\n"
    assert _flagged(tmp_path, body) == []


def test_every_phased_exemption_names_a_function_that_exists() -> None:
    app = Path(__file__).resolve().parents[2] / "apps/api/app"
    for key in unit_required.PHASED:
        rel, function = key.split("::")
        source = (app / rel).read_text(encoding="utf-8")
        assert f"def {function}(" in source, key
