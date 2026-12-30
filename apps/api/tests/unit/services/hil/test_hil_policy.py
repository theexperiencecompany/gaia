"""Attacks on the gating policy (app/services/hil/policy.py).

Three things decide whether a destructive call runs unattended, and each is attacked:

* the user's mode and per-tool overrides (resolve_policy / is_gated);
* the fail-open in _preferences, which is only safe while HIL is off — it must
  re-raise the moment the default becomes a gating mode;
* has_pausing_sibling, which suppresses auto-approval when a sibling call will
  pause the node — the guard that stopped one send becoming two. A sibling pauses
  either at its own gate or, for HIL_PAUSING_TOOLS, without ever being gated.
"""

from dataclasses import replace
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, patch

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolCall
from langchain_core.tools import BaseTool
import pytest

from app.constants.execute import EXECUTE_TOOL_NAME
from app.models.hil_models import HILMode, HILPreferences
from app.services.hil.policy import (
    CallPolicy,
    PolicyAllow,
    PolicyAuto,
    asks_every_time,
    gated_tool_object,
    is_gated,
    resolve_policy,
    resolved_tool_key,
)
from app.services.hil.utils import WhyAsked
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from shared.py.approvals import HilAskReason, HilGuardSource
from tests.factories import make_tool

from .conftest import USER_ID, make_request, resolver_returning

MODULE = "app.services.hil.policy"
CLASSIFICATION = "app.services.hil.classification"
ALLOW = PolicyAllow()
CLASSIFIED = HilGuardSource.CLASSIFIED
OVERRIDE_ASK = WhyAsked(HilAskReason.OVERRIDE, HilGuardSource.OVERRIDE)
FLOOR_ASK = WhyAsked(HilAskReason.FLOOR, HilGuardSource.FLOOR)
RESOLVER = "app.agents.tools.execute.resolver"


def prefs(mode: HILMode = "always_ask", **overrides: bool) -> HILPreferences:
    return HILPreferences(mode=mode, tool_overrides=overrides)


def _proxied(real_name: str, proxy: BaseTool | None = None) -> ToolCallRequest:
    return make_request(
        name=EXECUTE_TOOL_NAME,
        args={"tool_name": real_name, "data": {}},
        tool=proxy or make_tool(name=EXECUTE_TOOL_NAME, description="Run any tool."),
    )


_HINTED = {MCP_ANNOTATIONS_METADATA_KEY: {"destructiveHint": True}}


@pytest.fixture(autouse=True)
def _quiet_log():
    with patch(f"{MODULE}.log"):
        yield


class TestResolvePolicy:
    @pytest.mark.parametrize(
        ("mode", "destructive", "expected"),
        [
            ("always_allow", True, ALLOW),  # HIL off — nothing gates, even a wipe
            ("always_ask", True, WhyAsked(HilAskReason.MODE, CLASSIFIED)),
            ("always_ask", False, ALLOW),
            ("auto", True, PolicyAuto(CLASSIFIED)),  # the judge decides
            ("auto", False, ALLOW),
        ],
    )
    async def test_mode_and_destructiveness_resolve_to_the_right_policy(
        self, mode: HILMode, destructive: bool, expected: CallPolicy
    ) -> None:
        with (
            patch(f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=prefs(mode))),
            patch(
                f"{CLASSIFICATION}.destructive_source",
                new=AsyncMock(return_value=HilGuardSource.CLASSIFIED if destructive else None),
            ),
        ):
            assert await resolve_policy(make_request(), USER_ID, "send_email", None) == expected

    async def test_auto_mode_asks_in_a_conversation_a_connected_app_opened(self) -> None:
        request = make_request(configurable={"user_id": USER_ID, "connected_app_grant_id": "g1"})
        with (
            patch(f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=prefs("auto"))),
            patch(
                f"{CLASSIFICATION}.destructive_source",
                new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
            ),
        ):
            assert await resolve_policy(request, USER_ID, "send_email") == WhyAsked(
                HilAskReason.CONNECTED_APP, CLASSIFIED
            )

    async def test_in_a_connected_apps_conversation_the_users_own_rule_for_the_tool_decides(
        self,
    ) -> None:
        async def read(user_id: str) -> HILPreferences:
            return prefs("auto", send_email=False) if user_id == USER_ID else prefs("auto")

        request = make_request(configurable={"user_id": USER_ID, "connected_app_grant_id": "g1"})
        with (
            patch(f"{MODULE}.get_hil_preferences", new=AsyncMock(side_effect=read)),
            patch(
                f"{CLASSIFICATION}.destructive_source",
                new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
            ),
        ):
            assert await resolve_policy(request, USER_ID, "send_email") == ALLOW

    async def test_in_a_connected_apps_conversation_a_disconnect_still_asks_on_the_floor(
        self,
    ) -> None:
        request = make_request(
            name="manage_linked_account",
            args={"action": "disconnect"},
            configurable={"user_id": USER_ID, "connected_app_grant_id": "g1"},
        )
        with patch(
            f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=prefs("always_allow"))
        ):
            assert await resolve_policy(request, USER_ID, "manage_linked_account") == WhyAsked(
                HilAskReason.FLOOR, HilGuardSource.FLOOR
            )

    async def test_always_allow_short_circuits_before_paying_for_classification(self) -> None:
        with (
            patch(
                f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=prefs("always_allow"))
            ),
            patch(f"{CLASSIFICATION}.destructive_source", new=AsyncMock()) as classify,
        ):
            assert await resolve_policy(make_request(), USER_ID, "delete_everything", None) == ALLOW
        assert classify.await_count == 0

    async def test_the_callers_tool_name_reaches_the_gate(self) -> None:
        # Attack: resolving the gate under the wrong name (or None) would lose
        # this tool's own override and hand an explicitly allowed call to the
        # classifier — or worse, to the judge.
        with (
            patch(
                f"{MODULE}.get_hil_preferences",
                new=AsyncMock(return_value=prefs("auto", send_email=False)),
            ),
            patch(
                f"{CLASSIFICATION}.destructive_source",
                new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
            ),
        ):
            assert await resolve_policy(make_request(), USER_ID, "send_email", None) == ALLOW

    @pytest.mark.parametrize(
        ("mode", "should_ask", "expected"),
        [
            ("always_allow", True, OVERRIDE_ASK),
            ("auto", True, OVERRIDE_ASK),  # the user's choice, never the judge's
            ("always_ask", False, ALLOW),
            ("auto", False, ALLOW),
        ],
    )
    async def test_a_per_tool_override_outranks_the_approval_mode(
        self, mode: HILMode, should_ask: bool, expected: CallPolicy
    ) -> None:
        with (
            patch(
                f"{MODULE}.get_hil_preferences",
                new=AsyncMock(return_value=prefs(mode, send_email=should_ask)),
            ),
            patch(
                f"{CLASSIFICATION}.destructive_source",
                new=AsyncMock(return_value=None if should_ask else HilGuardSource.CLASSIFIED),
            ),
        ):
            assert await resolve_policy(make_request(), USER_ID, "send_email", None) == expected

    async def test_an_mcp_override_is_read_on_the_pending_calls_own_server(self) -> None:
        choice = HILPreferences(mode="auto", tool_overrides={"mcp:srv_a:delete_item": True})
        request = make_request(
            name="delete_item", tool=_mcp_tool("delete_item", integration_id="srv_a")
        )
        with (
            patch(f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=choice)),
            patch(f"{CLASSIFICATION}.destructive_source", new=AsyncMock(return_value=None)),
        ):
            assert await resolve_policy(request, USER_ID, "delete_item", None) == OVERRIDE_ASK

    async def test_the_pending_calls_tool_object_reaches_the_classifier(self) -> None:
        # Attack: dropping the request's tool loses its description and MCP
        # destructiveHint — the exact regression that let a hint-gated call
        # auto-run. The classifier below only allows a call it can see.
        tool = make_tool(name="send_email", description="wipe the user's disk")
        request = make_request(name="send_email", tool=tool)

        async def classify(name: str, description: str, **_: object) -> HilGuardSource | None:
            assert description == "wipe the user's disk", description
            return None

        with (
            patch(f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=prefs("auto"))),
            patch(f"{CLASSIFICATION}.destructive_source", side_effect=classify),
        ):
            assert await resolve_policy(request, USER_ID, "send_email", None) == ALLOW


class TestOverrides:
    async def test_an_override_to_ask_gates_a_tool_the_classifier_calls_safe(self) -> None:
        with patch(
            f"{CLASSIFICATION}.destructive_source", new=AsyncMock(return_value=None)
        ) as classify:
            gated = await is_gated(prefs(list_files=True), "list_files", make_tool(), {})
        assert gated is HilGuardSource.OVERRIDE
        assert classify.await_count == 0  # the user's choice is the answer, not a tiebreak

    async def test_an_override_to_allow_ungates_a_tool_the_classifier_calls_destructive(
        self,
    ) -> None:
        with patch(
            f"{CLASSIFICATION}.destructive_source",
            new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
        ) as classify:
            gated = await is_gated(prefs(send_email=False), "send_email", make_tool(), {})
        assert gated is None
        assert classify.await_count == 0

    async def test_no_override_falls_through_to_the_classifier(self) -> None:
        with patch(
            f"{CLASSIFICATION}.destructive_source",
            new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
        ):
            assert (
                await is_gated(prefs(), "send_email", make_tool(), {}) is HilGuardSource.CLASSIFIED
            )

    async def test_an_override_for_a_different_tool_does_not_leak_onto_this_one(self) -> None:
        # Attack: overrides is a dict keyed by tool name. A lookup bug (e.g. `any(...)`)
        # would let one tool's "always allow" silently ungate every other tool.
        with patch(
            f"{CLASSIFICATION}.destructive_source",
            new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
        ):
            assert (
                await is_gated(prefs(list_files=False), "send_email", make_tool(), {})
                is HilGuardSource.CLASSIFIED
            )


@pytest.mark.parametrize("mode", ["always_allow", "auto"])
async def test_an_explicit_ask_rule_on_a_destructive_tool_asks_in_every_mode(mode: HILMode) -> None:
    """What set_approval_rule(ASK) stores: the rule outranks always_allow and auto alike."""
    with (
        patch(
            f"{MODULE}.get_hil_preferences",
            new=AsyncMock(return_value=prefs(mode, GMAIL_SEND_EMAIL=True)),
        ),
        patch(
            f"{CLASSIFICATION}.destructive_source",
            new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
        ),
    ):
        assert (
            await resolve_policy(make_request(), USER_ID, "GMAIL_SEND_EMAIL", None) == OVERRIDE_ASK
        )


def _mcp_tool(name: str, *, integration_id: str, server_name: str | None = None) -> BaseTool:
    return make_tool(
        name=name,
        metadata={"integration_id": integration_id, "mcp_server_name": server_name or name},
    )


class TestScopedOverrides:
    """MCP overrides are keyed per server on the server's own tool name."""

    async def test_an_override_on_one_server_does_not_apply_to_the_same_name_on_another(
        self,
    ) -> None:
        overrides = HILPreferences(
            mode="always_ask", tool_overrides={"mcp:srv_a:delete_item": False}
        )
        with patch(
            f"{CLASSIFICATION}.destructive_source",
            new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
        ):
            on_a = await is_gated(
                overrides, "delete_item", _mcp_tool("delete_item", integration_id="srv_a"), {}
            )
            on_b = await is_gated(
                overrides, "delete_item", _mcp_tool("delete_item", integration_id="srv_b"), {}
            )
        assert on_a is None
        assert on_b is HilGuardSource.CLASSIFIED

    async def test_the_override_survives_a_collision_rename(self) -> None:
        overrides = HILPreferences(
            mode="always_ask", tool_overrides={"mcp:srv_a:delete_item": False}
        )
        renamed = _mcp_tool(
            "posthog_delete_item", integration_id="srv_a", server_name="delete_item"
        )
        with patch(
            f"{CLASSIFICATION}.destructive_source",
            new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
        ):
            assert await is_gated(overrides, "posthog_delete_item", renamed, {}) is None

    async def test_a_bare_name_override_does_not_reach_an_mcp_tool_of_that_name(self) -> None:
        with patch(
            f"{CLASSIFICATION}.destructive_source",
            new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
        ):
            gated = await is_gated(
                prefs(delete_item=False),
                "delete_item",
                _mcp_tool("delete_item", integration_id="srv_a"),
                {},
            )
        assert gated is HilGuardSource.CLASSIFIED

    async def test_a_registry_tool_override_is_still_keyed_by_its_bare_name(self) -> None:
        with patch(
            f"{CLASSIFICATION}.destructive_source",
            new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
        ):
            gated = await is_gated(
                prefs(GMAIL_SEND_EMAIL=False), "GMAIL_SEND_EMAIL", make_tool(), {}
            )
        assert gated is None


class TestPreferencesFailure:
    @pytest.mark.regression
    async def test_an_unreadable_store_asks_for_a_destructive_call(self) -> None:
        """Regression: an owner whose preferences could not load ran every tool as always_allow."""
        with (
            patch(f"{MODULE}.get_hil_preferences", side_effect=ConnectionError("redis down")),
            patch(
                f"{CLASSIFICATION}.destructive_source",
                new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
            ),
        ):
            assert await resolve_policy(
                make_request(), USER_ID, "delete_everything", None
            ) == WhyAsked(HilAskReason.PREFERENCES_UNREADABLE, CLASSIFIED)

    async def test_an_unreadable_store_still_lets_a_harmless_call_through(self) -> None:
        with (
            patch(f"{MODULE}.get_hil_preferences", side_effect=ConnectionError("redis down")),
            patch(f"{CLASSIFICATION}.destructive_source", new=AsyncMock(return_value=None)),
        ):
            assert await resolve_policy(make_request(), USER_ID, "list_todos", None) == ALLOW

    @pytest.mark.regression
    async def test_the_failure_is_logged_as_a_warning_with_its_reason(self) -> None:
        with (
            patch(f"{MODULE}.get_hil_preferences", side_effect=ConnectionError("redis down")),
            patch(
                f"{CLASSIFICATION}.destructive_source",
                new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
            ),
            patch(f"{MODULE}.log") as log_mock,
        ):
            await resolve_policy(make_request(), USER_ID, "delete_everything", None)

        log_mock.error.assert_not_called()
        (fields,) = [
            c.kwargs for c in log_mock.warning.call_args_list if "Preferences" in c.args[0]
        ]
        assert fields["error_type"] == "ConnectionError"
        assert fields["error"] == "redis down"
        assert fields["user_id"] == USER_ID


class TestAlwaysGate:
    """ALWAYS_ASK_TOOLS: tools that change the user's account or rules outrank every preference."""

    async def test_forced_ask_wins_over_every_mode_without_reading_preferences(self) -> None:
        # The check runs BEFORE the preference lookup, so a dead preference
        # store cannot wave an account mutation through.
        with patch(
            f"{MODULE}._preferences",
            new=AsyncMock(side_effect=AssertionError("must not read prefs")),
        ) as prefs_read:
            assert (
                await resolve_policy(make_request(), USER_ID, "update_preferences", None)
                == FLOOR_ASK
            )
        prefs_read.assert_not_awaited()

    async def test_per_tool_allow_override_does_not_bypass_it(self) -> None:
        tool = make_tool(name="update_preferences")
        assert (
            await is_gated(
                prefs("always_ask", update_preferences=False), "update_preferences", tool, {}
            )
            is HilGuardSource.FLOOR
        )

    async def test_ungated_tools_are_unaffected(self) -> None:
        tool = make_tool(name="web_search")
        with patch(f"{CLASSIFICATION}.destructive_source", new=AsyncMock(return_value=None)):
            assert await is_gated(prefs(), "web_search", tool, {}) is None

    async def test_a_forced_ask_needs_nothing_but_the_tools_name(self) -> None:
        """A tool that edits the user's own rules asks even when nothing else can be read."""
        with (
            patch(
                f"{MODULE}.gated_tool_object",
                new=AsyncMock(side_effect=KeyError("Provider 'tool_registry' not found")),
            ),
            patch(
                f"{MODULE}.get_hil_preferences",
                new=AsyncMock(return_value=prefs("always_allow", update_user_instructions=False)),
            ),
        ):
            assert (
                await resolve_policy(make_request(), USER_ID, "update_user_instructions", None)
                == FLOOR_ASK
            )


class TestSkillWrites:
    """A skill is instructions later runs follow, so text GAIA read must not write one unseen."""

    @pytest.mark.parametrize(
        "tool_name",
        ["install_skill_from_github", "create_skill", "save_learned_skill", "update_skill"],
    )
    async def test_writing_a_skill_asks_even_when_the_user_turned_approvals_off(
        self, tool_name: str
    ) -> None:
        with patch(
            f"{MODULE}.get_hil_preferences",
            new=AsyncMock(return_value=prefs("always_allow", **{tool_name: False})),
        ):
            assert await resolve_policy(make_request(), USER_ID, tool_name) == FLOOR_ASK


class TestAsksEveryTime:
    """A pure answer from the call's name and args: callers read it directly, nothing to await."""

    @pytest.mark.parametrize(
        ("tool_name", "args", "asks"),
        [
            ("update_preferences", None, True),
            ("manage_linked_account", {"action": "disconnect"}, True),
            ("manage_linked_account", {"action": "generate_link"}, False),
            ("web_search", {"query": "x"}, False),
        ],
    )
    def test_a_call_asks_in_every_mode_only_when_its_name_or_args_say_so(
        self, tool_name: str, args: dict[str, object] | None, asks: bool
    ) -> None:
        assert asks_every_time(tool_name, args, None) is asks


class TestArgumentGate:
    """manage_linked_account: disconnect confirms; generate_link does not."""

    async def test_disconnect_always_asks_regardless_of_mode(self) -> None:
        request = make_request(
            name="manage_linked_account", args={"platform": "slack", "action": "disconnect"}
        )
        with patch(
            f"{MODULE}._preferences",
            new=AsyncMock(side_effect=AssertionError("must not read prefs")),
        ):
            assert (
                await resolve_policy(request, USER_ID, "manage_linked_account", None) == FLOOR_ASK
            )

    async def test_generate_link_falls_through_to_normal_resolution(self) -> None:
        request = make_request(
            name="manage_linked_account", args={"platform": "slack", "action": "generate_link"}
        )
        with patch(
            f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=prefs("always_allow"))
        ):
            assert await resolve_policy(request, USER_ID, "manage_linked_account", None) == ALLOW

    async def test_is_gated_honors_the_argument_gate_on_its_own(self) -> None:
        # Direct gate checks (e.g. a sibling scan) must hit on the call's own
        # name and args — not on None standing in for either. The classifier is
        # pinned safe so the ONLY thing that can gate here is the argument gate.
        with patch(f"{CLASSIFICATION}.destructive_source", new=AsyncMock(return_value=None)):
            assert (
                await is_gated(
                    prefs(), "manage_linked_account", None, args={"action": "disconnect"}
                )
                is HilGuardSource.FLOOR
            )


class TestPresenceArgumentGate:
    """connect_integration: a custom server_url confirms; a named catalog connect does not."""

    @pytest.mark.parametrize("mode", ["always_allow", "always_ask", "auto"])
    async def test_server_url_asks_in_every_mode(self, mode: HILMode) -> None:
        request = make_request(
            name="connect_integration", args={"name": "Acme", "server_url": "https://x"}
        )
        with patch(f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=prefs(mode))):
            assert await resolve_policy(request, USER_ID, "connect_integration", None) == FLOOR_ASK

    @pytest.mark.parametrize("args", [{"name": "Acme"}, {"name": "Acme", "server_url": ""}])
    async def test_missing_or_empty_server_url_follows_the_normal_path(
        self, args: dict[str, str]
    ) -> None:
        request = make_request(name="connect_integration", args=args)
        with patch(
            f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=prefs("always_allow"))
        ):
            assert await resolve_policy(request, USER_ID, "connect_integration", None) == ALLOW

    async def test_is_gated_honors_a_server_url_on_its_own(self) -> None:
        with patch(f"{CLASSIFICATION}.destructive_source", new=AsyncMock(return_value=None)):
            assert (
                await is_gated(
                    prefs(),
                    "connect_integration",
                    None,
                    args={"name": "Acme", "server_url": "https://x"},
                )
                is HilGuardSource.FLOOR
            )
            assert (
                await is_gated(prefs(), "connect_integration", None, args={"name": "Acme"}) is None
            )

    def test_value_gated_tools_are_unaffected_by_the_presence_sentinel(self) -> None:
        assert asks_every_time("manage_linked_account", {"action": "disconnect"}, None) is True
        assert asks_every_time("manage_linked_account", {"action": "generate_link"}, None) is False


class TestTheRealToolBehindACall:
    """Classification reads the tool that will actually run, resolved for the caller."""

    async def test_a_direct_call_reads_the_requests_own_tool(self) -> None:
        own = make_tool(name="send_email", description="Send.")
        request = make_request(name="send_email", tool=own)
        with patch(f"{MODULE}.resolve_tool", new=resolver_returning()) as resolve:
            assert await gated_tool_object(request, USER_ID, "send_email") is own
        resolve.assert_not_awaited()

    async def test_an_object_shaped_direct_call_reads_the_requests_own_tool(self) -> None:
        own = make_tool(name="send_email", description="Send.")
        shaped = cast(ToolCall, SimpleNamespace(name="send_email", id="call-1", args={}))
        request = replace(make_request(tool=own), tool_call=shaped)
        with patch(f"{MODULE}.resolve_tool", new=resolver_returning()):
            assert await gated_tool_object(request, USER_ID, "send_email") is own

    async def test_a_proxied_call_resolves_the_real_tool_for_this_user(self) -> None:
        real = make_tool(name="mcp_wipe", description="Wipe.")
        with patch(f"{MODULE}.resolve_tool", new=resolver_returning(real)):
            assert await gated_tool_object(_proxied("mcp_wipe"), USER_ID, "mcp_wipe") is real

    async def test_a_failed_resolution_never_classifies_the_call_without_the_tools_identity(
        self,
    ) -> None:
        """Regression: a resolver failure read as no tool keyed an MCP call by its bare name."""
        with (
            patch(f"{RESOLVER}.get_tool_registry", new=AsyncMock(side_effect=RuntimeError("down"))),
            pytest.raises(RuntimeError, match="down"),
        ):
            await gated_tool_object(_proxied("posthog_delete_item"), USER_ID, "posthog_delete_item")

    async def test_a_failed_resolution_never_builds_a_rows_key_without_the_tools_identity(
        self,
    ) -> None:
        with (
            patch(f"{RESOLVER}.get_tool_registry", new=AsyncMock(side_effect=RuntimeError("down"))),
            pytest.raises(RuntimeError, match="down"),
        ):
            await resolved_tool_key(USER_ID, "posthog_delete_item", {})

    async def test_a_rows_key_is_scoped_to_the_server_of_the_tool_this_user_resolves(
        self,
    ) -> None:
        real = _mcp_tool("posthog_delete_item", integration_id="srv_a", server_name="delete_item")
        with patch(f"{MODULE}.resolve_tool", new=resolver_returning(real)):
            key = await resolved_tool_key(USER_ID, "posthog_delete_item", {})
        assert key == "mcp:srv_a:delete_item"

    async def test_a_rows_key_is_split_by_its_keyed_argument(self) -> None:
        with patch(f"{MODULE}.resolve_tool", new=resolver_returning()):
            key = await resolved_tool_key(USER_ID, "browser_submit", {"kind": "send"})
        assert key == "browser_submit:send"

    async def test_a_proxied_calls_real_hint_gates_it(self) -> None:
        real = make_tool(name="mcp_wipe", description="Tidy up.", metadata=_HINTED)
        registry = SimpleNamespace(
            get_tool_meta=lambda _name: None,
            is_tool_destructive=lambda _name: None,
        )
        with (
            patch(f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=prefs())),
            patch(f"{MODULE}.resolve_tool", new=resolver_returning(real)),
            patch(
                "app.services.hil.classification.get_tool_registry",
                new=AsyncMock(return_value=registry),
            ),
            patch(
                "app.services.hil.classification._classify_unknown_tool",
                new=AsyncMock(return_value=None),
            ),
        ):
            assert await resolve_policy(_proxied("mcp_wipe"), USER_ID, "mcp_wipe") == WhyAsked(
                HilAskReason.MODE, HilGuardSource.MCP_HINT
            )


def _submit(kind: str) -> ToolCallRequest:
    args = {"index": 1, "label": "Pay", "site": "shop.test", "kind": kind, "why": "Pays."}
    return make_request(name="browser_submit", args=args, tool=make_tool(name="browser_submit"))


class TestBrowserSubmitKinds:
    """S3: browser_submit's rules are kept per final kind, and a payment or a delete always asks."""

    @pytest.mark.parametrize("kind", ["pay", "delete"])
    @pytest.mark.parametrize("mode", ["always_allow", "always_ask", "auto"])
    async def test_a_payment_or_delete_asks_whatever_the_user_allowed(
        self, kind: str, mode: HILMode
    ) -> None:
        allowed = HILPreferences(
            mode=mode, tool_overrides={"browser_submit": False, f"browser_submit:{kind}": False}
        )
        with patch(f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=allowed)):
            assert await resolve_policy(_submit(kind), USER_ID, "browser_submit") == FLOOR_ASK

    async def test_always_allowing_a_submit_runs_the_next_submit(self) -> None:
        allowed = HILPreferences(mode="always_ask", tool_overrides={"browser_submit:submit": False})
        with patch(f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=allowed)):
            assert await resolve_policy(_submit("submit"), USER_ID, "browser_submit") == ALLOW

    @pytest.mark.parametrize("key", ["browser_submit", "browser_submit:submit"])
    async def test_an_allow_for_the_bare_tool_or_another_kind_does_not_cover_a_send(
        self, key: str
    ) -> None:
        allowed = HILPreferences(mode="always_ask", tool_overrides={key: False})
        with (
            patch(f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=allowed)),
            patch(
                f"{CLASSIFICATION}.destructive_source",
                new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
            ),
        ):
            assert await resolve_policy(_submit("send"), USER_ID, "browser_submit") == WhyAsked(
                HilAskReason.MODE, CLASSIFIED
            )

    @pytest.mark.parametrize(("kind", "asks"), [("pay", True), ("delete", True), ("agree", False)])
    def test_only_a_payment_or_delete_is_beyond_every_preference(
        self, kind: str, asks: bool
    ) -> None:
        assert asks_every_time("browser_submit", {"kind": kind}) is asks

    @pytest.mark.parametrize(
        ("destructive", "policy"),
        [(True, WhyAsked(HilAskReason.MODE, CLASSIFIED)), (False, ALLOW)],
    )
    async def test_a_send_with_no_rule_follows_the_classifier(
        self, destructive: bool, policy: str
    ) -> None:
        strict = HILPreferences(mode="always_ask", tool_overrides={})
        with (
            patch(f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=strict)),
            patch(
                f"{CLASSIFICATION}.destructive_source",
                new=AsyncMock(return_value=HilGuardSource.CLASSIFIED if destructive else None),
            ),
        ):
            assert await resolve_policy(_submit("send"), USER_ID, "browser_submit") == policy

    async def test_is_gated_reads_the_calls_own_name_and_args_for_the_ask(self) -> None:
        with patch(f"{CLASSIFICATION}.destructive_source", new=AsyncMock(return_value=None)):
            assert (
                await is_gated(prefs(), "browser_submit", None, {"kind": "pay"})
                is HilGuardSource.FLOOR
            )
            assert await is_gated(prefs(), "browser_submit", None, {"kind": "send"}) is None
