"""work_artifacts against real Postgres and a real artifacts/ tree: the cards a finished work's files get."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from datetime import datetime
import errno
import os
from pathlib import Path

import pytest
from tests.helpers import captured_wide_event
from tests.unit.services.conversation.test_conversation_log_contract import UID

from app.constants.chat import ARTIFACT_CARD
from app.db.repositories.conversations import conversation_repository
from app.services.conversation.work_artifacts import (
    adopt_existing_artifacts,
    reconcile_artifacts,
)
from app.services.storage import JuiceFSUnavailable
from app.services.storage.sessions import artifacts as artifacts_module
from app.services.storage.workspace_path import WorkspacePath
from shared.py.conversation_wire import ToolDataEntry


@pytest.fixture
def session_base(tmp_path: Path, conversation: str) -> Callable[[str, str], WorkspacePath]:
    """Point the conversation's session dir at a temp dir; any other session resolves to an empty one."""
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "artifacts").mkdir(parents=True)
    (tmp_path / "artifacts").mkdir()

    def resolve(user_id: str, conversation_id: str) -> WorkspacePath:
        own = (user_id, conversation_id) == (UID, conversation)
        return WorkspacePath(tmp_path if own else elsewhere)

    return resolve


@pytest.fixture
def tree(
    session_base: Callable[[str, str], WorkspacePath],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Path:
    """Install the temp-dir session resolver and return the conversation's artifacts/ dir."""
    monkeypatch.setattr(artifacts_module, "session_base", session_base)
    return tmp_path / "artifacts"


def _write(tree: Path, name: str, body: str, mtime: float) -> None:
    (tree / name).write_text(body)
    os.utime(tree / name, (mtime, mtime))


def _shown(cards: tuple[ToolDataEntry, ...], conversation: str) -> list[tuple[str, str]]:
    assert all(card["tool_name"] == ARTIFACT_CARD for card in cards)
    assert all(card["data"]["session_id"] == conversation for card in cards)
    return [(card["data"]["event"], card["data"]["path"]) for card in cards]


def _carded(path: str) -> ToolDataEntry:
    return ToolDataEntry(tool_name=ARTIFACT_CARD, data={"event": "upsert", "path": path})


def _offline_session_base(_user_id: str, _conversation_id: str) -> WorkspacePath:
    raise JuiceFSUnavailable("mount missing")


class _FlakyScan:
    """Make os.scandir fail on demand, to model a transient read error on the session tree."""

    def __init__(self) -> None:
        self.failing = False
        self._real = os.scandir

    def __call__(self, folder: int) -> AbstractContextManager[Iterable[os.DirEntry[str]]]:
        if self.failing:
            raise OSError(errno.EIO, "Input/output error")
        return self._real(folder)


async def test_a_file_no_tool_carded_gets_a_card_once(conversation: str, tree: Path) -> None:
    _write(tree, "report.csv", "a,b", 1_000.0)

    assert _shown(await reconcile_artifacts(UID, conversation, []), conversation) == [
        ("upsert", "report.csv")
    ]
    assert await reconcile_artifacts(UID, conversation, []) == ()
    [registered] = await conversation_repository.list_artifacts(conversation, user_id=UID)
    assert (
        registered["path"],
        registered["mtime"],
        registered["size_bytes"],
        registered["content_type"],
    ) == ("report.csv", 1_000.0, 3, "text/csv")
    assert datetime.fromisoformat(registered["updated_at"]).tzinfo is not None


async def test_an_unchanged_file_keeps_its_registry_entry(conversation: str, tree: Path) -> None:
    _write(tree, "report.csv", "a,b", 1_000.0)
    await reconcile_artifacts(UID, conversation, [])
    stored = await conversation_repository.list_artifacts(conversation, user_id=UID)

    await reconcile_artifacts(UID, conversation, [])

    assert await conversation_repository.list_artifacts(conversation, user_id=UID) == stored


async def test_offline_storage_reconciles_nothing_and_says_so(
    conversation: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(artifacts_module, "session_base", _offline_session_base)

    async with captured_wide_event() as event:
        assert await reconcile_artifacts(UID, conversation, []) == ()
    assert event["warnings"] == [
        {
            "msg": "workspace storage offline; artifacts not reconciled",
            "conversation_id": conversation,
            "error_type": "JuiceFSUnavailable",
        }
    ]


async def test_a_file_the_work_already_carded_is_registered_but_not_carded_twice(
    conversation: str, tree: Path
) -> None:
    _write(tree, "chart.png", "png", 1_000.0)

    assert await reconcile_artifacts(UID, conversation, [_carded("chart.png")]) == ()
    assert await reconcile_artifacts(UID, conversation, []) == ()


async def test_a_file_changed_after_its_run_is_carded_again(conversation: str, tree: Path) -> None:
    _write(tree, "notes.md", "v1", 1_000.0)
    await reconcile_artifacts(UID, conversation, [])

    _write(tree, "notes.md", "v2 longer", 2_000.0)

    assert _shown(await reconcile_artifacts(UID, conversation, []), conversation) == [
        ("upsert", "notes.md")
    ]
    [registered] = await conversation_repository.list_artifacts(conversation, user_id=UID)
    assert (registered["mtime"], registered["size_bytes"]) == (2_000.0, 9)


async def test_a_deleted_file_gets_a_remove_card_and_leaves_the_registry(
    conversation: str, tree: Path
) -> None:
    _write(tree, "draft.txt", "x", 1_000.0)
    _write(tree, "final.txt", "y", 1_000.0)
    await reconcile_artifacts(UID, conversation, [])

    (tree / "draft.txt").unlink()

    assert _shown(await reconcile_artifacts(UID, conversation, []), conversation) == [
        ("remove", "draft.txt")
    ]
    registry = await conversation_repository.list_artifacts(conversation, user_id=UID)
    assert [entry["path"] for entry in registry] == ["final.txt"]


async def test_recreated_doc_adopts_old_files_without_resending_them(
    conversation: str, tree: Path
) -> None:
    """Recreated doc: old files are adopted silently, new files still card once."""
    _write(tree, "old-report.csv", "a,b", 1_000.0)
    assert _shown(await reconcile_artifacts(UID, conversation, []), conversation) == [
        ("upsert", "old-report.csv")
    ]

    # Simulate the doc recreation: same conversation id, empty registry, files persist.
    await conversation_repository.set_artifacts(conversation, user_id=UID, entries=[])

    assert await adopt_existing_artifacts(UID, conversation) == 1
    assert await reconcile_artifacts(UID, conversation, []) == ()

    # A genuinely new file after the adoption is still carded exactly once.
    _write(tree, "new-report.csv", "c,d", 2_000.0)
    assert _shown(await reconcile_artifacts(UID, conversation, []), conversation) == [
        ("upsert", "new-report.csv")
    ]
    assert await reconcile_artifacts(UID, conversation, []) == ()


async def test_adopt_with_nothing_on_disk_settles_the_owed_seed(
    conversation: str, tree: Path
) -> None:
    await conversation_repository.mark_artifacts_unseeded(conversation, user_id=UID)

    assert await adopt_existing_artifacts(UID, conversation) == 0
    assert await conversation_repository.artifacts_state(conversation, user_id=UID) == ([], False)


async def test_adopt_offline_storage_keeps_the_seed_owed_and_says_so(
    conversation: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(artifacts_module, "session_base", _offline_session_base)

    async with captured_wide_event() as event:
        assert await adopt_existing_artifacts(UID, conversation) == 0
    assert event["warnings"] == [
        {
            "msg": "workspace storage offline; artifacts not adopted",
            "conversation_id": conversation,
            "error_type": "JuiceFSUnavailable",
        }
    ]
    assert await conversation_repository.artifacts_state(conversation, user_id=UID) == ([], True)


async def test_an_offline_adoption_is_retried_before_the_next_reconcile(
    conversation: str,
    tree: Path,
    session_base: Callable[[str, str], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A recreation during a storage outage must not card the old files once storage returns."""
    _write(tree, "old-report.csv", "a,b", 1_000.0)
    monkeypatch.setattr(artifacts_module, "session_base", _offline_session_base)

    assert await adopt_existing_artifacts(UID, conversation) == 0

    monkeypatch.setattr(artifacts_module, "session_base", session_base)

    assert await reconcile_artifacts(UID, conversation, []) == ()
    entries, unseeded = await conversation_repository.artifacts_state(conversation, user_id=UID)
    assert [entry["path"] for entry in entries] == ["old-report.csv"]
    assert unseeded is False
    assert await reconcile_artifacts(UID, conversation, []) == ()


async def test_an_adoption_that_could_not_read_the_tree_keeps_the_seed_owed(
    conversation: str, tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A partial listing must never be recorded as the registry, or the files it hid card later."""
    _write(tree, "old-report.csv", "a,b", 1_000.0)
    scan = _FlakyScan()
    monkeypatch.setattr(os, "scandir", scan)
    scan.failing = True

    async with captured_wide_event() as event:
        assert await adopt_existing_artifacts(UID, conversation) == 0
    assert [warning["error_type"] for warning in event["warnings"]] == ["ArtifactsScanIncomplete"]
    assert await conversation_repository.artifacts_state(conversation, user_id=UID) == ([], True)

    scan.failing = False
    assert await reconcile_artifacts(UID, conversation, []) == ()
    entries, unseeded = await conversation_repository.artifacts_state(conversation, user_id=UID)
    assert [entry["path"] for entry in entries] == ["old-report.csv"]
    assert unseeded is False


async def test_a_reconcile_that_could_not_read_the_tree_cards_nothing(
    conversation: str, tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A partial listing must not settle the owed seed nor be diffed into false remove cards."""
    _write(tree, "old-report.csv", "a,b", 1_000.0)
    await conversation_repository.mark_artifacts_unseeded(conversation, user_id=UID)
    scan = _FlakyScan()
    monkeypatch.setattr(os, "scandir", scan)
    scan.failing = True

    assert await reconcile_artifacts(UID, conversation, []) == ()
    assert await conversation_repository.artifacts_state(conversation, user_id=UID) == ([], True)

    scan.failing = False
    assert await reconcile_artifacts(UID, conversation, []) == ()
    entries, unseeded = await conversation_repository.artifacts_state(conversation, user_id=UID)
    assert [entry["path"] for entry in entries] == ["old-report.csv"]
    assert unseeded is False


async def test_artifacts_state_of_a_missing_conversation_is_empty_and_not_unseeded(
    conversation: str,
) -> None:
    assert await conversation_repository.artifacts_state(
        f"{conversation}-missing", user_id=UID
    ) == ([], False)
