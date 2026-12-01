"""The vault tools, called the way the executor calls them: names and places for the model, a card or a link for the user."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig

from app.agents.tools.vault_tools import list_vault_items, request_secret
from app.constants.vault import SecretRequestKind
from app.models.secret_request_models import SecretRequest
from app.models.vault_db_models import VaultItemKind
from app.schemas.vault import (
    SecretRequestPreview,
    VaultGrantResponse,
    VaultItemResponse,
    VaultItemTarget,
)

MODULE = "app.agents.tools.vault_tools"
USER_ID = "507f1f77bcf86cd799439011"
NOW = datetime(2026, 12, 1, tzinfo=UTC)
LINK = "https://web.test/secret/code-1"


def _config(source_category: str, execution_mode: str = "interactive") -> RunnableConfig:
    return {
        "configurable": {
            "user_id": USER_ID,
            "conversation_id": "conv-1",
            "stream_id": "stream-1",
            "source_category": source_category,
            "execution_mode": execution_mode,
        }
    }


def _item() -> VaultItemResponse:
    return VaultItemResponse(
        id="item-1",
        name="GitHub",
        kind=VaultItemKind.LOGIN,
        hosts=["github.com"],
        has_username=True,
        has_totp=True,
        has_notes=False,
        created_at=NOW,
        secret_updated_at=NOW,
        grants=[VaultGrantResponse(id=1, scope="github.com", place="github.com", granted_at=NOW)],
    )


async def test_the_model_reads_each_item_by_name_and_place_only() -> None:
    with patch(f"{MODULE}.list_items", AsyncMock(return_value=[_item()])):
        listed = await list_vault_items.ainvoke({}, config=_config("ui"))

    assert listed == (
        "- GitHub (id item-1): login for github.com; has a 2FA key; approved: github.com"
    )


def _request(target: VaultItemTarget) -> SecretRequest:
    return SecretRequest(
        id="req-1", user_id=USER_ID, target=target, reason="to sign in", expires_at=NOW
    )


async def _ask(
    source_category: str, execution_mode: str = "interactive"
) -> tuple[str, dict[str, AsyncMock]]:
    opened = AsyncMock(side_effect=lambda user, target, *_a, **_k: _request(target))
    fakes = {
        "open_request": opened,
        "wait_for_user": AsyncMock(),
        "tell_secret_link": AsyncMock(),
        "link_for": AsyncMock(return_value=LINK),
        "preview": AsyncMock(
            return_value=SecretRequestPreview(
                request_id="req-1",
                kind=SecretRequestKind.VAULT_ITEM,
                title="Add GitHub to your vault",
                purpose="to sign in",
                site="github.com",
                fields=[],
                expires_at=NOW,
            )
        ),
    }
    writes: list[object] = []
    with (
        patch.multiple(MODULE, **fakes),
        patch(f"{MODULE}.current_stream_writer", return_value=writes.append),
    ):
        said = await request_secret.ainvoke(
            {"kind": "login", "name": "GitHub", "reason": "to sign in", "site": "github.com"},
            config=_config(source_category, execution_mode),
        )
    return said, fakes


async def test_in_the_app_the_user_gets_a_card_and_the_chat_gets_no_link() -> None:
    said, fakes = await _ask("ui")

    assert "card" in said
    fakes["tell_secret_link"].assert_not_awaited()
    [target] = [call.args[1] for call in fakes["open_request"].await_args_list]
    assert target.hosts == ["github.com"]
    assert fakes["open_request"].await_args.kwargs == {"by_link": False}
    fakes["wait_for_user"].assert_awaited_once()


async def test_in_a_chat_app_the_user_gets_the_short_link_and_the_model_never_repeats_it() -> None:
    said, fakes = await _ask("bot")

    fakes["tell_secret_link"].assert_awaited_once()
    assert fakes["tell_secret_link"].await_args.args[4] == LINK
    assert LINK not in said
    assert fakes["open_request"].await_args.kwargs == {"by_link": True}


async def test_a_background_run_asks_nobody_and_records_it_instead() -> None:
    said, fakes = await _ask("ui", execution_mode="background")

    fakes["open_request"].assert_not_awaited()
    assert "No user is present" in said


async def test_a_login_with_no_site_is_not_asked() -> None:
    with patch(f"{MODULE}.open_request", AsyncMock()) as opened:
        said = await request_secret.ainvoke(
            {"kind": "login", "name": "GitHub", "reason": "to sign in"}, config=_config("ui")
        )

    opened.assert_not_awaited()
    assert said == "Not asked: a login needs the site it signs in to."
