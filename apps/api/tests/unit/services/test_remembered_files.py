"""Attaching a file through an app action: the run's chat decides whether it may come from the memory folders."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
import pytest

from app.constants.chat import TemporaryChat
from app.models.mail_models import AttachmentReference
from app.services import remembered_files, share_service
from app.services.composio import attachments
from app.services.remembered_files import REMEMBERED_FILES_REFUSAL
from app.utils.errors import AppError

MEMORY_FILE = "/workspace/memory/user.md"


def _config(temporary: TemporaryChat | None) -> RunnableConfig:
    return {"configurable": {"user_id": "u1", "temporary": temporary}}


def _attach(path: str) -> str:
    """Attach as a Composio hook does: from a sync tool body that is handed no config."""
    ref = AttachmentReference(workspace_path=path)
    attachments.resolve_attachments_sync("u1", [ref], tool="GMAIL_SEND_EMAIL", toolkit="gmail")
    return "sent"


def _share(path: str) -> str:
    return share_service.mint_share_url(user_id="u1", workspace_path=path)


@pytest.fixture(autouse=True)
def files():
    found = MagicMock(return_value=Path("/mnt/jfs/users/u1/file"))
    uploaded = MagicMock(name="file", mimetype="text/plain", s3key="k")
    uploaded.name = "file"
    with (
        patch.object(attachments, "resolve_user_file_sync", found),
        patch.object(share_service, "resolve_user_file_sync", found),
        patch.object(share_service, "_assert_secure_host"),
        patch.object(share_service, "_serializer"),
        patch.object(attachments, "FileUploadable") as uploadable,
        patch("app.services.composio.composio_service.get_composio_service"),
    ):
        uploadable.from_path.return_value = uploaded
        yield found


@pytest.mark.parametrize("send", [_attach, _share])
async def test_memories_off_refuses_to_send_a_remembered_file_before_it_is_read(
    send, files: MagicMock
) -> None:
    tool = StructuredTool.from_function(send, name="send", description="send")
    with pytest.raises((AppError, ValueError)) as refused:
        await tool.ainvoke({"path": MEMORY_FILE}, config=_config(TemporaryChat.WITHOUT_MEMORY))
    said = refused.value.message if isinstance(refused.value, AppError) else str(refused.value)
    assert REMEMBERED_FILES_REFUSAL in said
    files.assert_not_called()


@pytest.mark.parametrize("send", [_attach, _share])
@pytest.mark.parametrize(
    ("path", "temporary"),
    [
        (MEMORY_FILE, None),
        (MEMORY_FILE, TemporaryChat.WITH_MEMORY),
        ("/workspace/sessions/c1/report.md", TemporaryChat.WITHOUT_MEMORY),
    ],
)
async def test_any_other_send_goes_through(
    send, path: str, temporary: TemporaryChat | None, files: MagicMock
) -> None:
    tool = StructuredTool.from_function(send, name="send", description="send")
    await tool.ainvoke({"path": path}, config=_config(temporary))
    files.assert_called_once_with("u1", path.removeprefix("/workspace/"))


@pytest.mark.parametrize("send", [_attach, _share])
async def test_a_link_is_followed_in_the_senders_own_workspace(send) -> None:
    leads = MagicMock(return_value=False)
    tool = StructuredTool.from_function(send, name="send", description="send")
    with patch.object(remembered_files, "leads_into", leads):
        await tool.ainvoke(
            {"path": "/workspace/link.md"}, config=_config(TemporaryChat.WITHOUT_MEMORY)
        )
    leads.assert_called_once_with("u1", "link.md", ("memory", "gaia-tasks"))


async def test_the_users_own_root_is_the_one_a_link_is_followed_in() -> None:
    leads = MagicMock(return_value=True)
    with patch.object(remembered_files, "leads_into", leads), pytest.raises(ValueError):
        await remembered_files.require_open_path(
            _config(TemporaryChat.WITHOUT_MEMORY), "/workspace/sessions/c1/link"
        )
    leads.assert_called_once_with("u1", "sessions/c1/link", ("memory", "gaia-tasks"))
