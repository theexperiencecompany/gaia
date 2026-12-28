"""Every /sessions route serves only the caller's own conversation; any other id is a 404."""

from pathlib import Path
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
import pytest

from app.services.storage import JuiceFSUnavailable
from tests.conftest import FAKE_USER, FAKE_USER_2
from tests.helpers import last_await, present
from tests.workspace_paths import in_workspace

_MODULE = "app.api.v1.endpoints.sessions"

_ROUTES = [
    ("GET", "artifacts", None),
    ("GET", "artifacts/out/report.pdf", None),
    ("GET", "uploads", None),
    ("GET", "uploads/photo.png", None),
    ("POST", "pin", {"path": "out/report.pdf"}),
]


@pytest.mark.parametrize("conv_id", ["conv-of-user-2", "conv-nobody-made"])
@pytest.mark.parametrize(("method", "suffix", "body"), _ROUTES)
async def test_a_conversation_the_user_does_not_own_is_not_found(
    client: AsyncClient,
    owned_conversations: set[tuple[str, str]],
    conv_id: str,
    method: str,
    suffix: str,
    body: dict[str, str] | None,
) -> None:
    """A foreign conversation answers exactly like a missing one, so ids cannot be probed."""
    owned_conversations.add(("conv-of-user-2", FAKE_USER_2.user_id))
    with (
        patch(f"{_MODULE}.list_artifacts", new_callable=AsyncMock) as list_artifacts,
        patch(f"{_MODULE}.list_user_uploaded", new_callable=AsyncMock) as list_uploaded,
        patch(f"{_MODULE}.resolve_session_path", new_callable=AsyncMock) as resolve,
        patch(f"{_MODULE}.pin_session_artifact", new_callable=AsyncMock) as pin,
    ):
        resp = await client.request(method, f"/api/v1/sessions/{conv_id}/{suffix}", json=body)

    assert resp.status_code == 404
    assert resp.json() == {"message": "Conversation not found", "code": "CONVERSATION_NOT_FOUND"}
    for storage_call in (list_artifacts, list_uploaded, resolve, pin):
        storage_call.assert_not_called()


@pytest.mark.parametrize(
    ("suffix", "storage", "asked"),
    [
        ("artifacts", "list_artifacts", ()),
        ("artifacts/out/report.txt", "resolve_session_path", ("artifacts", "out/report.txt")),
        ("uploads", "list_user_uploaded", ()),
        ("uploads/report.txt", "resolve_session_path", ("uploaded", "report.txt")),
    ],
)
async def test_the_owner_reaches_their_workspace(
    client: AsyncClient,
    owned_conversations: set[tuple[str, str]],
    tmp_path: Path,
    suffix: str,
    storage: str,
    asked: tuple[str, ...],
) -> None:
    owned_conversations.add(("conv-own", FAKE_USER.user_id))
    stored = tmp_path / "report.txt"
    stored.write_text("hello")
    with (
        patch(f"{_MODULE}.list_artifacts", new_callable=AsyncMock, return_value=[]) as listed,
        patch(f"{_MODULE}.list_user_uploaded", new_callable=AsyncMock, return_value=[]) as uploads,
        patch(
            f"{_MODULE}.resolve_session_path",
            new_callable=AsyncMock,
            return_value=in_workspace(stored),
        ) as resolve,
    ):
        resp = await client.get(f"/api/v1/sessions/conv-own/{suffix}")

    assert resp.status_code == 200, resp.text
    called = {"list_artifacts": listed, "list_user_uploaded": uploads}.get(storage, resolve)
    assert last_await(present(called)).args == (FAKE_USER.user_id, "conv-own", *asked)


@pytest.mark.parametrize("folder", ["artifacts", "uploads"])
@pytest.mark.parametrize(
    ("raised", "status", "message"),
    [
        (ValueError("escapes"), 400, "Invalid path"),
        (FileNotFoundError("gone"), 404, "File not found"),
        (JuiceFSUnavailable("mount down"), 503, "Workspace storage offline"),
    ],
)
async def test_a_file_that_cannot_be_served_is_the_envelope(
    client: AsyncClient,
    owned_conversations: set[tuple[str, str]],
    folder: str,
    raised: Exception,
    status: int,
    message: str,
) -> None:
    owned_conversations.add(("conv-own", FAKE_USER.user_id))
    with patch(f"{_MODULE}.resolve_session_path", new_callable=AsyncMock, side_effect=raised):
        resp = await client.get(f"/api/v1/sessions/conv-own/{folder}/report.txt")

    assert (resp.status_code, resp.json()) == (status, {"message": message})
