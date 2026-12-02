"""bash with vault secrets: each item is opened once under this call's approval, set as an env var, and scrubbed from output."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.runnables import RunnableConfig

from app.agents.tools.coding.bash_tool import build_bash_tool
from app.constants.connectors import CONNECTOR_REDACTION
from app.constants.vault import VaultItemKind, VaultUseKind
from app.services.vault.consent import VaultUse, VaultUseRefusedError
from app.services.vault.resolve import ResolvedItem

MODULE = "app.agents.tools.coding.bash_tool"
CONFIG = RunnableConfig(configurable={"user_id": "u1", "stream_id": "s1", "approval_id": "ap-1"})
OPENAI_KEY = "sk-live-0123456789abcdefABCDEF"


def _item(secret: str) -> ResolvedItem:
    return ResolvedItem(
        item_id="item-1",
        name="OpenAI",
        kind=VaultItemKind.API_KEY,
        site=None,
        include_subdomains=False,
        secret=secret,
    )


def _sbx() -> AsyncMock:
    sbx = AsyncMock()
    sbx.sandbox_id = "sbx-9"
    sbx.commands = SimpleNamespace(
        run=AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="ok", stderr=""))
    )
    sbx.files = AsyncMock()
    return sbx


def _acquire(sbx: object) -> MagicMock:
    manager = MagicMock()
    manager.__aenter__ = AsyncMock(return_value=sbx)
    manager.__aexit__ = AsyncMock(return_value=False)
    return MagicMock(return_value=manager)


async def _bash(sbx: AsyncMock, args: dict[str, Any], resolve: AsyncMock) -> str:
    with (
        patch(f"{MODULE}.acquire_sandbox", new=_acquire(sbx)),
        patch(f"{MODULE}.resolve_use", new=resolve),
        patch(f"{MODULE}.safe_emit"),
    ):
        return await build_bash_tool().ainvoke(args, config=CONFIG)


async def test_each_var_is_set_from_its_item_opened_under_this_calls_approval() -> None:
    sbx = _sbx()
    resolve = AsyncMock(return_value=_item(OPENAI_KEY))
    with (
        patch(f"{MODULE}.acquire_sandbox", new=_acquire(sbx)),
        patch(f"{MODULE}.resolve_use", new=resolve),
        patch(f"{MODULE}.safe_emit") as emit,
    ):
        await build_bash_tool().ainvoke(
            {"command": "env", "secrets": {"OPENAI_API_KEY": "OpenAI"}}, config=CONFIG
        )

    run_id = emit.call_args_list[0].args[0]["bash_data"]["id"]
    resolve.assert_awaited_once_with("u1", VaultUse("OpenAI", VaultUseKind.SANDBOX), run_id, "ap-1")
    assert sbx.commands.run.await_args.kwargs["envs"] == {"OPENAI_API_KEY": OPENAI_KEY}


async def test_two_vars_from_one_item_open_it_once() -> None:
    sbx = _sbx()
    resolve = AsyncMock(return_value=_item(OPENAI_KEY))

    await _bash(
        sbx,
        {"command": "env", "secrets": {"OPENAI_API_KEY": "OpenAI", "OPENAI_KEY": "OpenAI"}},
        resolve,
    )

    resolve.assert_awaited_once()
    assert sbx.commands.run.await_args.kwargs["envs"] == {
        "OPENAI_API_KEY": OPENAI_KEY,
        "OPENAI_KEY": OPENAI_KEY,
    }


async def test_the_vault_env_joins_the_execute_env_it_does_not_replace_it() -> None:
    sbx = _sbx()
    execute_env = {"GAIA_EXECUTE_TOKEN": "tok-1"}
    with (
        patch(f"{MODULE}.sandbox_execute_enabled", return_value=True),
        patch(f"{MODULE}.is_code_mode_enabled", return_value=True),
        patch(f"{MODULE}.seed_execute_client", new=AsyncMock()),
        patch(f"{MODULE}.mint_execute_env", return_value=execute_env),
    ):
        await _bash(
            sbx,
            {"command": "env", "secrets": {"OPENAI_API_KEY": "OpenAI"}},
            AsyncMock(return_value=_item(OPENAI_KEY)),
        )

    assert sbx.commands.run.await_args.kwargs["envs"] == {
        "GAIA_EXECUTE_TOKEN": "tok-1",
        "OPENAI_API_KEY": OPENAI_KEY,
    }


async def test_a_background_command_is_refused_before_anything_is_opened() -> None:
    sbx = _sbx()
    resolve = AsyncMock(return_value=_item(OPENAI_KEY))

    told = await _bash(
        sbx,
        {"command": "sleep 9", "background": True, "secrets": {"OPENAI_API_KEY": "OpenAI"}},
        resolve,
    )

    assert told == "Error: vault secrets are set only for a foreground command"
    resolve.assert_not_awaited()
    sbx.commands.run.assert_not_awaited()


async def test_a_var_name_that_is_not_an_env_name_is_refused_naming_the_first() -> None:
    sbx = _sbx()
    resolve = AsyncMock(return_value=_item(OPENAI_KEY))

    told = await _bash(
        sbx,
        {"command": "env", "secrets": {"OPENAI_API_KEY": "OpenAI", "bad-name": "A", "1x ": "B"}},
        resolve,
    )

    assert told == "Error: 'bad-name' is not an env var name (A-Z, 0-9 and _)"
    resolve.assert_not_awaited()
    sbx.commands.run.assert_not_awaited()


async def test_an_item_the_user_has_not_approved_ends_the_call_saying_why() -> None:
    sbx = _sbx()
    resolve = AsyncMock(side_effect=VaultUseRefusedError("The user has not approved 'OpenAI'"))

    told = await _bash(sbx, {"command": "env", "secrets": {"OPENAI_API_KEY": "OpenAI"}}, resolve)

    assert told == "Error: The user has not approved 'OpenAI'"
    sbx.commands.run.assert_not_awaited()


async def test_a_value_the_command_prints_is_masked_in_each_stream_and_in_the_result() -> None:
    sbx = _sbx()
    emitted: list[dict[str, Any]] = []
    # Longer than the tail a scrubber holds back, so each chunk streams while the command runs.
    printed_out = "o" * 500 + f"key={OPENAI_KEY}\n"
    printed_err = "e" * 500 + f"warn {OPENAI_KEY}\n"

    async def run(command: str, **kwargs: Any) -> SimpleNamespace:
        kwargs["on_stdout"](printed_out)
        kwargs["on_stderr"](printed_err)
        return SimpleNamespace(exit_code=0, stdout=printed_out, stderr=printed_err)

    sbx.commands.run = AsyncMock(side_effect=run)
    with (
        patch(f"{MODULE}.acquire_sandbox", new=_acquire(sbx)),
        patch(f"{MODULE}.resolve_use", new=AsyncMock(return_value=_item(OPENAI_KEY))),
        patch(f"{MODULE}.safe_emit", side_effect=lambda payload, **_: emitted.append(payload)),
    ):
        told = await build_bash_tool().ainvoke(
            {"command": "env", "secrets": {"OPENAI_API_KEY": "OpenAI"}}, config=CONFIG
        )

    streamed: dict[str, str] = {"stdout": "", "stderr": ""}
    for payload in emitted:
        data = payload["bash_data"]
        if data["status"] == "running":
            streamed[data["stream"]] += data["chunk"]
    assert streamed == {
        "stdout": "o" * 500 + f"key={CONNECTOR_REDACTION}\n",
        "stderr": "e" * 500 + f"warn {CONNECTOR_REDACTION}\n",
    }
    assert OPENAI_KEY not in told
    assert told == (
        f"exit_code: 0\n\nstdout:\n{streamed['stdout']}\n\nstderr:\n{streamed['stderr']}"
    )
