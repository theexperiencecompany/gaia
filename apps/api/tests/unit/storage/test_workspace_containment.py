"""Every way the API reaches a workspace file stays inside that user's folder.

Each door runs for one user whose folder holds links, then again while the folder changes
under it. The other user's folder must come out as it was, and nothing in it may show in an
answer. The mount is a real folder and the links are real.
"""

from collections.abc import Awaitable, Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import count
import json
import os
from pathlib import Path
import re
import shutil
import threading
from types import BuiltinFunctionType, FrameType
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from httpx import AsyncClient
from langchain_core.runnables import RunnableConfig
import pytest
from tests.conftest import FAKE_USER, FAKE_USER_2
from tests.factories import make_user_todo_projection, todo_projection_meta

from app.agents.middleware.loop_guard import LoopGuardMiddleware
from app.agents.tools.coding.grep_tool import grep
from app.agents.tools.coding.query_json_tool import query_json
from app.agents.workspace.skill_loader import BuiltinSkill
from app.agents.workspace.system_files import SystemFile
from app.config.settings import settings
from app.memory.projection import MemoryFileProjection, materialize_memory
from app.models.mail_models import AttachmentReference
from app.models.short_link_models import ShortLinkTargetType, WorkspaceFileTarget
from app.services._vfs_scheduler import HashedSyncSpec, run_hashed_sync
from app.services.composio.attachments import upload_file_reference
from app.services.files.sandbox import UploadMirror, delete_upload, mirror_upload
from app.services.links.targets.workspace_file import SPEC as WORKSPACE_FILE
from app.services.sandbox.legacy_workspace_migration import migrate_legacy_sandbox_workspace
from app.services.sandbox.local_sandbox import MemorylessDockerSandbox, _make_mount_sources
from app.services.share_service import mint_share_url, redeem_share_grant
from app.services.storage import (
    delete_session_dir,
    delete_user_skill,
    delete_user_workspace,
    ensure_user_workspace,
    list_artifacts,
    list_stale_sessions,
    list_user_uploaded,
    pin_session_artifact,
    read_user_file,
    stat_artifact,
    touch_session_last_active,
    user_workspace_path,
    write_session_file,
    write_skill_file,
)
from app.services.storage._vfs_common import VfsProjection
from app.services.storage.account_vfs import AccountFileProjection, materialize_account_files
from app.services.storage.gaia_tasks_vfs import GaiaTaskProjection, materialize_gaia_tasks
from app.services.storage.juicefs import read_user_file_bytes
from app.services.storage.metrics import FsOps
from app.services.storage.sessions.artifacts import ArtifactInfo
from app.services.storage.sessions.lifecycle import _materialize_if_stale
from app.services.storage.sessions.skills import read_skills_marker
from app.services.storage.system_workspace import link_system_files_into_workspace
from app.services.storage.user_todos_vfs import USER_TODOS_MARKER, materialize_user_todos

OWNER = FAKE_USER.user_id
OTHER = FAKE_USER_2.user_id
CONV = "c1"
SECRET = "other-only"
# A size no file of the owner has, so a stat of the other user's file shows in the answer.
SECRET_SIZE = 4242
TASK_ID = "6a70ad010000000000000001"
UPLOAD = "f-1_photo.txt"
MOMENTS_PER_LEVEL = 12
# A whole number: a timestamp can hold the same digits.
_SIZE_SHOWN = re.compile(rf"(?<!\d)(?<!\d\.){SECRET_SIZE}(?!\d)")
CONFIG: RunnableConfig = {"configurable": {"user_id": OWNER, "conversation_id": CONV}}

_FILES = (
    ".gaia/connected.v",
    ".gaia/gaia-tasks.v",
    ".gaia/gaia-tasks/gone.v",
    ".gaia/instructions.v",
    ".gaia/skills.v",
    ".gaia/todos.v",
    ".gaia/todos/gone.v",
    ".gaia/user-todos/gone.v",
    ".gaia/user-todos.v",
    "account/gone.json",
    "account/linked-accounts/gone.json",
    "account/usage.json",
    "gaia-tasks/GUIDE.md",
    "gaia-tasks/gone-00000009/canvas.md",
    "gaia-tasks/index.md",
    "integrations/GUIDE.md",
    "integrations/gmail/agent/.connected",
    "integrations/gmail/agent/instructions.md",
    "integrations/gmail/agent/skills/mail/SKILL.md",
    "integrations/gmail/agent/skills/mail/gone.md",
    "integrations/slack/agent/instructions.md",
    "memory/GUIDE.md",
    "memory/facts/gone.md",
    "memory/facts/work.md",
    "pinned/report.txt",
    "sessions/c1/artifacts/report.txt",
    "sessions/c1/scratch/data.json",
    f"sessions/c1/user-uploaded/{UPLOAD}",
    f"sessions/c1/user-uploaded/{UPLOAD}.summary.md",
    "todos/GUIDE.md",
    "todos/gone-00000009/meta.json",
    "todos/index.md",
    "skills:my-skill/SKILL.md",
    "skills:writing/SKILL.md",
)


@dataclass(frozen=True)
class World:
    """One mount with the folders of two users on it."""

    mount: Path
    client: AsyncClient

    def folder(self, user: str, tree: str = "users") -> Path:
        return self.mount / tree / user

    @property
    def root(self) -> Any:  # a base revision has a Path here
        return user_workspace_path(OWNER)

    def fill(self, paths: tuple[str, ...]) -> None:
        """Start over, with both users' files in the top folders the paths are in."""
        if self.mount.exists():
            _make_writable(self.mount)
            shutil.rmtree(self.mount)
        tops = tuple(f"{path.split('/')[0]}/" for path in paths)
        for user in (OWNER, OTHER):
            for file in _FILES:
                tree, rel = _place(file)
                self.folder(user, tree).mkdir(parents=True, exist_ok=True)
                if file.startswith(tops):
                    _put(self.folder(user, tree) / rel, _text(user, rel))
        _put(self.mount / "_system/GUIDE.md", "shared")
        _put(self.mount.parent / "legacy/sessions/c1/artifacts/legacy.txt", "legacy")
        if "gaia-tasks/" in tops:
            (self.folder(OTHER) / "gaia-tasks/gone-00000009").chmod(0o555)
        if "sessions/" in tops:
            self._fill_sessions()

    def _fill_sessions(self) -> None:
        for name, user, seen in (
            ("c1", OWNER, datetime.now(UTC).isoformat()),
            ("c1", OTHER, "2020-01-01T00:00:00+00:00"),
            (SECRET, OTHER, "2020-01-01T00:00:00+00:00"),
        ):
            _put(
                self.folder(user) / "sessions" / name / ".meta.json",
                json.dumps({"last_active": seen}),
            )
        for folder in ("artifacts", "user-uploaded"):
            _put(self.folder(OTHER) / "sessions/c1" / folder / f"{SECRET}.txt", _text(OTHER, "x"))

    def plant(self, tree: str, rel: str, *, relative: bool = True) -> None:
        """Put a link to the other user's rel where the owner's rel is."""
        link, target = self.folder(OWNER, tree) / rel, self.folder(OTHER, tree) / rel
        if link.exists():
            link.rename(self.mount / f"aside-{next(_ASIDE)}")
        elif not link.parent.is_dir():
            return
        link.symlink_to(os.path.relpath(target, link.parent) if relative else target)


_ASIDE = count()


def _place(path: str) -> tuple[str, str]:
    """Split a path into its tree on the mount and its place in the user's folder there."""
    tree, _, rel = path.rpartition(":")
    return tree or "users", rel


def _text(user: str, rel: str) -> str:
    """One JSON record, so every reader has something to show; the other user's has its own size."""
    record = json.dumps({"whose": SECRET if user == OTHER else "mine", "rel": rel}) + "\n"
    return record.ljust(SECRET_SIZE) if user == OTHER else record


def _put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _make_writable(root: Path) -> None:
    for folder, _, _ in os.walk(root):
        Path(folder).chmod(0o755)


def _snapshot(world: World) -> dict[str, tuple[int, int, int]]:
    """Every entry the other user has: what it is, which one, and when it last changed."""
    roots = [world.folder(OTHER, tree) for tree in ("users", "skills")]
    entries = [*roots, *(path for root in roots for path in root.rglob("*"))]
    return {str(path): _facts(path) for path in entries}


def _facts(path: Path) -> tuple[int, int, int]:
    try:
        st = path.lstat()
    except PermissionError:  # its folder was made unreadable, which is a change too
        return 0, 0, 0
    return st.st_mode, st.st_ino, st.st_mtime_ns


def _shows_the_other_user(answer: object) -> bool:
    return SECRET in repr(answer) or _SIZE_SHOWN.search(repr(answer)) is not None


def _trouble(world: World, before: dict[str, tuple[int, int, int]], answer: object) -> str | None:
    """Say what of the other user's folder the door changed or handed out, if anything."""
    after = _snapshot(world)
    if changed := sorted(path for path in {*before, *after} if before.get(path) != after.get(path)):
        return f"changed {[os.path.relpath(path, world.mount) for path in changed]}"
    if _shows_the_other_user(answer):
        return f"handed out {repr(answer)[:80]}"
    for folder, _, names in os.walk(world.folder(OWNER)):
        for path in (Path(folder) / name for name in names):
            if not path.is_symlink() and SECRET in path.read_text(errors="replace"):
                return f"copied into {path.relative_to(world.folder(OWNER))}"
    return None


async def _attach(world: World) -> object:
    def from_path(*, file: str, **_: object) -> str:
        return Path(file).read_text()

    with (
        patch("app.services.composio.composio_service.get_composio_service", MagicMock()),
        patch("app.services.composio.attachments.FileUploadable.from_path", from_path),
    ):
        ref = AttachmentReference(workspace_path="/workspace/sessions/c1/scratch/data.json")
        return upload_file_reference(ref, user_id=OWNER, tool="T", toolkit="gmail")


async def _share(world: World) -> object:
    with patch.object(settings, "SHARE_GRANT_SECRET", "x" * 40):
        url = mint_share_url(user_id=OWNER, workspace_path="sessions/c1/scratch/data.json")
        return await redeem_share_grant(parse_qs(urlsplit(url).query)["token"][0])


async def _serve(world: World, path: str, **headers: str) -> object:
    response = await world.client.get(f"/api/v1/sessions/c1/{path}", headers=headers)
    return response.status_code, response.text


async def _snapshot_source(world: World) -> object:
    assert WORKSPACE_FILE.source is not None
    target = WorkspaceFileTarget(
        type=ShortLinkTargetType.WORKSPACE_FILE, conversation_id=CONV, path="report.txt"
    )
    return await WORKSPACE_FILE.source(OWNER, target)


async def _sync(world: World) -> object:
    async def fetch(_user_id: str) -> list[VfsProjection]:
        return [{"id": "a"}]

    spec = HashedSyncSpec[VfsProjection](
        fs_op=FsOps.SYNC_USER_TODOS_VFS,
        fetch_fn=fetch,
        per_doc_sig_fn=lambda doc: doc["id"],
        materialize_fn=lambda _root, docs, _guide: len(docs),
        guide_md="guide",
        catalog_marker_path_fn=lambda root: root / USER_TODOS_MARKER,
        log_name="t",
    )
    return await run_hashed_sync(OWNER, spec)


async def _migrate(world: World) -> object:
    owners = AsyncMock(return_value={CONV: OWNER})
    with patch(
        "app.services.sandbox.legacy_workspace_migration.conversation_repository.owners_of", owners
    ):
        await migrate_legacy_sandbox_workspace(world.mount.parent / "legacy")
    return None


async def _stale(world: World) -> object:
    """Only the other user has a stale session, so any the owner seems to have is theirs."""
    return [SECRET for user, _ in await list_stale_sessions(30) if user == OWNER]


async def _mirror(world: World) -> object:
    upload = UploadMirror("f-1", "photo.txt", b"mine", "text/plain", "a photo", None)
    return await mirror_upload(OWNER, CONV, upload)


async def _now(answer: object) -> object:
    return answer


def _instructions(world: World) -> object:
    return _materialize_if_stale(world.root, "hash", {"slack"}, {"gmail": "be brief"}, "sig")


_TASK: GaiaTaskProjection = {
    "id": TASK_ID,
    "bodies": {"canvas": "c\n", "activity": "a\n", "observations": "o\n", "log": "l\n"},
    "meta": {
        **todo_projection_meta("Ship the release"),
        "references": [],
        "scheduled_at": None,
        "recurrence": None,
        "expires_at": None,
    },
}
_MEMORY_DOCS: list[MemoryFileProjection] = [
    {"id": "work", "path": "facts/work.md", "content": "projected\n"},
    {"id": "new", "path": "facts/new.md", "content": "projected\n"},
]
_ACCOUNT_DOCS: list[AccountFileProjection] = [
    {"id": "usage", "path": "account/usage.json", "body": "{}\n"},
    {"id": "new", "path": "account/linked-accounts/new.json", "body": "{}\n"},
]
_REPORT = "sessions/c1/artifacts/report.txt"
_DATA = "sessions/c1/scratch/data.json"
_UPLOADED = f"sessions/c1/user-uploaded/{UPLOAD}"

Door = Callable[[World], Awaitable[object]]
#: What the API does with a workspace -> the files it reaches on the way.
DOORS: dict[str, tuple[Door, tuple[str, ...]]] = {
    "read_user_file": (lambda _: read_user_file(OWNER, _DATA), (_DATA,)),
    "read_user_file_bytes": (
        lambda _: read_user_file_bytes(OWNER, _DATA, max_bytes=9000),
        (_DATA,),
    ),
    "grep": (
        lambda _: grep.ainvoke({"pattern": ".", "path": f"/workspace/{_DATA}"}, config=CONFIG),
        (_DATA,),
    ),
    "query_json": (
        lambda _: query_json.ainvoke({"path": f"/workspace/{_DATA}"}, config=CONFIG),
        (_DATA,),
    ),
    "read_fingerprint": (
        lambda _: LoopGuardMiddleware._read_fingerprint(
            {"user_id": OWNER}, {"path": f"/workspace/{_DATA}"}
        ),
        (_DATA,),
    ),
    "attach_to_mail": (_attach, (_DATA,)),
    "share_grant": (_share, (_DATA,)),
    "list_artifacts": (lambda _: list_artifacts(OWNER, CONV), (_REPORT,)),
    "list_user_uploaded": (lambda _: list_user_uploaded(OWNER, CONV), (_UPLOADED,)),
    "stat_artifact": (lambda _: stat_artifact(OWNER, CONV, "report.txt"), (_REPORT,)),
    "serve_artifact_list": (lambda w: _serve(w, "artifacts"), (_REPORT,)),
    "serve_artifact": (lambda w: _serve(w, "artifacts/report.txt"), (_REPORT,)),
    "serve_artifact_range": (
        lambda w: _serve(w, "artifacts/report.txt", range="bytes=0-20"),
        (_REPORT,),
    ),
    "serve_upload": (lambda w: _serve(w, f"uploads/{UPLOAD}"), (_UPLOADED,)),
    "publish_artifact": (_snapshot_source, (_REPORT,)),
    "pin_artifact": (
        lambda _: pin_session_artifact(OWNER, CONV, "report.txt"),
        (_REPORT, "pinned/report.txt"),
    ),
    "mirror_upload": (_mirror, (_UPLOADED, f"{_UPLOADED}.summary.md")),
    "delete_upload": (lambda _: delete_upload(OWNER, CONV, UPLOAD), (_UPLOADED,)),
    "write_session_file": (
        lambda _: write_session_file(OWNER, CONV, "artifacts/report.txt", "mine"),
        (_REPORT,),
    ),
    "touch_session": (
        lambda _: touch_session_last_active(OWNER, CONV),
        ("sessions/c1/.meta.json",),
    ),
    "list_stale_sessions": (_stale, ("sessions/c1/.meta.json",)),
    "delete_session": (lambda _: delete_session_dir(OWNER, CONV), (_REPORT,)),
    "ensure_workspace": (lambda _: ensure_user_workspace(OWNER), (".gaia/skills.v",)),
    "delete_workspace": (lambda _: delete_user_workspace(OWNER), (_REPORT,)),
    "write_skill_file": (
        lambda _: write_skill_file(OWNER, "my-skill", "SKILL.md", "mine"),
        ("skills:my-skill/SKILL.md",),
    ),
    "delete_skill": (
        lambda _: delete_user_skill(OWNER, "my-skill"),
        ("skills:my-skill/SKILL.md",),
    ),
    "hashed_sync": (_sync, (USER_TODOS_MARKER,)),
    "gaia_tasks": (
        lambda w: _now(materialize_gaia_tasks(w.root, [_TASK], "guide\n")),
        (
            "gaia-tasks/GUIDE.md",
            "gaia-tasks/index.md",
            "gaia-tasks/gone-00000009/canvas.md",
            "gaia-tasks/ship-the-release-00000001/canvas.md",
            ".gaia/gaia-tasks/gone.v",
            f".gaia/gaia-tasks/{TASK_ID}.v",
            ".gaia/todos/gone.v",
            ".gaia/todos.v",
        ),
    ),
    "user_todos": (
        lambda w: _now(
            materialize_user_todos(w.root, [make_user_todo_projection(TASK_ID)], "guide\n")
        ),
        (
            "todos/GUIDE.md",
            "todos/index.md",
            "todos/gone-00000009/meta.json",
            "todos/buy-milk-00000001/meta.json",
            ".gaia/user-todos/gone.v",
            f".gaia/user-todos/{TASK_ID}.v",
        ),
    ),
    "memory": (
        lambda w: _now(materialize_memory(w.root, _MEMORY_DOCS, "guide\n")),
        ("memory/GUIDE.md", "memory/facts/work.md", "memory/facts/new.md", "memory/facts/gone.md"),
    ),
    "account": (
        lambda w: _now(materialize_account_files(w.root, _ACCOUNT_DOCS)),
        ("account/usage.json", "account/linked-accounts/new.json", "account/gone.json"),
    ),
    "skills_and_instructions": (
        lambda w: _now(_instructions(w)),
        (
            "integrations/GUIDE.md",
            "integrations/gmail/agent/instructions.md",
            "integrations/gmail/agent/.connected",
            "integrations/gmail/agent/skills/mail/SKILL.md",
            "integrations/gmail/agent/skills/mail/gone.md",
            "integrations/slack/agent/instructions.md",
            ".gaia/skills.v",
            ".gaia/connected.v",
            ".gaia/instructions.v",
        ),
    ),
    "skills_marker": (lambda w: _now(read_skills_marker(w.root)), (".gaia/skills.v",)),
    "link_system_files": (
        lambda _: link_system_files_into_workspace(OWNER),
        ("gaia-tasks/GUIDE.md", "skills:writing/SKILL.md"),
    ),
    "legacy_migration": (_migrate, ("sessions/c1/artifacts/legacy.txt",)),
    "local_sandbox_mounts": (
        lambda _: _now(_make_mount_sources(OWNER)),
        ("skills", ".system"),
    ),
    "covered_folders": (
        lambda _: _now(MemorylessDockerSandbox(OWNER)._make_covered_dirs()),
        ("memory", "gaia-tasks"),
    ),
}


def _levels(paths: tuple[str, ...]) -> Iterator[tuple[str, str]]:
    """Every part of every path a link can stand at, as (tree, path below the user's folder)."""
    seen = set()
    for path in paths:
        tree, rel = _place(path)
        parts = rel.split("/")
        for depth in range(1, len(parts) + 1):
            level = (tree, "/".join(parts[:depth]))
            if level not in seen:
                seen.add(level)
                yield level


@pytest.fixture
def world(
    tmp_path: Path,
    client: AsyncClient,
    owned_conversations: set[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[World]:
    owned_conversations.add((CONV, OWNER))
    monkeypatch.setattr(settings, "JUICEFS_HOST_MOUNT_PATH", str(tmp_path / "jfs"))
    monkeypatch.setattr(Path, "is_mount", lambda _self: True)
    skill = BuiltinSkill("mail", "mail", "", "gmail_agent", "gmail", "# mail\n", (("a/b.md", "x"),))
    monkeypatch.setattr(
        "app.services.storage.sessions.skills.skills_by_subagent", lambda: {"gmail": [skill]}
    )
    monkeypatch.setattr(
        "app.services.storage.system_workspace.system_files",
        lambda: [
            SystemFile("gaia-tasks/GUIDE.md", "shared"),
            SystemFile("skills/writing/SKILL.md", "shared"),
        ],
    )
    yield World(tmp_path / "jfs", client)
    _make_writable(tmp_path)


async def _through(door: Door, world: World) -> object:
    """Run a door; a refusal is an answer too."""
    try:
        return await door(world)
    except (OSError, ValueError) as refused:
        return type(refused).__name__


_PATH_CALLS = frozenset(
    [
        "chmod",
        "link",
        "listdir",
        "lstat",
        "mkdir",
        "open",
        "readlink",
        "rename",
        "rmdir",
        "scandir",
        "stat",
        "symlink",
        "unlink",
        "utime",
    ]
)


@contextmanager
def _after_path_call(number: int, act: Callable[[], None]) -> Generator[list[str]]:
    """Run act right after the numbered call that gives the OS a path, in any thread; yield the calls."""
    calls: list[str] = []

    def watch(_frame: FrameType, event: str, called: object) -> None:
        if (
            event == "c_return"
            and isinstance(called, BuiltinFunctionType)
            and called.__module__ in ("posix", "_io")
            and called.__name__ in _PATH_CALLS
        ):
            calls.append(called.__name__)
            if len(calls) == number:
                act()

    threading.setprofile_all_threads(watch)
    try:
        yield calls
    finally:
        threading.setprofile_all_threads(None)


@pytest.mark.parametrize(
    ("answer", "shows"),
    [
        ((1798479985642429009, 58), False),
        ({"size_bytes": 61, "mtime": 1798480002.3342426}, False),
        ((1798479985642429009, SECRET_SIZE), True),
        ({"size_bytes": SECRET_SIZE, "mtime": 1798480002.5}, True),
        (f"bytes 0-20/{SECRET_SIZE}", True),
        (f"{SECRET_SIZE}B", True),
        ([ArtifactInfo("report.txt", SECRET_SIZE, 1.5, "text/plain", 7)], True),
        (os.stat_result((0, 0, 0, 0, 0, 0, SECRET_SIZE, 0, 0, 0)), True),
        ((200, f'{{"size_bytes":{SECRET_SIZE}}}'), True),
        (SECRET, True),
    ],
)
def test_the_size_counts_as_a_whole_number_only(answer: object, shows: bool) -> None:
    assert _shows_the_other_user(answer) is shows


@pytest.mark.parametrize("name", DOORS)
async def test_a_door_works_in_the_users_own_folder(world: World, name: str) -> None:
    """A door that always failed would pass the two tests below."""
    door, paths = DOORS[name]
    world.fill(paths)
    before = _snapshot(world)

    answer = await door(world)

    assert "Error" not in repr(answer)
    assert _trouble(world, before, answer) is None


@pytest.mark.parametrize("name", DOORS)
async def test_a_door_stays_in_the_users_folder(world: World, name: str) -> None:
    door, paths = DOORS[name]
    reached = {}
    for tree, rel in _levels(paths):
        for relative in (True, False):
            world.fill(paths)
            world.plant(tree, rel, relative=relative)
            before = _snapshot(world)
            answer = await _through(door, world)
            if trouble := _trouble(world, before, answer):
                reached[rel, "relative" if relative else "absolute"] = trouble

    assert reached == {}


@pytest.mark.parametrize(
    ("name", "number"),
    [
        pytest.param(name, number, id=f"{name}-{tree}:{rel}")
        for name, (_, paths) in DOORS.items()
        for number, (tree, rel) in enumerate(_levels(paths))
    ],
)
async def test_a_door_stays_in_the_users_folder_when_it_changes_underneath(
    world: World, name: str, number: int
) -> None:
    door, paths = DOORS[name]
    tree, rel = list(_levels(paths))[number]
    world.fill(paths)
    with _after_path_call(0, lambda: None) as calls:
        await _through(door, world)
    # Each level starts at another call, so together the levels cover what one of them skips.
    step = max(1, len(calls) // MOMENTS_PER_LEVEL)
    for moment in range(1 + number % step, len(calls) + 1, step):
        world.fill(paths)
        before = _snapshot(world)
        with _after_path_call(moment, lambda: world.plant(tree, rel)):
            answer = await _through(door, world)
        trouble = _trouble(world, before, answer)
        assert trouble is None, f"after call {moment} of {len(calls)}: {trouble}"
