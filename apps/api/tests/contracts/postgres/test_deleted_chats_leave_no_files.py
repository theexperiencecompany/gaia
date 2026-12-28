"""Deleting a chat deletes every file it had, and erasing an account finds those of the chats deleted before it.

Real: the upload, image and screenshot code, the chat and account deletion, the outbox and its
drain, Postgres, Redis and the LangGraph checkpointer. Stand-ins at the edge: Cloudinary's SDK
and the R2 client, each over one in-memory account, and a temporary directory as the workspace
mount.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
import io
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException, UploadFile
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import empty_checkpoint
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.datastructures import Headers
from tests.cloudinary_fakes import FakeCloudinary, asset_url
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation, present
from tests.s3_fakes import FakeS3Client
from tests.tool_helpers import tool_coroutine

from app.agents.core.graph_builder.checkpointer_manager import CheckpointerManager
from app.agents.tools.image_tool import generate_image
from app.config.settings import settings
from app.constants.browser import BrowserSessionStatus
from app.constants.chat import TOOL_CALLS_CARD
from app.constants.files import BlobKind
from app.constants.media import PNG_MIME
from app.constants.outbox import OUTBOX_MAX_ATTEMPTS, OutboxOutcome
from app.constants.todos import ONBOARDING_LABEL
from app.db.repositories.browser_tasks import browser_task_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.files import file_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.users import user_repository
from app.models.browser_task_models import BrowserTaskDocument
from app.models.conversation_log_models import WorkFinished, WorkOutcome
from app.models.todo_models import TodoDocument
from app.models.user_models import AuthenticatedUser
from app.schemas.browser import BrowserStepSnapshot
from app.services import conversation_service
from app.services.account_deletion.erase import STEPS
from app.services.blob_store import blob_store
from app.services.browser import screenshots
from app.services.browser.screenshots import publish_step_screenshot
from app.services.browser.sinks import card_entry
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.temporary import delete_over_temporary_chats
from app.services.conversation_service import (
    delete_all_conversations,
    delete_conversation,
    get_or_create_todo_conversation,
)
from app.services.files.service import FileService
from app.services.onboarding.onboarding_service import reset_onboarding
from app.services.outbox.drain import drain_outbox
from app.services.todos.todo_service import TodoService
from shared.py.conversation_wire import ImageData, ToolDataEntry
from shared.py.ids import new_object_id

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
PDF = b"%PDF-1.7 " + b"0" * 32
BUCKET = "gaia-workspaces"
#: Drains that must be enough for anything these tests owe; more means the outbox never empties.
MOST_DRAINS = 60


@dataclass
class Stores:
    """Everywhere outside Postgres a chat's files live."""

    cloud: FakeCloudinary
    bucket: FakeS3Client
    mount: Path
    #: Whether the workspace storage is mounted at mount.
    mounted: bool = True

    def folder(self, user_id: str, chat: str) -> Path:
        return self.mount / "users" / user_id / "sessions" / chat

    def left(self) -> set[str]:
        """Return the name of everything still stored."""
        return {
            *self.cloud.names(),
            *self.bucket.objects,
            *(str(path.relative_to(self.mount)) for path in self.mount.glob("users/*/sessions/*")),
        }


@pytest.fixture
def stores(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, checkpointer: CheckpointerManager
) -> Iterator[Stores]:
    found = Stores(FakeCloudinary(), FakeS3Client(BUCKET), tmp_path)
    for name, value in {
        "ENV": "development",
        "LINK_CONTENT_BUCKET": None,
        "CLOUDFLARE_ACCOUNT_ID": "cf-1",
        "R2_ACCESS_KEY_ID": "id",
        "R2_SECRET_ACCESS_KEY": "key",
        "R2_BUCKET": BUCKET,
        "R2_PUBLIC_BASE_URL": "https://shots.gaia.test/",
        "JUICEFS_HOST_MOUNT_PATH": str(tmp_path),
    }.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr("app.services.storage.juicefs._is_mounted", lambda: found.mounted)
    monkeypatch.setattr(
        "app.services.storage.sessions.lifecycle._is_mounted", lambda: found.mounted
    )
    monkeypatch.setattr(screenshots, "_r2_client", lambda: found.bucket)

    async def manager() -> CheckpointerManager:
        return checkpointer

    monkeypatch.setattr(conversation_service, "get_checkpointer_manager", manager)
    with (
        found.cloud.behind_the_sdk(),
        patch("app.services.files.service.generate_file_summary", AsyncMock(return_value="It.")),
        patch("app.services.files.service.index_file", AsyncMock()),
        patch("app.services.image_service.generate_image", AsyncMock(return_value=PNG)),
        patch("app.decorators.rate_limiting._enforce_feature_limit", AsyncMock()),
    ):
        yield found


@dataclass
class Chat:
    """A chat of a user, and how a test puts files in it."""

    id: str
    owner: str
    log: ConversationLogStore

    async def upload(self, name: str, content: bytes, content_type: str) -> None:
        await FileService.upload(
            UploadFile(
                io.BytesIO(content), filename=name, headers=Headers({"content-type": content_type})
            ),
            self.owner,
            self.id,
        )

    async def picture(self) -> None:
        await self.upload("holiday.png", PNG, "image/png")

    async def document(self) -> None:
        await self.upload("contract.pdf", PDF, "application/pdf")

    async def images(self, count: int) -> None:
        """Have one run make count images; its work ends naming the last, as the app logs it."""
        shown: list[dict[str, dict[str, str]]] = []
        with patch("app.agents.tools.image_tool.current_stream_writer", lambda: shown.append):
            for prompt in range(count):
                made = await tool_coroutine(generate_image, dict[str, object])(
                    prompt=f"logo {prompt}",
                    config={
                        "configurable": {"user_id": self.owner, "conversation_id": self.id},
                        "metadata": {"user_id": self.owner},
                    },
                )
                assert made["status"] == "success"
        await self.log.append(
            self.id,
            self.owner,
            WorkFinished(
                id=f"work:{self.id}",
                task_id=self.id,
                outcome=WorkOutcome.DONE,
                report="Here it is.",
                image=ImageData.model_validate(shown[-1]["image_data"]),
            ),
        )

    async def one_image(self) -> None:
        await self.images(1)

    async def three_images(self) -> None:
        await self.images(3)

    async def image_without_its_own_record(self) -> None:
        """Show an image made before the files table recorded them: only the chat's log names it."""
        url = await blob_store().put(
            self.owner,
            f"generated_image_old_{self.id}",
            PNG,
            resource_type="image",
            kind=BlobKind.GENERATED_IMAGE,
            content_type=PNG_MIME,
        )
        await self.log.append(
            self.id,
            self.owner,
            WorkFinished(
                id=f"old:{self.id}",
                task_id=f"old:{self.id}",
                outcome=WorkOutcome.DONE,
                report="Here it is.",
                image=ImageData(url=url, prompt="a logo"),
            ),
        )

    async def screenshot(self) -> None:
        url = present(await publish_step_screenshot(PNG, f"session-{self.id}", 1))
        await browser_task_repository.create(
            BrowserTaskDocument(
                user_id=self.owner,
                conversation_id=self.id,
                task="Read my bank statement",
                status=BrowserSessionStatus.COMPLETED,
                success=True,
                session_id=f"session-{self.id}",
                steps=1,
                step_goals=["Opened the bank"],
                step_screenshots=[url],
            )
        )

    async def screenshot_no_longer_in_the_history(self) -> None:
        """Show a step's picture in the chat; its task was removed from the user's browser history."""
        url = await publish_step_screenshot(PNG, f"forgotten-{self.id}", 1)
        step = card_entry(BrowserStepSnapshot(index=1, goal="Opened the bank", screenshot=url))
        without = card_entry(BrowserStepSnapshot(index=2, goal="Read it"))
        await self.log.append(
            self.id,
            self.owner,
            WorkFinished(
                id=f"browsed:{self.id}",
                task_id=f"browsed:{self.id}",
                outcome=WorkOutcome.DONE,
                report="You have enough.",
                tool_data=(step, without),
            ),
        )

    async def every_kind(self) -> None:
        for put in KINDS.values():
            await put(self)


KINDS: dict[str, Callable[[Chat], Awaitable[None]]] = {
    "uploaded picture": Chat.picture,
    "uploaded document": Chat.document,
    "image GAIA made": Chat.one_image,
    "images a later one replaced": Chat.three_images,
    "image named only in the chat": Chat.image_without_its_own_record,
    "picture of a browser step": Chat.screenshot,
    "picture of a browser step gone from the history": Chat.screenshot_no_longer_in_the_history,
}


@pytest.fixture
async def owner(make_user: MakeUser) -> str:
    return await make_user(new_object_id())


#: Opens a chat for a user: an ordinary one unless it is a task's.
OpenChat = Callable[[str], Awaitable[Chat]]


@pytest.fixture
def open_chat(pg_engine: AsyncEngine, log: ConversationLogStore) -> OpenChat:
    async def opened(owner_id: str) -> Chat:
        chat_id = new_object_id()
        await ensure_postgres_conversation(pg_engine, chat_id, owner_id)
        return Chat(chat_id, owner_id, log)

    return opened


async def _run_what_is_owed() -> None:
    for _ in range(MOST_DRAINS):
        if not (await drain_outbox()).total():
            return
    raise AssertionError("the outbox never emptied")


async def _bring_retries_forward(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE outbox SET run_after = now() WHERE status = 'pending'")
        )


#: The kinds a plain chat delete left behind; the others are pinned, not regressions.
_WERE_LEFT = {
    "images a later one replaced",
    "picture of a browser step",
    "picture of a browser step gone from the history",
}


@pytest.mark.parametrize(
    "kind",
    [
        pytest.param(kind, marks=[pytest.mark.regression] if kind in _WERE_LEFT else [])
        for kind in KINDS
    ],
)
async def test_deleting_a_chat_deletes_each_kind_of_file_it_had(
    kind: str, stores: Stores, owner: str, open_chat: OpenChat
) -> None:
    chat = await open_chat(owner)
    await KINDS[kind](chat)
    assert stores.left()

    await delete_conversation(chat.id, AuthenticatedUser(user_id=owner))
    await _run_what_is_owed()

    assert stores.left() == set()


async def test_deleting_one_chat_keeps_every_file_of_the_users_other_chats(
    stores: Stores, owner: str, open_chat: OpenChat
) -> None:
    kept, deleted = await open_chat(owner), await open_chat(owner)
    await kept.every_kind()
    theirs = stores.left()
    await deleted.every_kind()

    await delete_conversation(deleted.id, AuthenticatedUser(user_id=owner))
    await _run_what_is_owed()

    assert stores.left() == theirs


async def test_an_address_a_tool_call_merely_mentions_deletes_no_picture(
    stores: Stores, owner: str, open_chat: OpenChat, make_user: MakeUser
) -> None:
    neighbour = await open_chat(await make_user(new_object_id()))
    await neighbour.screenshot()
    theirs = stores.left()
    [url] = await browser_task_repository.screenshot_urls(neighbour.owner)
    chat = await open_chat(owner)
    mention: dict[str, object] = {"screenshot": url}
    calls: ToolDataEntry = {
        "tool_name": TOOL_CALLS_CARD,
        "data": [{"tool_name": "browser_task_data", "data": mention, "inputs": mention}],
    }
    other_card: ToolDataEntry = {"tool_name": "search_results", "data": mention}
    await chat.log.append(
        chat.id,
        owner,
        WorkFinished(
            id=f"mentioned:{chat.id}",
            task_id=f"mentioned:{chat.id}",
            outcome=WorkOutcome.DONE,
            report="Done.",
            tool_data=(calls, other_card),
        ),
    )

    await delete_conversation(chat.id, AuthenticatedUser(user_id=owner))
    await _run_what_is_owed()

    assert stores.left() == theirs


async def _remember(checkpointer: CheckpointerManager, chat: str) -> RunnableConfig:
    """Leave the chat's agent a checkpoint; return where it is."""
    where: RunnableConfig = {"configurable": {"thread_id": chat, "checkpoint_ns": ""}}
    await checkpointer.get_checkpointer().aput(where, empty_checkpoint(), {}, {})
    return where


async def test_a_store_that_fails_holds_back_only_its_own_files_and_is_reported(
    stores: Stores,
    owner: str,
    open_chat: OpenChat,
    pg_engine: AsyncEngine,
    checkpointer: CheckpointerManager,
) -> None:
    chat, other = await open_chat(owner), await open_chat(owner)
    await chat.every_kind()
    folder = stores.folder(owner, chat.id)
    folder.mkdir(parents=True, exist_ok=True)
    remembered = await _remember(checkpointer, chat.id)
    kept = await _remember(checkpointer, other.id)

    stores.cloud.down = True
    await delete_conversation(chat.id, AuthenticatedUser(user_id=owner))
    await _run_what_is_owed()

    saver = checkpointer.get_checkpointer()
    assert not folder.exists()
    assert await saver.aget_tuple(remembered) is None
    assert await saver.aget_tuple(kept) is not None
    async with pg_engine.connect() as connection:
        errors = await connection.scalars(
            text("SELECT last_error FROM outbox WHERE status = 'pending'")
        )
        [reported] = errors
    assert reported.startswith("ExceptionGroup: Deleted chats left something behind (")


@pytest.mark.regression
async def test_a_self_hosted_gaias_volume_keeps_nothing_of_a_deleted_chat(
    stores: Stores, owner: str, open_chat: OpenChat, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    volume = tmp_path / "volume"
    volume.mkdir()
    monkeypatch.setattr(settings, "ENV", "selfhost")
    monkeypatch.setattr(settings, "LOCAL_FILE_STORAGE_PATH", str(volume))
    monkeypatch.setattr("app.services.blob_store._is_mountpoint", lambda _p: True)
    deleted, kept = await open_chat(owner), await open_chat(owner)
    await kept.document()
    left = set(volume.glob("*/*"))
    await deleted.every_kind()

    await delete_conversation(deleted.id, AuthenticatedUser(user_id=owner))
    await _run_what_is_owed()

    assert set(volume.glob("*/*")) == left != set()


@pytest.mark.regression
async def test_clearing_all_chats_deletes_their_files_and_nobody_elses(
    stores: Stores, owner: str, open_chat: OpenChat, make_user: MakeUser
) -> None:
    neighbour = await open_chat(await make_user(new_object_id()))
    await neighbour.every_kind()
    theirs = stores.left()
    for _ in range(3):
        await (await open_chat(owner)).every_kind()

    await delete_all_conversations(AuthenticatedUser(user_id=owner))
    await _run_what_is_owed()

    assert stores.left() == theirs


@pytest.mark.regression
async def test_deleting_a_task_deletes_the_files_of_its_chat(
    stores: Stores, owner: str, log: ConversationLogStore
) -> None:
    todo = await todo_repository.create(TodoDocument(user_id=owner, title="Fix the logo"))
    chat = Chat(await get_or_create_todo_conversation(owner, todo.id, todo.title), owner, log)
    await chat.every_kind()

    await TodoService.delete_todo(todo.id, owner)
    await _run_what_is_owed()

    assert stores.left() == set()


@pytest.mark.regression
async def test_starting_onboarding_over_deletes_the_files_of_the_chats_it_deletes(
    stores: Stores,
    owner: str,
    log: ConversationLogStore,
    open_chat: OpenChat,
    pg_engine: AsyncEngine,
) -> None:
    todo = await todo_repository.create(
        TodoDocument(user_id=owner, title="Try GAIA", labels=[ONBOARDING_LABEL])
    )
    second = await todo_repository.create(
        TodoDocument(user_id=owner, title="Ask GAIA", labels=[ONBOARDING_LABEL])
    )
    for seeded in (todo, second):
        await Chat(
            await get_or_create_todo_conversation(owner, seeded.id, seeded.title), owner, log
        ).every_kind()
    demo = await open_chat(owner)
    await demo.every_kind()
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("UPDATE conversations SET is_onboarding_demo = true WHERE conversation_id = :id"),
            {"id": demo.id},
        )

    with patch(
        "app.services.onboarding.onboarding_service.abort_active_intelligence_job", AsyncMock()
    ):
        await reset_onboarding(owner, keep_connections=True)
    await _run_what_is_owed()

    assert stores.left() == set()


async def test_a_temporary_chat_that_is_over_leaves_no_files(
    stores: Stores, owner: str, open_chat: OpenChat, pg_engine: AsyncEngine
) -> None:
    chat = await open_chat(owner)
    await chat.every_kind()
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE conversations SET temporary = 'without_memory', temporary_ended_at = now()"
                " WHERE conversation_id = :id"
            ),
            {"id": chat.id},
        )

    assert await delete_over_temporary_chats(datetime.now(UTC)) == 1
    await _run_what_is_owed()

    assert stores.left() == set()


@pytest.mark.regression
async def test_a_crash_right_after_the_delete_still_deletes_the_files(
    stores: Stores, owner: str, open_chat: OpenChat
) -> None:
    chat = await open_chat(owner)
    await chat.every_kind()
    folder = stores.folder(owner, chat.id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "report.md").write_text("mine")

    # The process dies once the rows are gone: nothing after the commit runs.
    assert await conversation_repository.delete(chat.id, user_id=owner)
    await _run_what_is_owed()

    assert stores.left() == set()


async def test_a_chat_opened_again_under_its_old_id_keeps_what_it_has_since(
    stores: Stores, owner: str, open_chat: OpenChat, pg_engine: AsyncEngine
) -> None:
    chat = await open_chat(owner)
    await chat.document()
    await delete_conversation(chat.id, AuthenticatedUser(user_id=owner))
    # Another tab still had it open, and sent a file before the outbox ran.
    await ensure_postgres_conversation(pg_engine, chat.id, owner)
    await chat.picture()
    [picture] = await file_repository.find_for_conversation(chat.id, owner)

    await _run_what_is_owed()

    assert stores.cloud.names() == {picture.public_id}
    assert stores.folder(owner, chat.id).is_dir()


async def test_a_worker_that_dies_before_saying_it_is_done_has_it_run_again(
    stores: Stores, owner: str, open_chat: OpenChat, pg_engine: AsyncEngine
) -> None:
    chat = await open_chat(owner)
    await chat.every_kind()
    await delete_conversation(chat.id, AuthenticatedUser(user_id=owner))
    await _run_what_is_owed()
    async with pg_engine.begin() as connection:
        await connection.execute(text("UPDATE outbox SET status = 'pending', run_after = now()"))

    assert (await drain_outbox())[OutboxOutcome.DONE] == 2

    assert stores.left() == set()


@pytest.mark.regression
async def test_files_a_broken_store_kept_are_deleted_once_it_is_back(
    stores: Stores, owner: str, open_chat: OpenChat, pg_engine: AsyncEngine
) -> None:
    chat = await open_chat(owner)
    await chat.every_kind()
    stores.cloud.down = True
    await delete_conversation(chat.id, AuthenticatedUser(user_id=owner))
    await _run_what_is_owed()
    # What Cloudinary's trouble does not touch is gone already.
    assert stores.left() == stores.cloud.names() != set()

    stores.cloud.down = False
    await _bring_retries_forward(pg_engine)
    await _run_what_is_owed()

    assert stores.left() == set()


@pytest.mark.regression
async def test_a_folder_out_of_reach_when_its_chat_was_deleted_goes_once_it_is_back(
    stores: Stores, owner: str, open_chat: OpenChat, pg_engine: AsyncEngine
) -> None:
    chat = await open_chat(owner)
    folder = stores.folder(owner, chat.id)
    folder.mkdir(parents=True)
    (folder / "report.md").write_text("what GAIA wrote")

    stores.mounted = False
    await delete_conversation(chat.id, AuthenticatedUser(user_id=owner))
    await _run_what_is_owed()
    assert folder.is_dir()

    stores.mounted = True
    await _bring_retries_forward(pg_engine)
    await _run_what_is_owed()
    assert not folder.exists()


@pytest.mark.regression
async def test_erasing_the_account_deletes_the_files_of_a_chat_deleted_before_it(
    stores: Stores, owner: str, open_chat: OpenChat, pg_engine: AsyncEngine
) -> None:
    chat = await open_chat(owner)
    await chat.every_kind()
    stores.cloud.down = True
    await delete_conversation(chat.id, AuthenticatedUser(user_id=owner))
    for _ in range(OUTBOX_MAX_ATTEMPTS):
        await drain_outbox()
        await _bring_retries_forward(pg_engine)
    stores.cloud.down = False
    # The outbox has given the files up, so only the erasure can still find them.
    await _run_what_is_owed()
    assert stores.left()

    user = present(await user_repository.get(owner))
    for step in STEPS:
        if step.name in {"deleted_chats", "files", "screenshots"}:
            await step.run(user)

    assert stores.left() == set()


@pytest.mark.regression
async def test_erasing_the_account_deletes_the_files_of_the_chats_it_still_has(
    stores: Stores, owner: str, open_chat: OpenChat
) -> None:
    await (await open_chat(owner)).every_kind()

    user = present(await user_repository.get(owner))
    for step in STEPS:
        if step.name in {"deleted_chats", "files", "screenshots"}:
            await step.run(user)

    assert (stores.cloud.assets, stores.bucket.objects) == ({}, {})


@pytest.mark.regression
async def test_removing_one_document_from_a_chat_deletes_it(
    stores: Stores, owner: str, open_chat: OpenChat
) -> None:
    chat = await open_chat(owner)
    await chat.document()
    [document] = await file_repository.find_for_conversation(chat.id, owner)

    await FileService.delete(document.file_id, owner)

    assert stores.cloud.assets == {}


@pytest.mark.regression
async def test_a_document_the_store_kept_is_still_there_to_remove_again(
    stores: Stores, owner: str, open_chat: OpenChat
) -> None:
    chat = await open_chat(owner)
    await chat.document()
    [document] = await file_repository.find_for_conversation(chat.id, owner)

    stores.cloud.down = True
    with pytest.raises((HTTPException, ExceptionGroup)):
        await FileService.delete(document.file_id, owner)
    stores.cloud.down = False
    await FileService.delete(document.file_id, owner)

    assert stores.cloud.assets == {}


@pytest.mark.regression
async def test_thousands_of_files_go_a_few_at_a_time_and_one_stuck_file_holds_back_only_itself(
    stores: Stores, owner: str, open_chat: OpenChat, pg_engine: AsyncEngine
) -> None:
    chat = await open_chat(owner)
    many = [f"file_{n}_scan.pdf" for n in range(2500)]
    stores.cloud.assets = {("raw", name): datetime.now(UTC) for name in many}
    stores.cloud.keeps = {many[0]}
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO files (file_id, filename, type, size, url, public_id, user_id, conversation_id)"
                " VALUES (:name, 'scan.pdf', 'application/pdf', 1, :url, :name, :owner, :chat)"
            ),
            [
                {
                    "name": name,
                    "url": asset_url("raw", name),
                    "owner": owner,
                    "chat": chat.id,
                }
                for name in many
            ],
        )

    await delete_conversation(chat.id, AuthenticatedUser(user_id=owner))
    async with pg_engine.connect() as connection:
        most = await connection.scalar(
            text("SELECT max(jsonb_array_length(payload -> 'urls')) FROM outbox")
        )
    assert most == 100
    await _run_what_is_owed()
    assert stores.left() == {many[0]}

    stores.cloud.keeps = set()
    await _bring_retries_forward(pg_engine)
    await _run_what_is_owed()
    assert stores.left() == set()
