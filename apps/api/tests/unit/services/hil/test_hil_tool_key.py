"""The one HIL tool key: overrides, never-auto rules and verdicts all store under it."""

import pytest

from app.services.hil.tool_key import (
    ConnectorCommand,
    MCPToolIdentity,
    NoRuleUnderKey,
    RuleKey,
    check_rule_key,
    connector_command_key,
    hil_call_key,
    hil_tool_key,
    mcp_tool_identity,
    parse_hil_tool_key,
    rule_keys,
)
from tests.factories import make_tool


@pytest.mark.unit
class TestHilToolKey:
    def test_a_registry_tool_keeps_its_bare_name(self) -> None:
        assert hil_tool_key("GMAIL_SEND_EMAIL", None) == "GMAIL_SEND_EMAIL"

    def test_an_mcp_tool_is_keyed_on_its_server_and_server_side_name(self) -> None:
        identity = MCPToolIdentity(integration_id="srv_a", server_name="delete_item")
        assert hil_tool_key("posthog_delete_item", identity) == "mcp:srv_a:delete_item"

    def test_a_scoped_key_parses_back_to_its_identity(self) -> None:
        assert parse_hil_tool_key("mcp:srv_a:ns:delete_item") == MCPToolIdentity(
            integration_id="srv_a", server_name="ns:delete_item"
        )

    def test_a_bare_key_parses_to_none(self) -> None:
        assert parse_hil_tool_key("GMAIL_SEND_EMAIL") is None

    def test_a_connector_key_parses_back_to_its_connector_and_command_type(self) -> None:
        command = ConnectorCommand(connector_id="c-1", command_type="POST /emails")

        assert connector_command_key(command) == "connector:c-1:POST /emails"
        assert parse_hil_tool_key(connector_command_key(command)) == command

    @pytest.mark.parametrize("key", ["connector:c-1", "connector::pr create", "mcp:srv_a"])
    def test_a_scoped_key_missing_a_half_is_malformed(self, key: str) -> None:
        with pytest.raises(ValueError, match="Malformed"):
            parse_hil_tool_key(key)


@pytest.mark.unit
class TestMcpToolIdentity:
    def test_reads_the_stamped_server_identity_not_the_gaia_name(self) -> None:
        tool = make_tool(
            name="posthog_delete_item",
            metadata={"integration_id": "srv_a", "mcp_server_name": "delete_item"},
        )
        assert mcp_tool_identity(tool) == MCPToolIdentity(
            integration_id="srv_a", server_name="delete_item"
        )

    @pytest.mark.parametrize("metadata", [None, {}, {"integration_id": ""}, {"other": "x"}])
    def test_a_non_mcp_tool_has_no_identity(self, metadata: dict[str, object] | None) -> None:
        assert mcp_tool_identity(make_tool(metadata=metadata)) is None

    def test_no_tool_has_no_identity(self) -> None:
        assert mcp_tool_identity(None) is None

    def test_an_mcp_tool_missing_its_server_name_fails_loudly(self) -> None:
        with pytest.raises(ValueError, match="mcp_server_name"):
            mcp_tool_identity(make_tool(metadata={"integration_id": "srv_a"}))


@pytest.mark.unit
class TestHilCallKey:
    """S3: a browser_submit call's rules are kept per final kind, every other call's per tool."""

    def test_a_browser_submit_is_keyed_by_its_kind(self) -> None:
        assert hil_call_key("browser_submit", None, {"kind": "send"}) == "browser_submit:send"

    def test_any_other_call_keeps_its_tools_key(self) -> None:
        identity = MCPToolIdentity(integration_id="srv_a", server_name="delete_item")
        keyed = hil_call_key("posthog_delete_item", identity, {"kind": "x"})
        assert keyed == "mcp:srv_a:delete_item"
        assert hil_call_key("GMAIL_SEND_EMAIL", None, {}) == "GMAIL_SEND_EMAIL"

    @pytest.mark.parametrize("args", [{"kind": ""}, {"kind": 3}])
    def test_a_browser_submit_with_a_malformed_kind_is_refused_a_key(
        self, args: dict[str, object]
    ) -> None:
        with pytest.raises(ValueError, match="browser_submit call carries no kind"):
            hil_call_key("browser_submit", None, args)

    @pytest.mark.parametrize("args", [{}, {"kind": None}])
    def test_a_browser_submit_whose_kind_was_not_read_keys_where_no_rule_lives(
        self, args: dict[str, object]
    ) -> None:
        assert hil_call_key("browser_submit", None, args) == "browser_submit"

    def test_a_keyed_tool_whose_kind_was_not_read_keeps_the_mcp_scope_of_its_tool(self) -> None:
        identity = MCPToolIdentity(integration_id="srv_a", server_name="submit")
        assert hil_call_key("browser_submit", identity, {}) == "mcp:srv_a:submit"


@pytest.mark.unit
class TestRuleKeys:
    def test_a_browser_submit_rule_lives_under_each_kind_a_user_may_allow(self) -> None:
        assert rule_keys("browser_submit", None) == (
            RuleKey("browser_submit:agree", "agree"),
            RuleKey("browser_submit:send", "send"),
            RuleKey("browser_submit:submit", "submit"),
        )

    def test_any_other_tools_rule_lives_under_its_key(self) -> None:
        identity = MCPToolIdentity(integration_id="srv_a", server_name="delete_item")
        assert rule_keys("posthog_delete_item", identity) == (
            RuleKey("mcp:srv_a:delete_item", None),
        )

    @pytest.mark.parametrize(
        "key", ["browser_submit", "browser_submit:pay", "browser_submit:delete"]
    )
    def test_no_rule_lives_under_a_bare_or_always_asking_browser_submit_key(self, key: str) -> None:
        with pytest.raises(NoRuleUnderKey) as refused:
            check_rule_key(key)
        assert str(refused.value) == (
            "browser_submit keeps its rules per kind (agree, send, submit); any other asks every time"
        )

    @pytest.mark.parametrize("key", ["browser_submit:send", "GMAIL_SEND_EMAIL", "mcp:a:b"])
    def test_every_other_key_takes_a_rule(self, key: str) -> None:
        check_rule_key(key)
