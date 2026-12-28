"""The one-time clean-up deletes the chat files nothing names, on real Postgres and an in-memory Cloudinary."""

from __future__ import annotations

from argparse import Namespace
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.cloudinary_fakes import CLOUD, FakeCloudinary, asset_url
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation

from app.config.settings import settings
from app.db.repositories.files import file_repository
from app.models.files_models import FileDocument
from app.scripts import delete_orphaned_files
from shared.py.ids import new_object_id

LONG_AGO = datetime.now(UTC) - timedelta(days=90)
#: Orphans of every name GAIA gave a chat's file.
ORPHANS = {
    ("raw", f"file_{uuid.uuid4()}_contract (1).pdf"),
    ("image", f"file_{uuid.uuid4()}_holiday.png"),
    ("image", "generated_image_a-red-fox_0a1b2c3d"),
    ("image", f"charts/{new_object_id()}/1750000000_sales_{uuid.uuid4()}"),
    ("raw", f"{uuid.uuid4()}_report.docx"),
    ("video", f"file_{uuid.uuid4()}_memo.mp3"),
    ("image", f"screenshots/example_com/1750000000_{uuid.uuid4()}"),
}
#: What the account also holds, and this script has no business with.
NOT_CHAT_FILES = {
    ("image", "user_mira_at_example_dot_com"),
    ("image", "support/GAIA-1_shot"),
    ("image", "generated_image_a red fox"),
    ("image", "logo"),
}


@pytest.fixture
def cloud(pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeCloudinary]:
    monkeypatch.setattr(settings, "ENV", "production")
    account = FakeCloudinary(dict.fromkeys(ORPHANS | NOT_CHAT_FILES, LONG_AGO))
    with (
        account.behind_the_sdk(),
        patch("app.scripts.delete_orphaned_files.cloudinary.api", account),
        patch("app.scripts.delete_orphaned_files.require_cloudinary"),
        patch("app.scripts.delete_orphaned_files.boot_process"),
    ):
        yield account


@pytest.fixture
async def named(
    cloud: FakeCloudinary, pg_engine: AsyncEngine, make_user: MakeUser
) -> set[tuple[str, str]]:
    """Name three files the ways the app does: an upload's row, an image a chat shows, a link in a message."""
    owner = await make_user(new_object_id())
    chat = new_object_id()
    await ensure_postgres_conversation(pg_engine, chat, owner)
    upload = ("raw", f"file_{uuid.uuid4()}_notes, final “v2”.txt")
    shown = ("image", "generated_image_a-blue-owl_11223344")
    linked = ("image", f"charts/1750000000_growth_{uuid.uuid4()}")
    await file_repository.create(
        FileDocument(
            file_id=upload[1][5:41],
            filename="notes.txt",
            type="text/plain",
            size=1,
            url=asset_url(*upload),
            public_id=upload[1],
            user_id=owner,
            conversation_id=chat,
            created_at=LONG_AGO,
        )
    )
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO conversation_entries"
                " (id, conversation_id, user_id, seq, entry_id, at, kind, text, body) VALUES"
                " (:a, :c, :u, 1, 'e1', now(), 'work_finished', NULL,"
                "  jsonb_build_object('image', jsonb_build_object('url', CAST(:shown AS text)))),"
                " (:b, :c, :u, 2, 'e2', now(), 'reply', :linked, '{}')"
            ),
            {
                "a": new_object_id(),
                "b": new_object_id(),
                "c": chat,
                "u": owner,
                "shown": asset_url(*shown),
                "linked": f"![growth]({asset_url(*linked)})",
            },
        )
    files = {upload, shown, linked}
    cloud.assets.update(dict.fromkeys(files, LONG_AGO))
    return files


async def _run(**given: object) -> int:
    asked = {"older_than_days": 7, "list": None, "execute": False, "cloud": None, "expect": None}
    return await delete_orphaned_files._run(Namespace(**asked | given))


async def test_a_dry_run_counts_the_orphans_and_deletes_nothing(
    cloud: FakeCloudinary,
    named: set[tuple[str, str]],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = dict(cloud.assets)

    assert await _run(list=tmp_path / "orphans.txt") == 0

    assert cloud.assets == before
    said = capsys.readouterr().out
    assert f"named nowhere in the database: {len(ORPHANS)}," in said
    assert f"--execute --cloud {CLOUD} --expect {len(ORPHANS)}" in said
    assert set((tmp_path / "orphans.txt").read_text().splitlines()) == {
        asset_url(*orphan) for orphan in ORPHANS
    }


async def test_only_the_old_chat_files_nothing_names_are_deleted(
    cloud: FakeCloudinary, named: set[tuple[str, str]]
) -> None:
    young = ("raw", f"file_{uuid.uuid4()}_being-saved.pdf")
    cloud.assets[young] = datetime.now(UTC) - timedelta(days=6)

    assert await _run(execute=True, cloud=CLOUD, expect=len(ORPHANS)) == 0

    assert set(cloud.assets) == NOT_CHAT_FILES | named | {young}


@pytest.mark.parametrize(
    "confirmed",
    [{"cloud": CLOUD}, {"expect": len(ORPHANS)}, {"cloud": "other", "expect": len(ORPHANS)}]
    + [{"cloud": CLOUD, "expect": len(ORPHANS) + 1}],
)
async def test_nothing_goes_unless_the_dry_runs_numbers_are_repeated(
    confirmed: dict[str, object], cloud: FakeCloudinary, named: set[tuple[str, str]]
) -> None:
    before = dict(cloud.assets)
    with pytest.raises(SystemExit, match="must repeat"):
        await _run(execute=True, **confirmed)
    assert cloud.assets == before


async def test_nothing_is_deleted_outside_production(
    cloud: FakeCloudinary,
    pg_engine: AsyncEngine,
    make_user: MakeUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = await make_user(new_object_id())
    chat = new_object_id()
    await ensure_postgres_conversation(pg_engine, chat, owner)
    known = ("raw", f"file_{uuid.uuid4()}_mine.pdf")
    unknown = ("raw", f"file_{uuid.uuid4()}_someone-elses.pdf")
    await file_repository.create(
        FileDocument(
            file_id=known[1][5:41],
            filename="mine.pdf",
            type="application/pdf",
            size=1,
            url=asset_url(*known),
            public_id=known[1],
            user_id=owner,
            conversation_id=chat,
            created_at=LONG_AGO,
        )
    )
    cloud.assets.clear()
    cloud.assets.update(dict.fromkeys([known, unknown], LONG_AGO))
    monkeypatch.setattr(settings, "ENV", "development")

    with pytest.raises(SystemExit, match="outside production"):
        await _run(execute=True, cloud=CLOUD, expect=1)

    assert set(cloud.assets) == {known, unknown}


async def test_a_database_that_names_no_file_is_not_the_accounts(cloud: FakeCloudinary) -> None:
    before = dict(cloud.assets)
    with pytest.raises(SystemExit, match="not this account's"):
        await _run(execute=True, cloud=CLOUD, expect=len(ORPHANS))
    assert cloud.assets == before


async def test_a_file_cloudinary_keeps_is_reported_and_the_rest_go(
    cloud: FakeCloudinary, named: set[tuple[str, str]], capsys: pytest.CaptureFixture[str]
) -> None:
    stuck = ("image", "generated_image_a-red-fox_0a1b2c3d")
    cloud.keeps = {stuck[1]}

    assert await _run(execute=True, cloud=CLOUD, expect=len(ORPHANS)) == 1

    assert set(cloud.assets) == NOT_CHAT_FILES | named | {stuck}
    assert f"deleted: {len(ORPHANS) - 1}, still there: 1" in capsys.readouterr().out
