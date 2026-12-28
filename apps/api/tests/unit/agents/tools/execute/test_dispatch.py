"""dispatch_tool — validation stands in for constrained decoding; analytics attribute the REAL tool.

These are the proxy's two load-bearing behaviors.
"""

import asyncio
from collections.abc import Container, Iterator
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, cast
from unittest.mock import AsyncMock, MagicMock, patch

from fakeredis.aioredis import FakeRedis
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import InjectedToolCallId, tool
from langgraph.errors import GraphInterrupt
from langgraph.prebuilt import InjectedState
from prometheus_client import REGISTRY
from pydantic import BaseModel, Field, field_validator
import pytest

from app.agents.tools.execute.dispatch import (
    ToolExecutionResult,
    ToolSpace,
    _doc_account_segment,
    _doc_create_guard,
    dispatch_config_for,
    dispatch_tool,
)
from app.agents.tools.execute.effect_claims import (
    StoredEffect,
    call_digest,
    doc_create_key,
)
from app.agents.tools.execute.resolver import ResolvedTool
from app.config.oauth_config import get_integration_by_id
from app.constants.connectors import RUN_CONNECTOR_TOOL
from app.constants.execute import EFFECT_CLAIM_KEY_PREFIX
from app.constants.integrations import ConnectMode, IntegrationStatus
from app.constants.log_tags import LogTag
from app.models.agent_config import ComposioAccountSelection, home_timezone_from_config
from app.models.execute_models import (
    AccountChoice,
    AllowedEffect,
    DispatchError,
    DispatchErrorKind,
    Exposure,
)
from app.models.integration_models import IntegrationAccount, UserIntegrationDocument
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from shared.py.analytics import UserId
from shared.py.analytics.catalog.agents import ToolExecuteFailed, ToolUsed
from tests._harness.waits import never
from tests.connector_factories import make_connector_doc, make_connector_spec, stored_connectors
from tests.helpers import captured_wide_event
from tests.integration_account_factories import EXPIRED_AT

pytestmark = pytest.mark.usefixtures("no_stored_home_timezone")

MODULE = "app.agents.tools.execute.dispatch"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
CONFIG: RunnableConfig = {"configurable": {"user_id": USER_ID}}


class _SendEmailArgs(BaseModel):
    recipient: str = Field(min_length=1)
    subject: str = Field(min_length=1)
    max_results: int = 25


def _tool(name: str = "GMAIL_SEND_EMAIL", schema: object = _SendEmailArgs) -> MagicMock:
    tool = MagicMock()
    tool.name = name
    tool.tool_call_schema = schema
    tool.ainvoke = AsyncMock(return_value={"status": "sent"})
    return tool


@pytest.fixture(autouse=True)
def account_record() -> Iterator[AsyncMock]:
    """Pin the user's accounts on the tool's integration; none on record by default."""
    with patch(
        "app.agents.tools.execute.account_choice.get_account_record", AsyncMock(return_value=None)
    ) as lookup:
        yield lookup


RECONNECT_PROMPT = "A reconnect button has been shown to the user."


@pytest.fixture(autouse=True)
def reconnect_prompt() -> Iterator[AsyncMock]:
    """Stand in for the reconnect card; its copy is pinned in test_connect_request."""
    with patch(
        "app.agents.tools.execute.account_choice.request_integration_connection",
        AsyncMock(return_value=RECONNECT_PROMPT),
    ) as prompt:
        yield prompt


def _gmail_accounts(
    *accounts: IntegrationAccount, primary: str = "ca_work"
) -> UserIntegrationDocument:
    return UserIntegrationDocument(
        user_id=USER_ID,
        integration_id="gmail",
        status=IntegrationStatus.CONNECTED,
        accounts=list(accounts),
        primary_account_id=primary,
    )


WORK = IntegrationAccount(
    id="ca_work",
    connected_account_id="ca_work",
    label="work@acme.com",
    identity={"email": "work@acme.com"},
)
PERSONAL = IntegrationAccount(
    id="ca_personal", connected_account_id="ca_personal", label="me@gmail.com", nickname="Personal"
)


async def _dispatch_send(account: str | None, tool: MagicMock) -> ToolExecutionResult:
    with (
        patch(
            f"{MODULE}.resolve_tool",
            new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
        ),
        patch(f"{MODULE}.capture"),
    ):
        return await dispatch_tool(
            user_id=USER_ID,
            tool_name="GMAIL_SEND_EMAIL",
            data={"recipient": "a@b.c", "subject": "hi"},
            config=CONFIG,
            account=account,
            space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
        )


def _invoked_account(tool: MagicMock) -> object:
    return tool.ainvoke.await_args.kwargs["config"]["metadata"]["composio_account"]


@pytest.mark.unit
class TestAccountChoice:
    async def test_no_account_named_runs_as_the_primary(self, account_record: AsyncMock) -> None:
        account_record.return_value = _gmail_accounts(WORK, PERSONAL)
        tool = _tool()

        result = await _dispatch_send(None, tool)

        assert result.ok is True
        assert _invoked_account(tool) == {"toolkit": "GMAIL", "connected_account_id": "ca_work"}
        account_record.assert_awaited_once_with(USER_ID, "gmail")

    @pytest.mark.parametrize(
        ("name", "account"), [(None, "work@acme.com"), ("me@gmail.com", "Personal")]
    )
    async def test_with_several_accounts_the_result_names_the_one_it_ran_as(
        self, account_record: AsyncMock, name: str | None, account: str
    ) -> None:
        account_record.return_value = _gmail_accounts(WORK, PERSONAL)

        result = await _dispatch_send(name, _tool())

        assert (result.output, result.account) == ({"status": "sent"}, account)

    async def test_with_one_account_the_result_names_none(self, account_record: AsyncMock) -> None:
        account_record.return_value = _gmail_accounts(WORK)

        result = await _dispatch_send(None, _tool())

        assert result.account is None

    @pytest.mark.parametrize(
        ("name", "connected_account_id", "is_primary"),
        [(None, "ca_work", True), ("Personal", "ca_personal", False)],
    )
    async def test_the_wide_event_names_the_account_the_call_ran_as(
        self,
        account_record: AsyncMock,
        name: str | None,
        connected_account_id: str,
        is_primary: bool,
    ) -> None:
        account_record.return_value = _gmail_accounts(WORK, PERSONAL)

        async with captured_wide_event() as event:
            await _dispatch_send(name, _tool())

        assert event["execute"] == {
            "tool": "GMAIL_SEND_EMAIL",
            "connected_account_id": connected_account_id,
            "account_is_primary": is_primary,
            "outcome": "ok",
        }

    @pytest.mark.parametrize("name", ["Personal", "me@gmail.com", " ME@GMAIL.COM "])
    async def test_a_named_account_runs_as_that_account(
        self, account_record: AsyncMock, name: str
    ) -> None:
        account_record.return_value = _gmail_accounts(WORK, PERSONAL)
        tool = _tool()

        await _dispatch_send(name, tool)

        assert _invoked_account(tool) == {
            "toolkit": "GMAIL",
            "connected_account_id": "ca_personal",
        }

    async def test_an_unknown_account_lists_the_real_ones_and_never_runs(
        self, account_record: AsyncMock
    ) -> None:
        account_record.return_value = _gmail_accounts(WORK, PERSONAL)
        tool = _tool()

        result = await _dispatch_send("boss@acme.com", tool)

        assert result.error is not None
        assert result.error.kind is DispatchErrorKind.UNKNOWN_ACCOUNT
        assert '"work@acme.com" (connected)' in result.error.hint
        assert '"Personal" (connected)' in result.error.hint
        tool.ainvoke.assert_not_awaited()

    async def test_an_expired_account_is_refused_and_offered_back_while_another_works(
        self, account_record: AsyncMock, reconnect_prompt: AsyncMock
    ) -> None:
        dead = PERSONAL.model_copy(update={"expired_at": EXPIRED_AT})
        account_record.return_value = _gmail_accounts(WORK, dead)
        tool = _tool()

        result = await _dispatch_send("Personal", tool)

        assert result.error is not None
        assert result.error.kind is DispatchErrorKind.ACCOUNT_EXPIRED
        assert result.error.hint == RECONNECT_PROMPT
        reconnect_prompt.assert_awaited_once_with(
            "gmail", "Gmail", USER_ID, mode=ConnectMode.RECONNECT, account=dead
        )
        tool.ainvoke.assert_not_awaited()

    async def test_with_every_account_dead_the_call_runs_into_the_reconnect_path(
        self, account_record: AsyncMock
    ) -> None:
        """No alternative exists, so the tool's own dead-account handling shows the connect card."""
        dead = WORK.model_copy(update={"expired_at": EXPIRED_AT})
        account_record.return_value = _gmail_accounts(dead)
        tool = _tool()

        await _dispatch_send(None, tool)

        assert _invoked_account(tool) == {"toolkit": "GMAIL", "connected_account_id": "ca_work"}

    async def test_an_account_on_a_tool_without_accounts_is_ignored_and_the_call_runs(
        self,
    ) -> None:
        tool = _tool(name="todo_create")
        with patch(
            f"{MODULE}.resolve_tool",
            new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=False)),
        ):
            async with captured_wide_event() as event:
                result = await dispatch_tool(
                    user_id=USER_ID,
                    tool_name="todo_create",
                    data={"recipient": "a@b.c", "subject": "hi"},
                    config=CONFIG,
                    account="work",
                    space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
                )

        assert result.ok is True
        assert result.error is None
        assert event["warnings"] == [
            {
                "msg": f"{LogTag.TOOL} execute: account ignored, tool has no accounts",
                "tool_name": "todo_create",
            }
        ]
        tool.ainvoke.assert_awaited_once()
        assert "composio_account" not in (
            tool.ainvoke.await_args.kwargs["config"].get("metadata") or {}
        )

    async def test_a_personless_run_cannot_choose_an_account(
        self, account_record: AsyncMock
    ) -> None:
        account_record.return_value = _gmail_accounts(WORK, PERSONAL)
        tool = _tool()
        with patch(
            f"{MODULE}.resolve_tool",
            new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
        ):
            result = await dispatch_tool(
                user_id=None,
                tool_name="GMAIL_SEND_EMAIL",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                account="Personal",
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )

        assert result.error is not None
        assert result.error.kind is DispatchErrorKind.UNKNOWN_ACCOUNT
        tool.ainvoke.assert_not_awaited()

    async def test_an_integration_without_composio_ignores_a_named_account_and_runs(
        self, account_record: AsyncMock
    ) -> None:
        account_record.return_value = _gmail_accounts(WORK, PERSONAL)
        tool = _tool()
        with patch(
            "app.agents.tools.execute.account_choice.get_integration_by_tool_slug",
            return_value=get_integration_by_id("perplexity"),
        ):
            result = await _dispatch_send("Personal", tool)

        assert result.ok is True
        tool.ainvoke.assert_awaited_once()
        assert "composio_account" not in (
            tool.ainvoke.await_args.kwargs["config"].get("metadata") or {}
        )

    async def test_the_chosen_account_joins_the_callers_metadata(
        self, account_record: AsyncMock
    ) -> None:
        """Composio wrappers read the user from metadata, so pinning an account must not drop it."""
        account_record.return_value = _gmail_accounts(WORK, PERSONAL)
        tool = _tool()
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture"),
        ):
            await dispatch_tool(
                user_id=USER_ID,
                tool_name="GMAIL_SEND_EMAIL",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=await dispatch_config_for(USER_ID),
                account="Personal",
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )

        assert tool.ainvoke.await_args.kwargs["config"]["metadata"] == {
            "user_id": USER_ID,
            "composio_account": {"toolkit": "GMAIL", "connected_account_id": "ca_personal"},
        }

    async def test_the_usage_event_says_how_many_accounts_and_whether_primary(
        self, account_record: AsyncMock
    ) -> None:
        account_record.return_value = _gmail_accounts(WORK, PERSONAL)
        tool = _tool()
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture") as capture,
        ):
            await dispatch_tool(
                user_id=USER_ID,
                tool_name="GMAIL_SEND_EMAIL",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                account="Personal",
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )

        capture.assert_called_once_with(
            UserId(USER_ID),
            ToolUsed(
                tool_name="GMAIL_SEND_EMAIL",
                via="execute",
                account_count=2,
                account_is_primary=False,
            ),
        )


@pytest.mark.unit
class TestDispatchTool:
    async def test_unknown_tool_is_structured_and_never_invokes(self) -> None:
        with (
            patch(f"{MODULE}.resolve_tool", new=AsyncMock(return_value=None)),
            patch(f"{MODULE}.capture") as capture,
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="NOPE_TOOL",
                data={},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert result.ok is False
        assert result.error is not None
        assert result.error.kind is DispatchErrorKind.UNKNOWN_TOOL
        # Failure is its own event, attributed to the user, with the reason.
        capture.assert_called_once_with(
            UserId(USER_ID),
            ToolExecuteFailed(tool_name="NOPE_TOOL", reason="unknown_tool"),
        )

    async def test_invalid_args_fail_loud_with_pydantic_detail_and_never_invoke(self) -> None:
        tool = _tool()
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture") as capture,
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="GMAIL_SEND_EMAIL",
                data={"recipient": "a@b.c"},  # subject missing
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert result.ok is False
        assert result.error is not None
        assert result.error.kind is DispatchErrorKind.INVALID_ARGS
        assert "subject" in result.error.detail
        tool.ainvoke.assert_not_awaited()
        # The retry-ratio numerator: every validation failure is captured.
        capture.assert_called_once_with(
            UserId(USER_ID),
            ToolExecuteFailed(tool_name="GMAIL_SEND_EMAIL", reason="invalid_args"),
        )

    @pytest.mark.regression
    async def test_invalid_args_detail_names_fields_without_echoing_the_input(self) -> None:
        """Regression: the detail echoed every error's input; one bad browser_act call left 53,804 chars in history."""
        tool = _tool()
        huge = "x" * 50_000
        with patch(
            f"{MODULE}.resolve_tool",
            new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="GMAIL_SEND_EMAIL",
                data={"recipient": huge},  # subject missing
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert result.error is not None
        assert huge[:1000] not in result.error.detail
        assert "subject: Field required" in result.error.detail
        assert len(result.error.detail) < 2_000

    async def test_valid_args_invoke_with_coerced_supplied_fields_only(self) -> None:
        tool = _tool()
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture") as capture,
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="GMAIL_SEND_EMAIL",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert result.ok is True
        assert result.output == {"status": "sent"}
        # exclude_unset: the tool keeps ownership of its own defaults.
        tool.ainvoke.assert_awaited_once_with(
            {"recipient": "a@b.c", "subject": "hi"}, config=CONFIG
        )
        capture.assert_called_once_with(
            UserId(USER_ID),
            ToolUsed(tool_name="GMAIL_SEND_EMAIL", via="execute"),
        )

    async def test_args_the_runtime_injects_are_not_asked_of_the_model(self) -> None:
        @tool("GMAIL_SEND_EMAIL")
        def send(
            to: str,
            tool_call_id: Annotated[str, InjectedToolCallId],
            state: Annotated[dict[str, object], InjectedState],
        ) -> str:
            """Send an email."""
            return to

        gated = _tool(schema=send.tool_call_schema)
        gated.args_schema = send.args_schema
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(gated.name, gated, is_integration=True)),
            ),
            patch(f"{MODULE}.capture"),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="GMAIL_SEND_EMAIL",
                data={"to": "a@b.c"},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert result.ok is True
        gated.ainvoke.assert_awaited_once_with({"to": "a@b.c"}, config=CONFIG)

    async def test_dict_schema_tool_invokes_with_raw_data(self) -> None:
        tool = _tool(name="MCP_DICT_TOOL", schema={"type": "object"})
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture"),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="MCP_DICT_TOOL",
                data={"q": 1},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert result.ok is True
        tool.ainvoke.assert_awaited_once_with({"q": 1}, config=CONFIG)

    async def test_personless_run_skips_analytics_but_still_executes(self) -> None:
        tool = _tool()
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture") as capture,
        ):
            result = await dispatch_tool(
                user_id=None,
                tool_name="GMAIL_SEND_EMAIL",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert result.ok is True
        capture.assert_not_called()


@pytest.mark.unit
class TestObservedShapeRecording:
    async def test_a_successful_integration_dispatch_records_the_output_shape(self) -> None:
        tool = _tool()
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture"),
            patch(f"{MODULE}.record_observed_shape") as record,
            patch(f"{MODULE}.spawn_logged_task") as spawn,
        ):
            await dispatch_tool(
                user_id=USER_ID,
                tool_name="GMAIL_SEND_EMAIL",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        record.assert_called_once_with("GMAIL_SEND_EMAIL", {"status": "sent"}, integration_id=None)
        spawn.assert_called_once()

    async def test_an_mcp_tools_shape_is_recorded_under_its_integration(self) -> None:
        tool = _tool()
        resolved = ResolvedTool(
            tool.name, tool, is_integration=True, mcp_integration_id="custom-notes"
        )
        with (
            patch(f"{MODULE}.resolve_tool", new=AsyncMock(return_value=resolved)),
            patch(f"{MODULE}.capture"),
            patch(f"{MODULE}.record_observed_shape") as record,
            patch(f"{MODULE}.spawn_logged_task"),
        ):
            await dispatch_tool(
                user_id=USER_ID,
                tool_name="GMAIL_SEND_EMAIL",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        record.assert_called_once_with(
            "GMAIL_SEND_EMAIL", {"status": "sent"}, integration_id="custom-notes"
        )

    async def test_internal_tools_and_failures_record_nothing(self) -> None:
        tool = _tool(name="create_todo")
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool("create_todo", tool, is_integration=False)),
            ),
            patch(f"{MODULE}.capture"),
            patch(f"{MODULE}.spawn_logged_task") as spawn,
        ):
            await dispatch_tool(
                user_id=USER_ID,
                tool_name="create_todo",
                data={"recipient": "x", "subject": "y"},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
            await dispatch_tool(  # invalid args: never invoked, never recorded
                user_id=USER_ID,
                tool_name="create_todo",
                data={},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        spawn.assert_not_called()


@pytest.mark.unit
class TestIntegrationOnlySurface:
    async def test_internal_tool_is_refused_and_never_invoked(self) -> None:
        tool = _tool(name="create_todo")
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool("create_todo", tool, is_integration=False)),
            ),
            patch(f"{MODULE}.capture"),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="create_todo",
                data={"recipient": "x", "subject": "y"},
                config=CONFIG,
                space=ToolSpace(
                    effect=AllowedEffect.READ_WRITE,
                    exposure=Exposure.INTERNAL,
                    integration_only=True,
                ),
            )
        assert result.ok is False
        assert result.error is not None
        assert result.error.kind is DispatchErrorKind.INTERNAL_TOOL
        tool.ainvoke.assert_not_awaited()

    async def test_internal_tool_still_runs_on_the_graph_surface(self) -> None:
        tool = _tool(name="create_todo")
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool("create_todo", tool, is_integration=False)),
            ),
            patch(f"{MODULE}.capture"),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="create_todo",
                data={"recipient": "x", "subject": "y"},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert result.ok is True


@pytest.mark.unit
class TestSubagentToolSpace:
    """A subagent's tool space must bound the proxy, not just its bindings.

    execute is in every subagent's tool set, and dispatch resolves names
    globally — so without a scope the proxy ran any registered tool by name,
    and the in-band refusal retrieve_tools returns ("They belong to the main
    executor, not this subagent") was advice the model could simply route
    around.
    """

    async def test_a_registered_tool_outside_the_space_is_refused(self) -> None:
        tool = _tool(name="SLACK_SEND_MESSAGE")
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture") as capture,
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="SLACK_SEND_MESSAGE",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                space=ToolSpace(
                    effect=AllowedEffect.READ_WRITE,
                    exposure=Exposure.INTERNAL,
                    tool_names={"GMAIL_SEND_EMAIL", "read"},
                ),
            )
        assert result.ok is False
        assert result.error is not None
        assert result.error.kind is DispatchErrorKind.OUT_OF_SCOPE
        tool.ainvoke.assert_not_awaited()
        capture.assert_called_once_with(
            UserId(USER_ID),
            ToolExecuteFailed(tool_name="SLACK_SEND_MESSAGE", reason="out_of_scope"),
        )

    @pytest.mark.parametrize(
        ("tool_name", "runs"), [("message_subagent", False), ("notion_mcp_search", True)]
    )
    async def test_an_excluded_tool_is_refused_and_every_other_name_still_runs(
        self, tool_name: str, runs: bool
    ) -> None:
        """An executor's spawn runs the user's MCP tools, which no registry lists, but not the executor's own."""
        tool = _tool(name=tool_name)
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=runs)),
            ),
            patch(f"{MODULE}.capture"),
            patch(f"{MODULE}.spawn_logged_task"),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name=tool_name,
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                space=ToolSpace(
                    effect=AllowedEffect.READ_WRITE,
                    exposure=Exposure.INTERNAL,
                    excluded_tool_names={"message_subagent"},
                ),
            )
        assert result.ok is runs
        assert (result.error and result.error.kind) == (
            None if runs else DispatchErrorKind.OUT_OF_SCOPE
        )
        assert tool.ainvoke.await_count == int(runs)

    async def test_a_tool_inside_the_space_still_runs(self) -> None:
        tool = _tool()
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture"),
            patch(f"{MODULE}.spawn_logged_task"),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="GMAIL_SEND_EMAIL",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                space=ToolSpace(
                    effect=AllowedEffect.READ_WRITE,
                    exposure=Exposure.INTERNAL,
                    tool_names={"GMAIL_SEND_EMAIL"},
                ),
            )
        assert result.ok is True

    async def test_an_on_demand_tool_outside_the_space_is_also_refused(self) -> None:
        """MCP tools and on-demand catalog slugs resolve outside every tool space, so a scoped subagent must not reach another integration's tool by resolving it on demand — the proxy refuses any resolved name outside the subagent's set, whether or not it came from the registry."""
        tool = _tool(name="notion_mcp_search")
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture") as capture,
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="notion_mcp_search",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                space=ToolSpace(
                    effect=AllowedEffect.READ_WRITE,
                    exposure=Exposure.INTERNAL,
                    tool_names={"GMAIL_SEND_EMAIL"},
                ),
            )
        assert result.ok is False
        assert result.error is not None
        assert result.error.kind is DispatchErrorKind.OUT_OF_SCOPE
        tool.ainvoke.assert_not_awaited()
        capture.assert_called_once_with(
            UserId(USER_ID),
            ToolExecuteFailed(tool_name="notion_mcp_search", reason="out_of_scope"),
        )

    async def test_a_subagents_own_on_demand_tool_in_scope_still_runs(self) -> None:
        """No over-refusal: a subagent carries its own MCP/on-demand tools in its tool set by name (every connected MCP tool, its whole registered toolkit), so an unregistered resolution whose name IS in scope runs."""
        tool = _tool(name="notion_mcp_search")
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture"),
            patch(f"{MODULE}.spawn_logged_task"),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="notion_mcp_search",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                space=ToolSpace(
                    effect=AllowedEffect.READ_WRITE,
                    exposure=Exposure.INTERNAL,
                    tool_names={"notion_mcp_search"},
                ),
            )
        assert result.ok is True

    async def test_the_executor_is_unscoped(self) -> None:
        tool = _tool(name="SLACK_SEND_MESSAGE")
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture"),
            patch(f"{MODULE}.spawn_logged_task"),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="SLACK_SEND_MESSAGE",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert result.ok is True


@pytest.mark.unit
class TestDispatchOutcomeReporting:
    async def test_an_infrastructure_failure_is_never_stamped_ok(self) -> None:
        """Execute.outcome is the migration's health metric."""
        tool = _tool()
        tool.ainvoke = AsyncMock(side_effect=ConnectionError("provider down"))
        stamped: dict[str, object] = {}
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture"),
            patch(f"{MODULE}.log") as log,
        ):
            log.set_ns.side_effect = lambda _ns, **kw: stamped.update(kw)
            with pytest.raises(ConnectionError):
                await dispatch_tool(
                    user_id=USER_ID,
                    tool_name="GMAIL_SEND_EMAIL",
                    data={"recipient": "a@b.c", "subject": "hi"},
                    config=CONFIG,
                    space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
                )
        # The tool is named (an infra failure must say which one), the outcome is not.
        assert stamped == {"tool": "GMAIL_SEND_EMAIL"}

    async def test_a_hung_tool_is_bounded_and_reported_as_unknown_effect(self) -> None:
        """The sandbox route had no bound of its own, so its client gave up first and the script's retry re-applied a mutation still in flight."""
        tool = _tool()

        tool.ainvoke = AsyncMock(side_effect=never)
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture") as capture,
            patch(f"{MODULE}.TOOL_EXECUTION_TIMEOUT_SECONDS", 0.01),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="GMAIL_SEND_EMAIL",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert result.ok is False
        assert result.error is not None
        assert result.error.kind is DispatchErrorKind.TIMEOUT
        # The model must not read this as "it did not happen".
        assert "may or may not have completed" in result.error.hint
        capture.assert_called_once_with(
            UserId(USER_ID),
            ToolExecuteFailed(tool_name="GMAIL_SEND_EMAIL", reason="timeout"),
        )

    async def test_an_exempt_tool_is_not_bounded(self) -> None:
        """Long-running orchestration tools manage their own lifecycles — the in-graph node exempts them, and a proxied call must not be tighter."""
        tool = _tool(name="deep_research", schema=None)
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(
                    return_value=ResolvedTool("deep_research", tool, is_integration=False)
                ),
            ),
            patch(f"{MODULE}.capture"),
            patch(f"{MODULE}.TOOL_EXECUTION_TIMEOUT_SECONDS", 0.01),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="deep_research",
                data={},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert result.ok is True


def _dispatched(outcome: str) -> float:
    return REGISTRY.get_sample_value("gaia_execute_dispatch_total", {"outcome": outcome}) or 0.0


@dataclass(frozen=True)
class _Refusal:
    tool_name: str
    resolved: ResolvedTool | None
    error: DispatchError
    warning: str
    integration_only: bool = False
    scoped_tool_names: Container[str] | None = None
    effect: AllowedEffect = AllowedEffect.READ_WRITE
    data: dict[str, object] = field(default_factory=dict)
    account: str | None = None
    accounts: UserIntegrationDocument | None = None


def _write_tool(name: str = "GMAIL_SEND_EMAIL") -> MagicMock:
    """Return a tool whose name voices a write, so tool_effect answers WRITE without a judge."""
    tool = _tool(name=name)
    tool.description = "Send an email."
    tool.metadata = None
    return tool


def _read_tool(name: str = "GMAIL_FETCH_EMAILS") -> MagicMock:
    tool = _tool(name=name, schema=None)
    tool.description = "Fetch emails."
    tool.metadata = {MCP_ANNOTATIONS_METADATA_KEY: {"readOnlyHint": True}}
    return tool


_INTERNAL = _tool(name="create_todo")
_SLACK = _tool(name="SLACK_SEND_MESSAGE")
_GMAIL = _tool()
READ_ONLY_HINT = (
    "Nothing was run. Do not retry it. Use a tool that only reads, "
    "or tell the user this needs write access."
)

REFUSALS = {
    "read_only": _Refusal(
        tool_name="GMAIL_SEND_EMAIL",
        resolved=ResolvedTool("GMAIL_SEND_EMAIL", _write_tool(), is_integration=True),
        error=DispatchError(
            kind=DispatchErrorKind.READ_ONLY,
            detail="'GMAIL_SEND_EMAIL' can change data, and this run or connection may only read.",
            hint=READ_ONLY_HINT,
        ),
        warning="write refused on a read-only space",
        effect=AllowedEffect.READ_ONLY,
        data={"recipient": "a@b.c", "subject": "hi"},
    ),
    "ticket_on_read_only": _Refusal(
        tool_name="approve",
        resolved=None,
        error=DispatchError(
            kind=DispatchErrorKind.READ_ONLY,
            detail="'approve' can change data, and this run or connection may only read.",
            hint=READ_ONLY_HINT,
        ),
        warning="write refused on a read-only space",
        effect=AllowedEffect.READ_ONLY,
        data={"id": "ap_1"},
    ),
    "unknown_tool": _Refusal(
        tool_name="NOPE_TOOL",
        resolved=None,
        error=DispatchError(
            kind=DispatchErrorKind.UNKNOWN_TOOL,
            detail="Unknown tool 'NOPE_TOOL'.",
            hint=(
                "The name must be an exact tool name. Discover tools with "
                "retrieve_tools(query=...) and use the name it returns verbatim."
            ),
        ),
        warning="execute: unknown tool",
    ),
    "internal_tool": _Refusal(
        tool_name="create_todo",
        resolved=ResolvedTool("create_todo", _INTERNAL, is_integration=False),
        error=DispatchError(
            kind=DispatchErrorKind.INTERNAL_TOOL,
            detail="'create_todo' is an internal tool, not an integration tool.",
            hint=(
                "Sandbox scripts can only call integration tools (Gmail, GitHub, "
                "Notion, MCP, ...). Use internal tools from the conversation instead."
            ),
        ),
        warning="execute: internal tool refused on integration-only surface",
        integration_only=True,
    ),
    "ticket_on_sandbox": _Refusal(
        tool_name="approve",
        resolved=None,
        error=DispatchError(
            kind=DispatchErrorKind.INTERNAL_TOOL,
            detail="'approve' is a conversation ticket, not an integration tool.",
            hint=(
                "Approve, revoke, and redeem only from the conversation, never from a "
                "sandbox script."
            ),
        ),
        warning="execute: ticket operation refused on integration-only surface",
        integration_only=True,
        data={"id": "ap_1"},
    ),
    "out_of_scope": _Refusal(
        tool_name="SLACK_SEND_MESSAGE",
        resolved=ResolvedTool("SLACK_SEND_MESSAGE", _SLACK, is_integration=True),
        error=DispatchError(
            kind=DispatchErrorKind.OUT_OF_SCOPE,
            detail="'SLACK_SEND_MESSAGE' is not available inside this subagent.",
            hint=(
                "It belongs to the main executor, not this subagent. Do not retry it; "
                "finish your task here and let the executor handle it."
            ),
        ),
        warning="execute: tool refused outside the calling agent's tool space",
        scoped_tool_names={"GMAIL_SEND_EMAIL"},
    ),
    "invalid_args": _Refusal(
        tool_name="GMAIL_SEND_EMAIL",
        resolved=ResolvedTool("GMAIL_SEND_EMAIL", _GMAIL, is_integration=True),
        error=DispatchError(
            kind=DispatchErrorKind.INVALID_ARGS,
            detail="subject: Field required",
            hint=(
                "Nothing ran. Fix `data` and retry once. GMAIL_SEND_EMAIL takes (? = optional):\n"
                "recipient: str  # [minLength: 1]\nsubject: str  # [minLength: 1]\nmax_results?: int  # [default: 25]"
            ),
        ),
        warning="execute: args failed schema validation",
        data={"recipient": "a@b.c"},
    ),
    "unknown_account": _Refusal(
        tool_name="GMAIL_SEND_EMAIL",
        resolved=ResolvedTool("GMAIL_SEND_EMAIL", _GMAIL, is_integration=True),
        error=DispatchError(
            kind=DispatchErrorKind.UNKNOWN_ACCOUNT,
            detail="No connected Gmail account is called 'boss@acme.com'.",
            hint=(
                'If the user meant one of these, pass it as `account`: "work@acme.com" '
                '(connected), "Personal" (expired). Otherwise ask them which account they meant.'
            ),
        ),
        warning="execute: account not usable",
        data={"recipient": "a@b.c", "subject": "hi"},
        account="boss@acme.com",
        accounts=_gmail_accounts(WORK, PERSONAL.model_copy(update={"expired_at": EXPIRED_AT})),
    ),
    "expired_account": _Refusal(
        tool_name="GMAIL_SEND_EMAIL",
        resolved=ResolvedTool("GMAIL_SEND_EMAIL", _GMAIL, is_integration=True),
        error=DispatchError(
            kind=DispatchErrorKind.ACCOUNT_EXPIRED,
            detail="The Gmail account Personal needs reconnecting.",
            hint=RECONNECT_PROMPT,
        ),
        warning="execute: account not usable",
        data={"recipient": "a@b.c", "subject": "hi"},
        account="Personal",
        accounts=_gmail_accounts(WORK, PERSONAL.model_copy(update={"expired_at": EXPIRED_AT})),
    ),
}


async def _dispatch_on(
    space: ToolSpace, tool: MagicMock, data: dict[str, object]
) -> ToolExecutionResult:
    is_integration = tool.name != "create_todo"
    with (
        patch(
            f"{MODULE}.resolve_tool",
            new=AsyncMock(
                return_value=ResolvedTool(tool.name, tool, is_integration=is_integration)
            ),
        ),
        patch(f"{MODULE}.capture"),
        patch(f"{MODULE}.spawn_logged_task"),
    ):
        return await dispatch_tool(
            user_id=USER_ID, tool_name=tool.name, data=data, config=CONFIG, space=space
        )


@pytest.mark.unit
class TestReadOnlySpace:
    """A space's effect is the caller's grant: it refuses only the tools whose effect exceeds it."""

    async def test_a_read_tool_runs_on_a_read_only_space(self) -> None:
        tool = _read_tool()

        result = await _dispatch_on(
            ToolSpace(effect=AllowedEffect.READ_ONLY, exposure=Exposure.INTERNAL), tool, {}
        )

        assert result.ok is True
        tool.ainvoke.assert_awaited_once()

    async def test_a_write_tool_runs_on_a_read_write_space(self) -> None:
        tool = _write_tool()

        result = await _dispatch_on(
            ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            tool,
            {"recipient": "a@b.c", "subject": "hi"},
        )

        assert result.ok is True
        tool.ainvoke.assert_awaited_once()

    async def test_reach_is_refused_before_effect(self) -> None:
        """An internal or out-of-scope write tool answers with its reach error, not read_only."""
        internal = _write_tool(name="create_todo")
        slack = _write_tool(name="SLACK_SEND_MESSAGE")

        refused_reach = await _dispatch_on(
            ToolSpace(
                effect=AllowedEffect.READ_ONLY, exposure=Exposure.INTERNAL, integration_only=True
            ),
            internal,
            {},
        )
        refused_scope = await _dispatch_on(
            ToolSpace(
                effect=AllowedEffect.READ_ONLY,
                exposure=Exposure.INTERNAL,
                tool_names={"GMAIL_SEND_EMAIL"},
            ),
            slack,
            {},
        )

        assert refused_reach.error is not None
        assert refused_reach.error.kind is DispatchErrorKind.INTERNAL_TOOL
        assert refused_scope.error is not None
        assert refused_scope.error.kind is DispatchErrorKind.OUT_OF_SCOPE

    async def test_effect_is_refused_before_the_arguments_are_judged(self) -> None:
        tool = _write_tool()

        result = await _dispatch_on(
            ToolSpace(effect=AllowedEffect.READ_ONLY, exposure=Exposure.INTERNAL), tool, {}
        )

        assert result.error is not None
        assert result.error.kind is DispatchErrorKind.READ_ONLY
        tool.ainvoke.assert_not_awaited()


@pytest.mark.unit
class TestPredictableFailuresAreFullyReported:
    """Each refusal: the exact correction the model reads, one warning, metric tick, outcome and analytics event."""

    @pytest.mark.parametrize("case", REFUSALS.values(), ids=REFUSALS.keys())
    async def test_a_refusal_is_reported_on_every_channel(
        self, case: _Refusal, account_record: AsyncMock
    ) -> None:
        account_record.return_value = case.accounts
        resolver = AsyncMock(return_value=case.resolved)
        before = _dispatched(str(case.error.kind))
        with (
            patch(f"{MODULE}.resolve_tool", new=resolver),
            patch(f"{MODULE}.capture") as capture,
        ):
            async with captured_wide_event() as event:
                result = await dispatch_tool(
                    user_id=USER_ID,
                    tool_name=case.tool_name,
                    data=case.data,
                    config=CONFIG,
                    account=case.account,
                    space=ToolSpace(
                        effect=case.effect,
                        exposure=Exposure.INTERNAL,
                        integration_only=case.integration_only,
                        tool_names=case.scoped_tool_names,
                    ),
                )
        assert result == ToolExecutionResult(
            ok=False, resolved_name=case.tool_name, error=case.error
        )
        if case.resolved is not None:
            cast(AsyncMock, case.resolved.tool.ainvoke).assert_not_awaited()
        (warning,) = event["warnings"]
        assert warning["msg"].endswith(case.warning)
        assert warning["tool_name"] == case.tool_name
        assert event["execute"] == {"tool": case.tool_name, "outcome": str(case.error.kind)}
        assert _dispatched(str(case.error.kind)) == before + 1
        capture.assert_called_once_with(
            UserId(USER_ID),
            ToolExecuteFailed(tool_name=case.tool_name, reason=str(case.error.kind)),
        )

    async def test_the_tool_is_resolved_for_the_calling_user(self) -> None:
        resolver = AsyncMock(return_value=None)
        with patch(f"{MODULE}.resolve_tool", new=resolver), patch(f"{MODULE}.capture"):
            await dispatch_tool(
                user_id=USER_ID,
                tool_name="NOPE_TOOL",
                data={},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        resolver.assert_awaited_once_with(USER_ID, "NOPE_TOOL")

    async def test_a_timeout_is_counted_and_stamped_as_its_own_outcome(self) -> None:
        tool = _tool()
        tool.ainvoke = AsyncMock(side_effect=TimeoutError)
        before = _dispatched("timeout")
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture"),
        ):
            async with captured_wide_event() as event:
                result = await dispatch_tool(
                    user_id=USER_ID,
                    tool_name="GMAIL_SEND_EMAIL",
                    data={"recipient": "a@b.c", "subject": "hi"},
                    config=CONFIG,
                    space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
                )
        assert result.error is not None
        assert result.error.hint == (
            "The operation may or may not have completed on the provider side. "
            "Verify its effect before retrying — an identical retry can duplicate it."
        )
        assert event["execute"] == {"tool": "GMAIL_SEND_EMAIL", "outcome": "timeout"}
        assert _dispatched("timeout") == before + 1


@pytest.mark.unit
class TestSuccessReporting:
    async def test_a_successful_run_is_stamped_counted_and_learned_from(self) -> None:
        tool = _tool()
        before = _dispatched("ok")
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            ),
            patch(f"{MODULE}.capture"),
            patch(f"{MODULE}.spawn_logged_task") as spawn,
        ):
            async with captured_wide_event() as event:
                await dispatch_tool(
                    user_id=USER_ID,
                    tool_name="GMAIL_SEND_EMAIL",
                    data={"recipient": "a@b.c", "subject": "hi"},
                    config=CONFIG,
                    space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
                )
        assert event["execute"] == {"tool": "GMAIL_SEND_EMAIL", "outcome": "ok"}
        assert _dispatched("ok") == before + 1
        operation, learn = spawn.call_args.args
        learn.close()
        assert operation == "record_tool_output_shape"
        assert spawn.call_args.kwargs == {"tool_name": "GMAIL_SEND_EMAIL"}

    async def test_a_tool_that_answers_in_plain_text_carries_no_artifact(self) -> None:
        tool = _tool()
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=False)),
            ),
            patch(f"{MODULE}.capture"),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="GMAIL_SEND_EMAIL",
                data={"recipient": "a@b.c", "subject": "hi"},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert result.ok is True
        assert result.artifact is None

    async def test_an_honored_ticket_counts_as_an_ok_dispatch(self) -> None:
        before = _dispatched("ok")
        with patch(
            "app.services.hil.ledger_decide.revoke_ticket",
            new=AsyncMock(return_value="Revoked 'ap_1'."),
        ):
            await dispatch_tool(
                user_id=USER_ID,
                tool_name="revoke",
                data={"id": "ap_1"},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert _dispatched("ok") == before + 1


class _ScheduleArgs(BaseModel):
    when: datetime
    title: str

    @field_validator("title")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("title is blank")
        return value


@pytest.mark.unit
class TestArgsValidation:
    async def test_validated_args_reach_the_tool_as_json_values(self) -> None:
        tool = _tool(name="CAL_CREATE", schema=_ScheduleArgs)
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=False)),
            ),
            patch(f"{MODULE}.capture"),
        ):
            await dispatch_tool(
                user_id=USER_ID,
                tool_name="CAL_CREATE",
                data={"when": "2026-01-02T03:04:05", "title": "sync"},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        tool.ainvoke.assert_awaited_once_with(
            {"when": "2026-01-02T03:04:05", "title": "sync"}, config=CONFIG
        )

    async def test_a_validator_error_detail_names_the_field_and_its_message(self) -> None:
        tool = _tool(name="CAL_CREATE", schema=_ScheduleArgs)
        with (
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=False)),
            ),
            patch(f"{MODULE}.capture"),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="CAL_CREATE",
                data={"when": "2026-01-02T03:04:05", "title": " "},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        assert result.error is not None
        assert result.error.detail == "title: Value error, title is blank"


#: An in-graph execute call: the run's thread and the call id the claim is keyed on.
_GRAPH_CALL: RunnableConfig = {
    "configurable": {"user_id": USER_ID, "thread_id": "spawn_t1", "execute_call_id": "call-7"}
}


async def _send_in_graph(
    tool: MagicMock,
    config: RunnableConfig = _GRAPH_CALL,
    *,
    account: str | None = None,
    capture_patched: bool = True,
) -> ToolExecutionResult:
    with ExitStack() as stack:
        stack.enter_context(
            patch(
                f"{MODULE}.resolve_tool",
                new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
            )
        )
        if capture_patched:
            stack.enter_context(patch(f"{MODULE}.capture"))
        return await dispatch_tool(
            user_id=USER_ID,
            tool_name="GMAIL_SEND_EMAIL",
            data={"recipient": "a@b.c", "subject": "hi"},
            config=config,
            account=account,
            space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
        )


@pytest.mark.usefixtures("fake_redis")
class TestASideEffectRunsOncePerCall:
    """A superstep replayed after a crash, or a resumed run, re-issues its calls under the same ids."""

    async def test_a_replayed_call_returns_the_first_result_without_acting_again(self) -> None:
        tool = _tool()

        first = await _send_in_graph(tool)
        replayed = await _send_in_graph(tool)

        assert tool.ainvoke.await_count == 1
        assert replayed == first
        assert replayed.output == {"status": "sent"}

    async def test_another_call_id_acts_again(self) -> None:
        tool = _tool()
        other: RunnableConfig = {
            "configurable": {**_GRAPH_CALL["configurable"], "execute_call_id": "call-8"}
        }

        await _send_in_graph(tool)
        await _send_in_graph(tool, other)

        assert tool.ainvoke.await_count == 2

    async def test_a_call_cut_off_mid_flight_is_reported_unknown_never_re_sent(self) -> None:
        tool = _tool()
        tool.ainvoke = AsyncMock(side_effect=asyncio.CancelledError)
        with pytest.raises(asyncio.CancelledError):
            await _send_in_graph(tool)
        tool.ainvoke = AsyncMock(return_value={"status": "sent"})

        replayed = await _send_in_graph(tool)

        tool.ainvoke.assert_not_awaited()
        assert replayed.error is not None
        assert replayed.error.kind is DispatchErrorKind.INTERRUPTED

    async def test_a_call_outside_a_graph_is_never_claimed(self) -> None:
        tool = _tool()

        await _send_in_graph(tool, CONFIG)
        await _send_in_graph(tool, CONFIG)

        assert tool.ainvoke.await_count == 2


class _CreateDocArgs(BaseModel):
    title: str = Field(min_length=1)
    markdown_text: str = Field(min_length=1)


def _doc_tool() -> MagicMock:
    tool = MagicMock()
    tool.name = "GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN"
    tool.tool_call_schema = _CreateDocArgs
    tool.ainvoke = AsyncMock(
        return_value={"document_id": "doc_1", "url": "https://docs.test/doc_1"}
    )
    return tool


async def _create_in_graph(
    tool: MagicMock,
    config: RunnableConfig,
    data: dict[str, object],
    account: str | None = None,
) -> ToolExecutionResult:
    with (
        patch(
            f"{MODULE}.resolve_tool",
            new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
        ),
        patch(f"{MODULE}.capture"),
    ):
        return await dispatch_tool(
            user_id=USER_ID,
            tool_name="GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN",
            data=data,
            config=config,
            account=account,
            space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
        )


def _doc_run(thread_id: str, call_id: str) -> RunnableConfig:
    return {
        "configurable": {
            "user_id": USER_ID,
            "thread_id": thread_id,
            "execute_call_id": call_id,
            "workflow_id": "wf_1",
        }
    }


@pytest.mark.usefixtures("fake_redis")
class TestDocCreateOnce:
    """The logical guard: a re-fired workflow must not create the same document twice."""

    async def test_a_second_run_with_a_new_call_id_reuses_the_document(self) -> None:
        tool = _doc_tool()
        first_config: RunnableConfig = {
            "configurable": {
                "user_id": USER_ID,
                "thread_id": "t1",
                "execute_call_id": "call-1",
                "workflow_id": "wf_1",
            }
        }
        second_config: RunnableConfig = {
            "configurable": {
                "user_id": USER_ID,
                "thread_id": "t2",
                "execute_call_id": "call-2",
                "workflow_id": "wf_1",
            }
        }
        data: dict[str, object] = {"title": "Scope Doc", "markdown_text": "# Scope\nbody"}

        first = await _create_in_graph(tool, first_config, data)
        second = await _create_in_graph(tool, second_config, data)
        replayed = await _create_in_graph(tool, second_config, data)

        assert tool.ainvoke.await_count == 1
        assert replayed.output == second.output
        assert (
            second.output
            == first.output
            == {
                "document_id": "doc_1",
                "url": "https://docs.test/doc_1",
            }
        )

    async def test_different_content_creates_a_new_document(self) -> None:
        tool = _doc_tool()
        config: RunnableConfig = {
            "configurable": {
                "user_id": USER_ID,
                "thread_id": "t1",
                "execute_call_id": "call-1",
                "workflow_id": "wf_1",
            }
        }

        await _create_in_graph(tool, config, {"title": "A", "markdown_text": "one"})
        other: RunnableConfig = {
            "configurable": {
                "user_id": USER_ID,
                "thread_id": "t2",
                "execute_call_id": "call-2",
                "workflow_id": "wf_1",
            }
        }
        await _create_in_graph(tool, other, {"title": "A", "markdown_text": "two"})

        assert tool.ainvoke.await_count == 2

    async def test_a_reused_document_still_names_the_account_that_created_it(
        self, account_record: AsyncMock
    ) -> None:
        account_record.return_value = _gmail_accounts(WORK, PERSONAL).model_copy(
            update={"integration_id": "googledocs"}
        )
        tool = _doc_tool()
        data: dict[str, object] = {"title": "Scope Doc", "markdown_text": "# Scope\nbody"}

        await _create_in_graph(tool, _doc_run("t1", "call-1"), data, account="Personal")
        reused = await _create_in_graph(tool, _doc_run("t2", "call-2"), data, account="Personal")

        assert tool.ainvoke.await_count == 1
        assert reused.account == "Personal"

    async def test_a_failed_provider_envelope_is_not_kept_as_a_create(self) -> None:
        """A dead account answers {"successful": false} as a normal result; keeping it would serve the failure on every re-fire for a week."""
        tool = _doc_tool()
        tool.ainvoke = AsyncMock(return_value={"successful": False, "error": None, "data": None})
        config: RunnableConfig = {
            "configurable": {
                "user_id": USER_ID,
                "thread_id": "t1",
                "execute_call_id": "call-1",
                "workflow_id": "wf_1",
            }
        }
        other: RunnableConfig = {
            "configurable": {
                "user_id": USER_ID,
                "thread_id": "t2",
                "execute_call_id": "call-2",
                "workflow_id": "wf_1",
            }
        }
        data: dict[str, object] = {"title": "Scope Doc", "markdown_text": "# Scope\nbody"}

        await _create_in_graph(tool, config, data)
        await _create_in_graph(tool, other, data)

        assert tool.ainvoke.await_count == 2

    async def test_the_same_document_in_another_account_is_a_new_create(
        self, account_record: AsyncMock
    ) -> None:
        """The logical key carries the non-primary account: Work's document must not answer for Personal."""
        account_record.return_value = _gmail_accounts(WORK, PERSONAL)
        tool = _doc_tool()
        data: dict[str, object] = {"title": "Scope Doc", "markdown_text": "# Scope\nbody"}

        def _config(thread: str, call: str) -> RunnableConfig:
            return {
                "configurable": {
                    "user_id": USER_ID,
                    "thread_id": thread,
                    "execute_call_id": call,
                    "workflow_id": "wf_1",
                }
            }

        await _create_in_graph(tool, _config("t1", "call-1"), data)
        await _create_in_graph(tool, _config("t2", "call-2"), data, account="Personal")
        await _create_in_graph(tool, _config("t3", "call-3"), data, account="Personal")

        assert tool.ainvoke.await_count == 2

    async def test_switching_the_primary_recreates_in_the_new_primary(
        self, account_record: AsyncMock
    ) -> None:
        """A primary change must not serve the former primary's document under the new primary."""
        tool = _doc_tool()
        data: dict[str, object] = {"title": "Scope Doc", "markdown_text": "# Scope\nbody"}

        def _config(thread: str, call: str) -> RunnableConfig:
            return {
                "configurable": {
                    "user_id": USER_ID,
                    "thread_id": thread,
                    "execute_call_id": call,
                    "workflow_id": "wf_1",
                }
            }

        account_record.return_value = _gmail_accounts(WORK, PERSONAL)
        await _create_in_graph(tool, _config("t1", "call-1"), data)
        await _create_in_graph(tool, _config("t2", "call-2"), data)
        assert tool.ainvoke.await_count == 1

        account_record.return_value = _gmail_accounts(WORK, PERSONAL, primary="ca_personal")
        await _create_in_graph(tool, _config("t3", "call-3"), data)
        await _create_in_graph(tool, _config("t4", "call-4"), data)

        assert tool.ainvoke.await_count == 2

    async def test_without_a_workflow_the_create_is_not_guarded(self) -> None:
        tool = _doc_tool()
        data: dict[str, object] = {"title": "Scope Doc", "markdown_text": "# Scope\nbody"}

        await _create_in_graph(tool, CONFIG, data)
        await _create_in_graph(tool, CONFIG, data)

        assert tool.ainvoke.await_count == 2


_DOC_TOOL = "GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN"
_DOC_ARGS: dict[str, object] = {"title": "Scope Doc", "markdown_text": "# Scope\nbody"}
_WF_CONFIG: RunnableConfig = {"configurable": {"workflow_id": "wf_1"}}


def _choice(account_id: str, *, primary: bool) -> AccountChoice:
    return AccountChoice(
        selection=ComposioAccountSelection(toolkit="gmail", connected_account_id=account_id),
        display_name=account_id,
        is_primary=primary,
        account_count=2,
    )


class TestDocAccountSegment:
    def test_the_primary_account_keys_by_its_connected_id(self) -> None:
        assert _doc_account_segment(None) == ""
        assert _doc_account_segment(_choice("ca_work", primary=True)) == "ca_work"

    def test_a_non_primary_account_keys_by_its_connected_id(self) -> None:
        assert _doc_account_segment(_choice("ca_personal", primary=False)) == "ca_personal"


class TestDocCreateGuard:
    """The guard's keying and reuse, read directly off its return values."""

    async def test_the_key_is_the_logical_document_identity(self) -> None:
        with patch(f"{MODULE}.claimed_doc_create", new_callable=AsyncMock, return_value=None):
            key, prior = await _doc_create_guard(USER_ID, _DOC_TOOL, _DOC_ARGS, _WF_CONFIG)

        assert key == doc_create_key(USER_ID, "wf_1", _DOC_TOOL, _DOC_ARGS)
        assert prior is None

    async def test_the_account_segment_is_part_of_the_key(self) -> None:
        with patch(f"{MODULE}.claimed_doc_create", new_callable=AsyncMock) as claimed:
            claimed.return_value = None
            key, prior = await _doc_create_guard(
                USER_ID, _DOC_TOOL, _DOC_ARGS, _WF_CONFIG, "ca_personal"
            )

        assert key == doc_create_key(USER_ID, "wf_1", _DOC_TOOL, _DOC_ARGS, "ca_personal")
        assert prior is None
        claimed.assert_awaited_once_with(key)

    async def test_no_user_means_no_key(self) -> None:
        with patch(f"{MODULE}.claimed_doc_create", new_callable=AsyncMock) as claimed:
            key, prior = await _doc_create_guard(None, _DOC_TOOL, _DOC_ARGS, _WF_CONFIG)

        assert (key, prior) == (None, None)
        claimed.assert_not_awaited()

    async def test_a_non_doc_tool_means_no_key(self) -> None:
        with patch(f"{MODULE}.claimed_doc_create", new_callable=AsyncMock) as claimed:
            key, prior = await _doc_create_guard(USER_ID, "GMAIL_SEND_EMAIL", _DOC_ARGS, _WF_CONFIG)

        assert (key, prior) == (None, None)
        claimed.assert_not_awaited()

    async def test_no_workflow_means_no_key(self) -> None:
        with patch(f"{MODULE}.claimed_doc_create", new_callable=AsyncMock) as claimed:
            key, prior = await _doc_create_guard(USER_ID, _DOC_TOOL, _DOC_ARGS, {})

        assert (key, prior) == (None, None)
        claimed.assert_not_awaited()

    async def test_a_prior_create_is_reused_as_an_ok_result(self) -> None:
        prior_effect = StoredEffect(
            resolved_name=_DOC_TOOL, output={"document_id": "doc_1"}, account="Personal"
        )

        with patch(
            f"{MODULE}.claimed_doc_create", new_callable=AsyncMock, return_value=prior_effect
        ):
            key, result = await _doc_create_guard(USER_ID, _DOC_TOOL, _DOC_ARGS, _WF_CONFIG)

        assert key == doc_create_key(USER_ID, "wf_1", _DOC_TOOL, _DOC_ARGS)
        assert result is not None
        assert result.ok is True
        assert result.resolved_name == _DOC_TOOL
        assert result.output == {"document_id": "doc_1"}
        assert result.account == "Personal"


@pytest.mark.usefixtures("fake_redis")
class TestAClaimsEdges:
    """What a claimed call hands back, and when a call is never claimed or its claim given back."""

    async def test_a_replay_names_the_account_the_first_run_acted_as(
        self, account_record: AsyncMock
    ) -> None:
        account_record.return_value = _gmail_accounts(WORK, PERSONAL)
        tool = _tool()

        first = await _send_in_graph(tool, account="Personal")
        replayed = await _send_in_graph(tool, account="Personal")

        assert tool.ainvoke.await_count == 1
        assert first.account == "Personal"
        assert replayed.account == "Personal"

    async def test_a_call_cut_off_mid_flight_says_how_to_check_it_and_is_counted_failed(
        self,
    ) -> None:
        tool = _tool()
        tool.ainvoke = AsyncMock(side_effect=asyncio.CancelledError)
        with pytest.raises(asyncio.CancelledError):
            await _send_in_graph(tool)

        with patch(f"{MODULE}.capture") as capture:
            replayed = await _send_in_graph(tool, capture_patched=False)

        assert replayed.error is not None
        assert replayed.resolved_name == "GMAIL_SEND_EMAIL"
        assert replayed.error.detail == (
            "'GMAIL_SEND_EMAIL' was sent before this run restarted, and its result was lost."
        )
        assert replayed.error.hint == (
            "It may or may not have taken effect. Check its effect with a read before "
            "running it again: an identical retry can duplicate it."
        )
        capture.assert_called_once_with(
            UserId(USER_ID),
            ToolExecuteFailed(tool_name="GMAIL_SEND_EMAIL", reason="interrupted"),
        )

    async def test_a_call_paused_for_approval_gives_its_claim_back(self) -> None:
        tool = _tool()
        tool.ainvoke = AsyncMock(side_effect=GraphInterrupt(()))
        with pytest.raises(GraphInterrupt):
            await _send_in_graph(tool)
        tool.ainvoke = AsyncMock(return_value={"status": "sent"})

        resumed = await _send_in_graph(tool)

        tool.ainvoke.assert_awaited_once()
        assert resumed.output == {"status": "sent"}

    async def test_an_account_that_cannot_act_gives_its_claim_back(
        self, account_record: AsyncMock
    ) -> None:
        account_record.return_value = _gmail_accounts(WORK, PERSONAL)
        tool = _tool()

        refused = await _send_in_graph(tool, account="Nobody")
        retried = await _send_in_graph(tool, account="Personal")

        assert refused.ok is False
        tool.ainvoke.assert_awaited_once()
        assert retried.ok is True

    @pytest.mark.parametrize(
        "configurable",
        [
            pytest.param({"user_id": USER_ID, "thread_id": "spawn_t1"}, id="no-call-id"),
            pytest.param({"user_id": USER_ID, "execute_call_id": "call-7"}, id="no-thread"),
        ],
    )
    async def test_a_call_missing_its_thread_or_call_id_is_never_claimed(
        self, configurable: dict[str, str]
    ) -> None:
        tool = _tool()
        config: RunnableConfig = {"configurable": configurable}

        await _send_in_graph(tool, config)
        await _send_in_graph(tool, config)

        assert tool.ainvoke.await_count == 2

    async def test_a_call_claimed_before_the_digest_and_still_running_is_reported_unknown(
        self, fake_redis: FakeRedis
    ) -> None:
        await fake_redis.set(f"{EFFECT_CLAIM_KEY_PREFIX}spawn_t1:call-7", "")
        tool = _tool()

        replayed = await _send_in_graph(tool)

        tool.ainvoke.assert_not_awaited()
        assert replayed.error is not None
        assert replayed.error.kind is DispatchErrorKind.INTERRUPTED

    async def test_a_result_kept_before_the_digest_is_still_replayed(
        self, fake_redis: FakeRedis
    ) -> None:
        kept = StoredEffect.of("GMAIL_SEND_EMAIL", {"status": "sent"}, None)
        await fake_redis.set(f"{EFFECT_CLAIM_KEY_PREFIX}spawn_t1:call-7", kept.model_dump_json())
        tool = _tool()

        replayed = await _send_in_graph(tool)

        tool.ainvoke.assert_not_awaited()
        assert replayed.output == {"status": "sent"}

    async def test_the_same_call_id_for_another_tool_is_refused_and_never_acts(self) -> None:
        sent = _tool()
        drafted = _tool("GMAIL_CREATE_EMAIL_DRAFT")

        await _send_in_graph(sent)
        reused = await _send_in_graph(drafted)

        drafted.ainvoke.assert_not_awaited()
        assert reused.error == DispatchError(
            kind=DispatchErrorKind.IDEMPOTENCY_KEY_REUSED,
            detail=(
                "This idempotency key was already used for a different call; "
                "'GMAIL_CREATE_EMAIL_DRAFT' was not run."
            ),
            hint=(
                "Use a new idempotency key for each distinct call. Reuse a key only "
                "to retry the exact same call with the same arguments."
            ),
        )

    async def test_the_same_call_id_on_another_thread_acts_again(self) -> None:
        tool = _tool()
        other: RunnableConfig = {
            "configurable": {**_GRAPH_CALL["configurable"], "thread_id": "spawn_t2"}
        }

        await _send_in_graph(tool)
        await _send_in_graph(tool, other)

        assert tool.ainvoke.await_count == 2


class TestACallsDigest:
    """A claim is matched by this digest, so it names exactly one call and holds across deploys."""

    def test_the_tool_the_arguments_and_the_account_each_make_another_call(self) -> None:
        call = call_digest("GMAIL_SEND_EMAIL", {"to": "b@x"}, None)

        assert call != call_digest("GMAIL_CREATE_EMAIL_DRAFT", {"to": "b@x"}, None)
        assert call != call_digest("GMAIL_SEND_EMAIL", {"to": "c@x"}, None)
        assert call != call_digest("GMAIL_SEND_EMAIL", {"to": "b@x"}, "work@acme.com")

    def test_the_digest_bytes_are_pinned_so_a_claim_taken_before_a_deploy_still_matches(
        self,
    ) -> None:
        assert call_digest("GMAIL_SEND_EMAIL", {"to": "b@x"}, "work@acme.com") == (
            "07371097c12999ecec6e9ff510fd1465"
        )


class _Opaque:
    def __str__(self) -> str:
        return "opaque"


def test_a_stored_effect_keeps_its_account_and_writes_an_opaque_output_as_text() -> None:
    effect = StoredEffect.of("GMAIL_SEND_EMAIL", {"sent": _Opaque()}, "Personal")

    assert effect == StoredEffect(
        resolved_name="GMAIL_SEND_EMAIL", output={"sent": "opaque"}, account="Personal"
    )


class TestDispatchConfigTimezone:
    """A call outside any graph run has no run config, so its home zone comes from the profile."""

    async def test_a_dispatch_outside_any_run_reads_the_users_home_timezone(self) -> None:
        user = MagicMock(timezone="Asia/Kolkata")
        with patch(
            "app.memory.user_time.user_repository.get", new=AsyncMock(return_value=user)
        ) as profile:
            config = await dispatch_config_for(USER_ID)

        assert home_timezone_from_config(config).value == "Asia/Kolkata"
        profile.assert_awaited_once_with(USER_ID)

    async def test_a_run_that_carries_its_timezone_keeps_it_and_reads_no_profile(self) -> None:
        run: RunnableConfig = {"configurable": {"user_timezone": "America/New_York"}}
        with patch("app.memory.user_time.user_repository.get", new=AsyncMock()) as profile:
            config = await dispatch_config_for(USER_ID, run)

        assert home_timezone_from_config(config).value == "America/New_York"
        profile.assert_not_awaited()

    @pytest.mark.parametrize("stored", ["Mars/Olympus", None])
    async def test_a_profile_zone_that_does_not_parse_is_left_out_not_stamped_utc(
        self, stored: str | None
    ) -> None:
        user = MagicMock(timezone=stored)
        with patch("app.memory.user_time.user_repository.get", new=AsyncMock(return_value=user)):
            config = await dispatch_config_for(USER_ID)

        assert "user_timezone" not in config["configurable"]

    async def test_a_failed_profile_read_fails_the_dispatch(self) -> None:
        lookup = AsyncMock(side_effect=ConnectionError("mongo down"))
        with patch("app.memory.user_time.user_repository.get", new=lookup):
            with pytest.raises(ConnectionError, match="mongo down"):
                await dispatch_config_for(USER_ID)


class _RunConnectorArgs(BaseModel):
    connector_id: str
    argv: list[str]


@pytest.mark.unit
class TestSandboxConnectorWrites:
    """A connector write asks the user, and a sandbox script has no one to ask."""

    @pytest.fixture(autouse=True)
    def gh_connector(self) -> Iterator[None]:
        spec = make_connector_spec("cli")
        doc = make_connector_doc("c-1", USER_ID, spec, name="GitHub CLI")
        with stored_connectors(doc):
            yield

    async def _dispatch(
        self, argv: list[str], *, integration_only: bool
    ) -> tuple[ToolExecutionResult, MagicMock]:
        tool = _tool(name=RUN_CONNECTOR_TOOL, schema=_RunConnectorArgs)
        resolved = ResolvedTool(RUN_CONNECTOR_TOOL, tool, is_integration=True)
        with (
            patch(f"{MODULE}.resolve_tool", new=AsyncMock(return_value=resolved)),
            patch(f"{MODULE}.capture") as self.captured,
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name=RUN_CONNECTOR_TOOL,
                data={"connector_id": "c-1", "argv": argv},
                config=CONFIG,
                space=ToolSpace(
                    effect=AllowedEffect.READ_WRITE,
                    exposure=Exposure.INTERNAL,
                    integration_only=integration_only,
                ),
            )
        return result, tool

    async def test_a_write_from_a_sandbox_script_is_refused_before_it_runs(self) -> None:
        result, tool = await self._dispatch(["pr", "create", "-t", "x"], integration_only=True)

        assert result.ok is False
        assert result.error == DispatchError(
            kind=DispatchErrorKind.APPROVAL_REQUIRED,
            detail=f"'{RUN_CONNECTOR_TOOL}' would change something, which needs the user's approval.",
            hint="Make this call from the conversation with execute, where the user is asked first.",
        )
        tool.ainvoke.assert_not_awaited()
        assert self.captured.call_args.args == (
            UserId(USER_ID),
            ToolExecuteFailed(tool_name=RUN_CONNECTOR_TOOL, reason="approval_required"),
        )

    async def test_a_read_from_a_sandbox_script_runs(self) -> None:
        result, tool = await self._dispatch(["api", "user"], integration_only=True)

        assert result.ok is True
        tool.ainvoke.assert_awaited_once()

    async def test_a_write_from_the_conversation_runs_since_the_gate_already_asked(self) -> None:
        result, tool = await self._dispatch(["pr", "create", "-t", "x"], integration_only=False)

        assert result.ok is True
        tool.ainvoke.assert_awaited_once()


@tool(response_format="content_and_artifact")
def _with_terminal(query: str) -> tuple[str, dict[str, object]]:
    """Answer with text and the terminal view that goes with it."""
    return f"ran {query}", {"command": query, "stdout": "out", "stderr": "", "exit_code": 0}


@pytest.mark.unit
class TestArtifactsSurviveTheProxy:
    """A tool's artifact (a connector call's terminal view) is on the proxied call's ToolMessage."""

    async def test_the_executor_sees_the_terminal_view_of_a_proxied_connector_call(self) -> None:
        from app.agents.tools.execute.execute_tool import execute

        resolved = ResolvedTool("_with_terminal", _with_terminal, is_integration=False)
        with (
            patch(f"{MODULE}.resolve_tool", new=AsyncMock(return_value=resolved)),
            patch(f"{MODULE}.capture"),
        ):
            message = await execute.ainvoke(
                {
                    "type": "tool_call",
                    "id": "call-1",
                    "name": "execute",
                    "args": {
                        "task_description": "d",
                        "tool_name": "_with_terminal",
                        "data": {"query": "stripe get"},
                    },
                },
                config=CONFIG,
            )

        assert message.content == "ran stripe get"
        assert message.artifact == {
            "command": "stripe get",
            "stdout": "out",
            "stderr": "",
            "exit_code": 0,
        }
