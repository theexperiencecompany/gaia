"""The vault tools, called the way the executor calls them: names and places for the model, a card or a link for the user."""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool

from app.agents.tools.vault_tools import list_vault_items, request_secret
from app.constants.chat import SECRET_REQUEST_CARD
from app.constants.vault import SecretRequestKind
from app.constants.waits import WaitCondition
from app.models.secret_request_models import SecretRequest
from app.models.tool_card_registry import tool_card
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


def _config(
    source_category: str,
    execution_mode: str = "interactive",
    conversation_id: str | None = "conv-1",
) -> RunnableConfig:
    return {
        "configurable": {
            "user_id": USER_ID,
            "conversation_id": conversation_id,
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
    source_category: str,
    execution_mode: str = "interactive",
    conversation_id: str | None = "conv-1",
    **args: Any,
) -> tuple[str, dict[str, AsyncMock], list[object]]:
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
        tool_input: dict[str, Any] = {
            "kind": "login",
            "name": "GitHub",
            "reason": "to sign in",
            "site": "github.com",
            **args,
        }
        said = await request_secret.ainvoke(
            tool_input, config=_config(source_category, execution_mode, conversation_id)
        )
    return said, fakes, writes


async def test_in_the_app_the_user_gets_a_card_and_the_chat_gets_no_link() -> None:
    said, fakes, _ = await _ask("ui")

    assert "card" in said
    fakes["tell_secret_link"].assert_not_awaited()
    [target] = [call.args[1] for call in fakes["open_request"].await_args_list]
    assert target.hosts == ["github.com"]
    assert fakes["open_request"].await_args.kwargs == {"by_link": False}
    fakes["wait_for_user"].assert_awaited_once()


async def test_in_a_chat_app_the_user_gets_the_short_link_and_the_model_never_repeats_it() -> None:
    said, fakes, _ = await _ask("bot")

    fakes["tell_secret_link"].assert_awaited_once()
    assert fakes["tell_secret_link"].await_args.args[4] == LINK
    assert LINK not in said
    assert fakes["open_request"].await_args.kwargs == {"by_link": True}


async def test_a_background_run_asks_nobody_and_records_it_instead() -> None:
    said, fakes, _ = await _ask("ui", execution_mode="background")

    fakes["open_request"].assert_not_awaited()
    assert "No user is present" in said


async def test_a_login_with_no_site_is_not_asked() -> None:
    with patch(f"{MODULE}.open_request", AsyncMock()) as opened:
        said = await request_secret.ainvoke(
            {"kind": "login", "name": "GitHub", "reason": "to sign in"}, config=_config("ui")
        )

    opened.assert_not_awaited()
    assert said == "Not asked: a login needs the site it signs in to."


async def test_each_item_is_one_line_and_an_empty_vault_says_so() -> None:
    bare = _item().model_copy(
        update={"id": "item-2", "name": "Notes", "hosts": [], "has_totp": False, "grants": []}
    )
    multi = _item().model_copy(
        update={
            "id": "item-3",
            "name": "Two sites",
            "hosts": ["a.com", "b.com"],
            "has_totp": False,
            "grants": [
                VaultGrantResponse(id=1, scope="a.com", place="a.com", granted_at=NOW),
                VaultGrantResponse(id=2, scope="b.com", place="b.com", granted_at=NOW),
            ],
        }
    )

    with patch(f"{MODULE}.list_items", AsyncMock(return_value=[bare, multi])) as listing:
        listed = await list_vault_items.ainvoke({}, config=_config("ui"))
    with patch(f"{MODULE}.list_items", AsyncMock(return_value=[])):
        empty = await list_vault_items.ainvoke({}, config=_config("ui"))

    assert listed == (
        "- Notes (id item-2): login for no site; approved: nowhere yet\n"
        "- Two sites (id item-3): login for a.com, b.com; approved: a.com, b.com"
    )
    assert empty == "The user's vault is empty."
    listing.assert_awaited_once_with(USER_ID)


async def test_a_login_asks_for_a_2fa_key_only_when_the_model_does() -> None:
    _, plain, _ = await _ask("ui")
    _, with_key, _ = await _ask("ui", with_totp=True)
    _, key_note, _ = await _ask("ui", kind="api_key", with_totp=True)

    asked = [f["open_request"].await_args.args[1].with_totp for f in (plain, with_key, key_note)]
    assert asked == [False, True, False]


async def test_a_name_the_vault_refuses_is_not_asked_and_says_why() -> None:
    said, fakes, _ = await _ask("ui", name="")

    assert said == "Not asked: String should have at least 1 character"
    fakes["open_request"].assert_not_awaited()


async def test_a_background_run_tells_the_model_where_the_user_adds_it() -> None:
    said, _, _ = await _ask("ui", execution_mode="background")

    assert said == (
        "No user is present in a background run to save GitHub. Record in your result that "
        "the user needs to add it to their vault (Settings, Vault), then carry on."
    )


async def test_the_request_is_opened_and_waited_on_for_this_user_and_conversation() -> None:
    _, fakes, _ = await _ask("ui", reason="  to sign in  ")

    assert fakes["open_request"].await_args.args[0] == USER_ID
    assert fakes["open_request"].await_args.args[2:] == ("to sign in", "conv-1")
    run, user_id, condition, request_id, name = fakes["wait_for_user"].await_args.args
    assert (run.stream_id, user_id, condition, request_id, name) == (
        "stream-1",
        USER_ID,
        WaitCondition.SECRET_SAVED,
        "req-1",
        "GitHub",
    )


async def test_in_the_app_the_card_carries_the_request_preview() -> None:
    said, fakes, writes = await _ask("ui")

    preview = fakes["preview"].return_value
    assert writes == [tool_card(SECRET_REQUEST_CARD, preview)]
    assert said.startswith("A card asking the user to save GitHub has been shown. ")
    assert fakes["preview"].await_args.args[0].id == "req-1"


async def test_in_a_chat_app_the_link_goes_to_this_chat_under_a_stable_key() -> None:
    said, fakes, writes = await _ask("bot")

    assert writes == []
    assert fakes["tell_secret_link"].await_args.args == (
        "conv-1",
        USER_ID,
        "Add GitHub to your vault",
        "stream-1:req-1",
        LINK,
    )
    assert fakes["link_for"].await_args.args[0].id == "req-1"
    assert said.startswith("The link where they save GitHub is being sent to the user")


async def test_a_chat_app_run_with_no_chat_has_nowhere_to_send_the_link() -> None:
    said, fakes, _ = await _ask("bot", conversation_id=None)

    assert said == "Not asked: there is no chat to send the link for GitHub to."
    fakes["tell_secret_link"].assert_not_awaited()


async def test_a_call_that_names_no_2fa_preference_asks_for_none() -> None:
    opened = AsyncMock(side_effect=lambda user, target, *_a, **_k: _request(target))
    shown = SecretRequestPreview(
        request_id="req-1",
        kind=SecretRequestKind.VAULT_ITEM,
        title="Add GitHub to your vault",
        purpose="to sign in",
        fields=[],
        expires_at=NOW,
    )
    fakes = {
        "open_request": opened,
        "wait_for_user": AsyncMock(),
        "preview": AsyncMock(return_value=shown),
    }

    with (
        patch.multiple(MODULE, **fakes),
        patch(f"{MODULE}.current_stream_writer", return_value=lambda _event: None),
    ):
        assert isinstance(request_secret, StructuredTool)
        assert request_secret.coroutine is not None
        await request_secret.coroutine(
            kind=VaultItemKind.LOGIN,
            name="GitHub",
            reason="to sign in",
            config=_config("ui"),
            site="github.com",
        )

    assert opened.await_args.args[1].with_totp is False
