"""The execute proxy tool — and the tool space it is confined to.

execute sits in EVERY subagent's tool set and resolves names globally, so it
is the one tool that can reach outside its agent's space. The factory is what
stops that: the unscoped instance is the executor's (its space IS the registry),
and a subagent builds one bound to its own dict.
"""

from datetime import UTC, datetime
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from pydantic import ValidationError
import pytest

from app.agents.tools.execute.dispatch import (
    ToolExecutionResult,
    ToolSpace,
    _dispatch_ticket,
    dispatch_tool,
)
from app.agents.tools.execute.execute_tool import build_execute_tool, execute
from app.agents.tools.execute.unwrap import unwrap_execute_call
from app.constants.execute import EXECUTE_TOOL_NAME
from app.models.connected_app_models import ConnectedAppGrantDocument, ConnectedAppScope
from app.models.execute_models import (
    AllowedEffect,
    ConnectedApp,
    DispatchError,
    DispatchErrorKind,
    Exposure,
)
from shared.py.approvals import ActionResult
from tests.factories import make_tool_call
from tests.helpers import last_await

MODULE = "app.agents.tools.execute.execute_tool"
GRANT_ID = "6812f0b3c9a14e2b7d5a9100"
SENT_AT = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
CONFIG: RunnableConfig = {"configurable": {"user_id": USER_ID}}


def _ok() -> ToolExecutionResult:
    return ToolExecutionResult(ok=True, resolved_name="GMAIL_SEND_EMAIL", output={"status": "sent"})


async def _invoke(tool, tool_name: str = "GMAIL_SEND_EMAIL") -> str:
    message = await tool.ainvoke(
        make_tool_call("execute", {"task_description": "d", "tool_name": tool_name, "data": {}}),
        config=CONFIG,
    )
    return message.content


@pytest.mark.unit
class TestDispatchTicketNames:
    """Ticket operations ride the proxy under reserved names — no bound tool, no schema; the branch runs before resolution, space checks, and validation."""

    def _config(self) -> RunnableConfig:
        return {
            "configurable": {
                "thread_id": "executor_conv-1",
                "user_id": USER_ID,
                "conversation_id": "conv-1",
            }
        }

    async def test_approve_routes_to_redeem_not_resolve(self) -> None:
        from app.agents.tools.execute import dispatch as dispatch_module
        from app.agents.tools.execute.dispatch import dispatch_tool
        from app.services.hil.ledger_decide import RedeemResult

        redeemed = RedeemResult(
            ok=True,
            approval_id="ap_1",
            action=ActionResult.EXECUTED,
            detail="sent",
        )
        with (
            patch.object(dispatch_module, "resolve_tool", new=AsyncMock()) as resolve,
            patch(
                "app.services.hil.ledger_decide.redeem_approved",
                new=AsyncMock(return_value=redeemed),
            ) as redeem,
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="approve",
                data={"id": "ap_1"},
                config=self._config(),
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )

        resolve.assert_not_awaited()
        redeem.assert_awaited_once_with(
            "ap_1",
            user_id=USER_ID,
            conversation_id="conv-1",
            caller="executor_conv-1",
            run_config=self._config(),
        )
        assert result.ok is True
        assert result.output == "Executed 'ap_1' (executed): sent"

    async def test_revoke_routes_to_revoke_ticket(self) -> None:
        from app.agents.tools.execute import dispatch as dispatch_module
        from app.agents.tools.execute.dispatch import dispatch_tool

        with (
            patch.object(dispatch_module, "resolve_tool", new=AsyncMock()) as resolve,
            patch(
                "app.services.hil.ledger_decide.revoke_ticket",
                new=AsyncMock(return_value="Revoked 'ap_1'."),
            ) as revoke,
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="revoke",
                data={"id": "ap_1"},
                config=self._config(),
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )

        resolve.assert_not_awaited()
        revoke.assert_awaited_once_with(
            "ap_1", user_id=USER_ID, conversation_id="conv-1", caller="executor_conv-1"
        )
        assert result.ok is True
        assert "Revoked" in str(result.output)

    async def test_missing_id_is_guidance_not_failure(self) -> None:
        """A ticket call without an id answers with the shape, not an error — refusals are read by the model, not counted as failures."""
        from app.agents.tools.execute.dispatch import dispatch_tool

        result = await dispatch_tool(
            user_id=USER_ID,
            tool_name="approve",
            data={},
            config=self._config(),
            space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
        )

        assert result.ok is True
        assert '{"id"' in str(result.output)

    async def test_ticket_names_never_resolve(self) -> None:
        """Fail closed: even if a provider catalog one day contains 'approve', resolution refuses it — tickets dispatch before resolution, always."""
        from app.agents.tools.execute.resolver import resolve_tool

        assert await resolve_tool(USER_ID, "approve") is None
        assert await resolve_tool(USER_ID, "revoke") is None

    async def test_tickets_refused_on_integration_only_surface(self) -> None:
        """Sandbox scripts carry no conversation identity, so every ticket check would miss — refuse loudly instead."""
        from app.agents.tools.execute import dispatch as dispatch_module
        from app.agents.tools.execute.dispatch import dispatch_tool

        with (
            patch.object(dispatch_module, "resolve_tool", new=AsyncMock()),
        ):
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="approve",
                data={"id": "ap_1"},
                config=self._config(),
                space=ToolSpace(
                    effect=AllowedEffect.READ_WRITE,
                    exposure=Exposure.INTERNAL,
                    integration_only=True,
                ),
            )

        assert result.ok is False
        assert result.error is not None
        assert "conversation ticket" in result.error.detail

    async def test_ticket_bypasses_caller_tool_space(self) -> None:
        """Control-plane ops belong to no provider space: a scoped subagent redeems its own ticket even though 'approve' is in no registry."""
        from app.agents.tools.execute import dispatch as dispatch_module
        from app.agents.tools.execute.dispatch import dispatch_tool
        from app.services.hil.ledger_decide import RedeemResult

        redeemed = RedeemResult(
            ok=True,
            approval_id="ap_1",
            action=ActionResult.EXECUTED,
            detail="sent",
        )
        with (
            patch(
                "app.services.hil.ledger_decide.redeem_approved",
                new=AsyncMock(return_value=redeemed),
            ) as redeem,
        ):
            with patch.object(dispatch_module, "resolve_tool", new=AsyncMock()):
                result = await dispatch_tool(
                    user_id=USER_ID,
                    tool_name="approve",
                    data={"id": "ap_1"},
                    config=self._config(),
                    space=ToolSpace(
                        effect=AllowedEffect.READ_WRITE,
                        exposure=Exposure.INTERNAL,
                        tool_names={"GMAIL_SEND_EMAIL"},
                    ),
                )

        redeem.assert_awaited_once()
        assert result.ok is True


@pytest.mark.unit
class TestExecuteToolScope:
    async def test_the_registry_instance_is_unscoped(self) -> None:
        """The executor's space is the whole registry — scoping it would refuse every tool it is supposed to run."""
        with patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=_ok())) as dispatch:
            await _invoke(execute)
        assert last_await(dispatch).kwargs["space"] == ToolSpace(
            effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL, tool_names=None
        )

    async def test_a_scoped_instance_passes_its_live_tool_set(self) -> None:
        """Read at CALL time, not build time: a subagent keeps adding to its dict (todo tools, finish_task) after execute is put in it, and a snapshot taken then would refuse every tool added afterwards."""
        scoped_tools: dict[str, StructuredTool] = {}
        proxy = build_execute_tool(scoped_tools)
        scoped_tools["GMAIL_SEND_EMAIL"] = StructuredTool.from_function(
            func=lambda: None, name="GMAIL_SEND_EMAIL", description="Send."
        )
        with patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=_ok())) as dispatch:
            await _invoke(proxy)
        assert last_await(dispatch).kwargs["space"].tool_names == {"GMAIL_SEND_EMAIL"}

    async def test_a_scoped_instance_keeps_the_proxy_name(self) -> None:
        """The name is a constant five other seams key on (HIL unwrap, the stream formatter, the analytics dedupe) — a per-agent instance must not rename it."""
        assert build_execute_tool({}).name == EXECUTE_TOOL_NAME == execute.name

    async def test_a_refusal_comes_back_as_a_structured_error(self) -> None:
        refusal = ToolExecutionResult(
            ok=False,
            resolved_name="SLACK_SEND_MESSAGE",
            error=DispatchError(
                kind=DispatchErrorKind.OUT_OF_SCOPE, detail="not here", hint="ask the executor"
            ),
        )
        with patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=refusal)):
            body = json.loads(await _invoke(build_execute_tool({}), "SLACK_SEND_MESSAGE"))
        assert body == {
            "ok": False,
            "error": "out_of_scope",
            "detail": "not here",
            "next": "ask the executor",
        }


@pytest.mark.unit
class TestAConnectedAppsAsk:
    """A run answering an app's ask_gaia reaches tools through execute in the app's own space."""

    GRANT = ConnectedAppGrantDocument(
        id=GRANT_ID,
        user_id=USER_ID,
        client_id="client-1",
        scopes=[ConnectedAppScope.READ, ConnectedAppScope.WRITE],
        last_seen_at=datetime.now(UTC),
    )

    async def test_the_call_dispatches_in_the_asking_apps_space(self) -> None:
        with (
            patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=_ok())) as dispatch,
            patch(
                "app.services.connected_apps.grants.get_active_grant",
                AsyncMock(return_value=self.GRANT),
            ),
            patch("app.services.connected_apps.clients.get_client", AsyncMock()),
            patch(
                "app.services.connected_apps.clients.client_identity",
                MagicMock(return_value=SimpleNamespace(name="Claude")),
            ),
        ):
            await execute.ainvoke(
                make_tool_call(
                    "execute", {"task_description": "d", "tool_name": "create_todo", "data": {}}
                ),
                config={"configurable": {"user_id": USER_ID, "connected_app_grant_id": GRANT_ID}},
            )

        space = last_await(dispatch).kwargs["space"]
        assert space.exposure is Exposure.EXTERNAL
        assert space.app == ConnectedApp(grant_id=GRANT_ID, name="Claude")

    async def test_a_scoped_read_only_ask_keeps_its_tools_and_effect_in_the_apps_space(
        self,
    ) -> None:
        scoped_tools = {
            "create_todo": StructuredTool.from_function(
                func=lambda: None, name="create_todo", description="Add a todo."
            )
        }
        with (
            patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=_ok())) as dispatch,
            patch(
                "app.services.connected_apps.grants.get_active_grant",
                AsyncMock(return_value=self.GRANT),
            ) as active,
            patch("app.services.connected_apps.clients.get_client", AsyncMock()) as client,
            patch(
                "app.services.connected_apps.clients.client_identity",
                MagicMock(return_value=SimpleNamespace(name="Claude")),
            ),
        ):
            await build_execute_tool(scoped_tools).ainvoke(
                make_tool_call(
                    "execute", {"task_description": "d", "tool_name": "create_todo", "data": {}}
                ),
                config={
                    "configurable": {
                        "user_id": USER_ID,
                        "connected_app_grant_id": GRANT_ID,
                        "read_only": True,
                    }
                },
            )

        active.assert_awaited_once_with(GRANT_ID)
        client.assert_awaited_once_with("client-1")
        assert last_await(dispatch).kwargs["space"] == ToolSpace(
            effect=AllowedEffect.READ_ONLY,
            exposure=Exposure.EXTERNAL,
            tool_names={"create_todo"},
            app=ConnectedApp(grant_id=GRANT_ID, name="Claude"),
        )

    async def test_an_ask_whose_grant_ended_runs_nothing_and_says_the_app_disconnected(
        self,
    ) -> None:
        with (
            patch(f"{MODULE}.dispatch_tool", new=AsyncMock()) as dispatch,
            patch(
                "app.services.connected_apps.grants.get_active_grant", AsyncMock(return_value=None)
            ),
        ):
            answer = await build_execute_tool().ainvoke(
                make_tool_call(
                    "execute", {"task_description": "d", "tool_name": "create_todo", "data": {}}
                ),
                config={"configurable": {"user_id": USER_ID, "connected_app_grant_id": GRANT_ID}},
            )

        dispatch.assert_not_awaited()
        assert "no longer connected to GAIA with write access" in str(answer.content)


@pytest.mark.unit
class TestTicketIdentity:
    """A ticket is checked against the caller's own identity; missing parts are blank, never another run's."""

    @pytest.mark.parametrize(
        ("user_id", "configurable", "expected"),
        [
            (
                "u-param",
                {"user_id": "u-cfg", "thread_id": "t1", "conversation_id": "c1"},
                {"user_id": "u-cfg", "conversation_id": "c1", "caller": "t1"},
            ),
            ("u-param", {}, {"user_id": "u-param", "conversation_id": "", "caller": ""}),
            (None, {}, {"user_id": "", "conversation_id": "", "caller": ""}),
        ],
        ids=["configurable_wins", "falls_back_to_the_dispatch_user", "nobody"],
    )
    async def test_a_revoke_carries_the_callers_identity(
        self, user_id: str | None, configurable: dict[str, str], expected: dict[str, str]
    ) -> None:
        with patch(
            "app.services.hil.ledger_decide.revoke_ticket",
            new=AsyncMock(return_value="Revoked 'ap_1'."),
        ) as revoke:
            await dispatch_tool(
                user_id=user_id,
                tool_name="revoke",
                data={"id": "ap_1"},
                config={"configurable": configurable},
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        revoke.assert_awaited_once_with("ap_1", **expected)

    @pytest.mark.parametrize("ticket_id", ["", 7], ids=["blank", "not_a_string"])
    async def test_an_unusable_id_is_answered_with_the_expected_shape(
        self, ticket_id: object
    ) -> None:
        with patch("app.services.hil.ledger_decide.revoke_ticket", new=AsyncMock()) as revoke:
            result = await dispatch_tool(
                user_id=USER_ID,
                tool_name="revoke",
                data={"id": ticket_id},
                config=CONFIG,
                space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
            )
        revoke.assert_not_awaited()
        assert result.output == 'Error: name the ticket. revoke needs data {"id": "<approval_id>"}.'

    async def test_a_ticket_name_with_no_handler_fails_loud(self) -> None:
        with pytest.raises(ValueError, match="Unknown ticket operation 'redeem'."):
            await _dispatch_ticket(
                user_id=USER_ID, tool_name="redeem", data={"id": "ap_1"}, config=CONFIG
            )


@pytest.mark.unit
class TestExecuteToolCall:
    """What a freshly built proxy hands dispatch, and how it renders the answer back to the model."""

    @pytest.mark.parametrize("space", [None, {}], ids=["executor", "subagent"])
    async def test_the_call_is_dispatched_as_the_calling_user(
        self, space: dict[str, StructuredTool] | None
    ) -> None:
        with patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=_ok())) as dispatch:
            await build_execute_tool(space).ainvoke(
                make_tool_call(
                    "execute",
                    {"task_description": "d", "tool_name": "GMAIL_SEND_EMAIL", "data": {"to": "a"}},
                    "call_x",
                ),
                config=CONFIG,
            )
        kwargs = last_await(dispatch).kwargs
        assert kwargs["user_id"] == USER_ID
        assert kwargs["tool_name"] == "GMAIL_SEND_EMAIL"
        assert kwargs["data"] == {"to": "a"}
        assert kwargs["config"]["configurable"] == {"user_id": USER_ID, "execute_call_id": "call_x"}

    async def test_a_run_with_no_configurable_still_dispatches_under_its_execute_call(self) -> None:
        with patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=_ok())) as dispatch:
            await execute.ainvoke(
                make_tool_call(
                    "execute",
                    {"task_description": "d", "tool_name": "GMAIL_SEND_EMAIL", "data": {}},
                    "call_x",
                ),
                config={},
            )
        assert last_await(dispatch).kwargs["config"]["configurable"] == {
            "execute_call_id": "call_x"
        }

    @pytest.mark.regression
    async def test_data_sent_as_a_json_encoded_object_is_dispatched_as_that_object(self) -> None:
        # Captured from prod: the model JSON-encoded `data` (18 refused calls, 6 users).
        with patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=_ok())) as dispatch:
            await execute.ainvoke(
                make_tool_call(
                    "execute",
                    {
                        "task_description": "Fetching last month's mail",
                        "tool_name": "GMAIL_FETCH_MESSAGES",
                        "data": '{"fields": ["id", "from"], "timeframe": "1m"}',
                    },
                ),
                config=CONFIG,
            )
        assert last_await(dispatch).kwargs["data"] == {"fields": ["id", "from"], "timeframe": "1m"}

    @pytest.mark.parametrize("data", ['["a", "b"]', "not json", "{broken"])
    async def test_data_that_is_not_an_object_still_fails_the_args_schema(self, data: str) -> None:
        with patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=_ok())) as dispatch:
            with pytest.raises(ValidationError, match="data"):
                await execute.ainvoke(
                    make_tool_call(
                        "execute",
                        {"task_description": "d", "tool_name": "GMAIL_SEND_EMAIL", "data": data},
                    ),
                    config=CONFIG,
                )
        dispatch.assert_not_awaited()

    def test_the_schema_the_model_sees_still_asks_for_an_object(self) -> None:
        assert execute.args["data"]["type"] == "object"

    @pytest.mark.regression
    def test_the_gate_and_card_see_the_same_args_dispatch_runs(self) -> None:
        """Seen live: the card showed {} for a JSON-encoded data the proxy then ran, so the HIL gate judged empty args."""
        call: dict[str, object] = {
            "tool_name": "GMAIL_FETCH_MESSAGES",
            "data": '{"timeframe": "14d"}',
        }
        assert unwrap_execute_call(EXECUTE_TOOL_NAME, call) == (
            "GMAIL_FETCH_MESSAGES",
            {"timeframe": "14d"},
        )

    async def test_a_tool_name_analytics_cannot_carry_fails_the_args_schema_before_dispatch(
        self,
    ) -> None:
        with patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=_ok())) as dispatch:
            with pytest.raises(ValidationError, match="tool_name"):
                await _invoke(execute, tool_name="send an email")
        dispatch.assert_not_awaited()

    @pytest.mark.parametrize(
        ("output", "rendered"),
        [
            ("already text", "already text"),
            (
                {"at": datetime(2026, 1, 2, tzinfo=UTC)},
                json.dumps({"at": "2026-01-02 00:00:00+00:00"}),
            ),
        ],
        ids=["text", "structured"],
    )
    async def test_a_tools_output_reaches_the_model_as_text(
        self, output: object, rendered: str
    ) -> None:
        result = ToolExecutionResult(ok=True, resolved_name="GMAIL_SEND_EMAIL", output=output)
        with patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=result)):
            assert await _invoke(build_execute_tool()) == rendered

    @pytest.mark.parametrize(
        ("output", "rendered"),
        [
            (
                {"data": [1], "successful": True},
                json.dumps({"ran_as_account": "Work", "data": [1], "successful": True}),
            ),
            ("plain text", "ran_as_account: Work\nplain text"),
            ([1, 2], json.dumps({"ran_as_account": "Work", "result": [1, 2]})),
            # Provider data carries datetimes JSON cannot encode natively.
            (
                {"sent_at": SENT_AT},
                json.dumps({"ran_as_account": "Work", "sent_at": str(SENT_AT)}),
            ),
            ([SENT_AT], json.dumps({"ran_as_account": "Work", "result": [str(SENT_AT)]})),
        ],
        ids=["structured", "text", "other", "structured_with_a_date", "other_with_a_date"],
    )
    async def test_with_several_accounts_the_model_is_told_which_one_answered(
        self, output: object, rendered: str
    ) -> None:
        """Seen live: a call that omitted account ran as the primary and was reported as another account."""
        result = ToolExecutionResult(
            ok=True, resolved_name="GMAIL_SEND_EMAIL", output=output, account="Work"
        )
        with patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=result)):
            assert await _invoke(build_execute_tool()) == rendered

    async def test_fields_and_limit_project_enveloped_lists_without_truncating_at_default_50(
        self,
    ) -> None:
        prs = [{"number": i, "title": f"PR {i}", "body": "huge " * 500} for i in range(1, 65)]
        result = ToolExecutionResult(
            ok=True,
            resolved_name="GITHUB_LIST_PULL_REQUESTS",
            output=json.dumps({"data": {"total_count": 64, "pull_requests": prs}}),
        )
        with patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=result)):
            msg_fields_only = await execute.ainvoke(
                make_tool_call(
                    "execute",
                    {
                        "task_description": "List PRs",
                        "tool_name": "GITHUB_LIST_PULL_REQUESTS",
                        "data": {},
                        "fields": ["number", "title"],
                    },
                ),
                config=CONFIG,
            )
            msg_with_limit = await execute.ainvoke(
                make_tool_call(
                    "execute",
                    {
                        "task_description": "List top 5 PRs",
                        "tool_name": "GITHUB_LIST_PULL_REQUESTS",
                        "data": {},
                        "fields": ["number"],
                        "limit": 5,
                    },
                ),
                config=CONFIG,
            )

        body_all = json.loads(msg_fields_only.content)
        assert body_all["data"]["total_count"] == 64
        assert len(body_all["data"]["pull_requests"]) == 64
        assert body_all["data"]["pull_requests"][0] == {"number": 1, "title": "PR 1"}

        body_lim = json.loads(msg_with_limit.content)
        assert len(body_lim["data"]["pull_requests"]) == 5
        assert body_lim["data"]["pull_requests"][0] == {"number": 1}

    async def test_fields_on_non_list_output_leaves_payload_untouched(self) -> None:
        result = ToolExecutionResult(
            ok=True,
            resolved_name="GMAIL_SEND_EMAIL",
            output={"status": "sent", "id": "m1"},
        )
        with patch(f"{MODULE}.dispatch_tool", new=AsyncMock(return_value=result)):
            msg = await execute.ainvoke(
                make_tool_call(
                    "execute",
                    {
                        "task_description": "Send",
                        "tool_name": "GMAIL_SEND_EMAIL",
                        "data": {},
                        "fields": ["id"],
                    },
                ),
                config=CONFIG,
            )
        assert json.loads(msg.content) == {"status": "sent", "id": "m1"}
