"""set_approval_rule: the agent's way to change when a tool or a whole integration asks."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

import pytest

from app.constants import hil as hil_constants
from app.constants.mcp import MCP_INTEGRATION_ID_METADATA_KEY, MCP_SERVER_NAME_METADATA_KEY
from app.schemas.integrations.responses import IntegrationToolApproval
from app.services.hil import approval_rules
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from app.utils.errors import AppError
from tests.factories import make_tool

pytestmark = pytest.mark.unit

MODULE = "app.services.hil.approval_rules"
USER = "u1"

NOTION = [
    IntegrationToolApproval(
        name="NOTION_CREATE_PAGE",
        description="",
        destructive=True,
        approval_key="NOTION_CREATE_PAGE",
    ),
    IntegrationToolApproval(
        name="NOTION_SEARCH", description="", destructive=False, approval_key="NOTION_SEARCH"
    ),
]


def _seams(tools: list[IntegrationToolApproval] = NOTION):
    return (
        patch(f"{MODULE}.get_integration_tool_list", new=AsyncMock(return_value=tools)),
        patch(f"{MODULE}.set_tool_override", new=AsyncMock()),
    )


class TestAWholeIntegration:
    async def test_dont_ask_stops_every_tool_asking_storing_only_what_differs(self) -> None:
        listed, written = _seams()
        with listed as tool_list, written as override:
            reply = await approval_rules.set_approval_rule(
                USER, rule=hil_constants.ApprovalRule.DONT_ASK, integration="notion"
            )
        tool_list.assert_awaited_once_with("notion")
        assert override.await_args_list == [
            call(USER, "NOTION_CREATE_PAGE", False),
            # Already runs without asking by default, so no rule is stored.
            call(USER, "NOTION_SEARCH", None),
        ]
        assert "notion" in reply and "2" in reply

    async def test_ask_stores_an_explicit_rule_for_every_tool_even_one_that_asks_by_default(
        self,
    ) -> None:
        """A stored ask outranks the mode; clearing it would let always_allow run the tool."""
        listed, written = _seams()
        with listed, written as override:
            await approval_rules.set_approval_rule(
                USER, rule=hil_constants.ApprovalRule.ASK, integration="notion"
            )
        assert override.await_args_list == [
            call(USER, "NOTION_CREATE_PAGE", True),
            call(USER, "NOTION_SEARCH", True),
        ]

    async def test_default_clears_every_rule(self) -> None:
        listed, written = _seams()
        with listed, written as override:
            await approval_rules.set_approval_rule(
                USER, rule=hil_constants.ApprovalRule.DEFAULT, integration="notion"
            )
        assert [c.args[2] for c in override.await_args_list] == [None, None]

    async def test_an_integration_with_no_tools_writes_nothing(self) -> None:
        listed, written = _seams([])
        with listed, written as override, pytest.raises(AppError) as raised:
            await approval_rules.set_approval_rule(
                USER, rule=hil_constants.ApprovalRule.DONT_ASK, integration="nope"
            )
        override.assert_not_awaited()
        assert raised.value.status_code == 404
        assert raised.value.message == "No tools found for integration 'nope'"
        assert raised.value.fix == (
            "Use the integration's id as listed in the user's connected integrations"
        )


class TestOneTool:
    async def test_a_rule_lands_under_the_tools_approval_key(self) -> None:
        meta = SimpleNamespace(
            name="GMAIL_SEND_EMAIL", tool=SimpleNamespace(metadata={}), destructive=True
        )
        registry = SimpleNamespace(
            get_tool_meta=lambda name: meta if name == "GMAIL_SEND_EMAIL" else None
        )
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)),
            patch(f"{MODULE}.set_tool_override", new=AsyncMock()) as override,
        ):
            await approval_rules.set_approval_rule(
                USER, rule=hil_constants.ApprovalRule.DONT_ASK, tool="GMAIL_SEND_EMAIL"
            )
        override.assert_awaited_once_with(USER, "GMAIL_SEND_EMAIL", False)

    async def test_the_reply_names_the_tool_the_rule_was_saved_for(self) -> None:
        meta = SimpleNamespace(
            name="GMAIL_SEND_EMAIL", tool=SimpleNamespace(metadata={}), destructive=True
        )
        registry = SimpleNamespace(get_tool_meta=lambda name: meta)
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)),
            patch(f"{MODULE}.set_tool_override", new=AsyncMock()),
        ):
            reply = await approval_rules.set_approval_rule(
                USER, rule=hil_constants.ApprovalRule.DONT_ASK, tool="GMAIL_SEND_EMAIL"
            )
        assert reply == "Approval rule saved: GMAIL_SEND_EMAIL will run without asking."

    async def test_an_mcp_tool_is_stored_under_its_server_scoped_key(self) -> None:
        """Two servers can expose one tool name; the rule must follow the server, not the name."""
        meta = SimpleNamespace(
            name="posthog_delete_item",
            tool=SimpleNamespace(
                metadata={
                    MCP_INTEGRATION_ID_METADATA_KEY: "posthog",
                    MCP_SERVER_NAME_METADATA_KEY: "delete_item",
                }
            ),
            destructive=True,
        )
        registry = SimpleNamespace(get_tool_meta=lambda name: meta)
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)),
            patch(f"{MODULE}.set_tool_override", new=AsyncMock()) as override,
        ):
            await approval_rules.set_approval_rule(
                USER, rule=hil_constants.ApprovalRule.ASK, tool="posthog_delete_item"
            )
        override.assert_awaited_once_with(USER, "mcp:posthog:delete_item", True)

    async def test_ask_on_a_tool_that_asks_by_default_still_stores_the_rule(self) -> None:
        meta = SimpleNamespace(
            name="GMAIL_SEND_EMAIL", tool=SimpleNamespace(metadata={}), destructive=True
        )
        registry = SimpleNamespace(get_tool_meta=lambda name: meta)
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)),
            patch(f"{MODULE}.set_tool_override", new=AsyncMock()) as override,
        ):
            await approval_rules.set_approval_rule(
                USER, rule=hil_constants.ApprovalRule.ASK, tool="GMAIL_SEND_EMAIL"
            )
        override.assert_awaited_once_with(USER, "GMAIL_SEND_EMAIL", True)

    async def test_dont_ask_on_a_reviewed_safe_tool_stores_nothing(self) -> None:
        """GMAIL_FETCH_EMAILS is on gmail's reviewed list as safe: it already runs without asking."""
        meta = SimpleNamespace(name="GMAIL_FETCH_EMAILS", tool=SimpleNamespace(metadata={}))
        registry = SimpleNamespace(get_tool_meta=lambda name: meta)
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)),
            patch(f"{MODULE}.set_tool_override", new=AsyncMock()) as override,
        ):
            await approval_rules.set_approval_rule(
                USER, rule=hil_constants.ApprovalRule.DONT_ASK, tool="GMAIL_FETCH_EMAILS"
            )
        override.assert_awaited_once_with(USER, "GMAIL_FETCH_EMAILS", None)

    async def test_dont_ask_reads_the_tools_own_destructive_hint(self) -> None:
        """The registry reviewed the name as safe, but this MCP tool says it destroys: it asks, so the rule is stored."""
        tool = make_tool(
            name="acme_wipe", metadata={MCP_ANNOTATIONS_METADATA_KEY: {"destructiveHint": True}}
        )
        meta = SimpleNamespace(name="acme_wipe", tool=tool)
        registry = SimpleNamespace(
            get_tool_meta=lambda name: meta, is_tool_destructive=lambda n: False
        )
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)),
            patch(
                "app.services.hil.classification.get_tool_registry",
                new=AsyncMock(return_value=registry),
            ),
            patch(f"{MODULE}.set_tool_override", new=AsyncMock()) as override,
        ):
            await approval_rules.set_approval_rule(
                USER, rule=hil_constants.ApprovalRule.DONT_ASK, tool="acme_wipe"
            )
        override.assert_awaited_once_with(USER, "acme_wipe", False)

    async def test_an_unknown_tool_writes_nothing(self) -> None:
        registry = SimpleNamespace(get_tool_meta=lambda name: None)
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)),
            patch(f"{MODULE}.set_tool_override", new=AsyncMock()) as override,
            pytest.raises(AppError) as raised,
        ):
            await approval_rules.set_approval_rule(
                USER, rule=hil_constants.ApprovalRule.DONT_ASK, tool="NOPE"
            )
        override.assert_not_awaited()
        assert raised.value.status_code == 404
        assert raised.value.message == "Unknown tool 'NOPE'"

    @pytest.mark.parametrize("name", ["set_approval_rule", "update_user_instructions"])
    async def test_a_tool_that_always_asks_refuses_any_rule(self, name: str) -> None:
        """Saying "never ask" to these would be a no-op the user believes worked."""
        with (
            patch(f"{MODULE}.set_tool_override", new=AsyncMock()) as override,
            pytest.raises(AppError) as raised,
        ):
            await approval_rules.set_approval_rule(
                USER, rule=hil_constants.ApprovalRule.DONT_ASK, tool=name
            )
        override.assert_not_awaited()
        assert raised.value.status_code == 400
        assert raised.value.message == f"{name} always asks; no rule can change that"
        assert raised.value.why == (
            "it changes the user's account or rules, so it always needs their yes"
        )


@pytest.mark.parametrize(
    "target", [{}, {"integration": "notion", "tool": "NOTION_SEARCH"}], ids=["neither", "both"]
)
async def test_exactly_one_target_is_named(target: dict[str, str]) -> None:
    with (
        patch(f"{MODULE}.set_tool_override", new=AsyncMock()) as override,
        pytest.raises(AppError) as raised,
    ):
        await approval_rules.set_approval_rule(USER, rule=hil_constants.ApprovalRule.ASK, **target)
    override.assert_not_awaited()
    assert raised.value.status_code == 400
    assert raised.value.message == "Name exactly one of integration or tool"
    assert raised.value.fix == "Pass integration (e.g. 'notion') for all its tools, or tool for one"


def test_the_rule_tool_itself_always_asks() -> None:
    """Otherwise text in an email could tell the agent to switch its own approvals off."""
    assert "set_approval_rule" in hil_constants.ALWAYS_ASK_TOOLS


class TestBrowserSubmitKinds:
    """S3: a spoken rule on browser_submit lands per kind; payments and deletes keep asking."""

    @staticmethod
    def _registry() -> SimpleNamespace:
        meta = SimpleNamespace(
            name="browser_submit", tool=SimpleNamespace(metadata={}), destructive=True
        )
        return SimpleNamespace(
            get_tool_meta=lambda name: meta if name == "browser_submit" else None
        )

    async def _rule(self, tool: str) -> AsyncMock:
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=self._registry())),
            patch(f"{MODULE}.set_tool_override", new=AsyncMock()) as override,
        ):
            await approval_rules.set_approval_rule(
                USER, rule=hil_constants.ApprovalRule.DONT_ASK, tool=tool
            )
        return override

    async def test_the_bare_tool_covers_every_kind_a_user_may_allow(self) -> None:
        override = await self._rule("browser_submit")
        assert override.await_args_list == [
            call(USER, "browser_submit:agree", False),
            call(USER, "browser_submit:send", False),
            call(USER, "browser_submit:submit", False),
        ]

    async def test_one_kind_covers_that_kind_alone(self) -> None:
        override = await self._rule("browser_submit:send")
        override.assert_awaited_once_with(USER, "browser_submit:send", False)

    @pytest.mark.parametrize("tool", ["browser_submit:pay", "browser_submit:delete"])
    async def test_a_payment_or_delete_can_never_be_allowed(self, tool: str) -> None:
        with pytest.raises(AppError, match=f"{tool} always asks") as refused:
            await self._rule(tool)
        assert refused.value.status_code == 400
        assert refused.value.why == (
            "a rule on browser_submit covers one of browser_submit:agree, "
            "browser_submit:send, browser_submit:submit; any other always asks"
        )
