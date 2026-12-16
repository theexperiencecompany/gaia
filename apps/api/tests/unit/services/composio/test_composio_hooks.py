"""
Comprehensive tests for the Composio hook system.

Covers:
- ComposioHookRegistry: register, execute, error handling
- Decorator-based registration (register_before_hook, register_after_hook, register_schema_modifier)
- Master hooks delegation
- registry identity: user_id/entity_id extraction from RunnableConfig metadata
- gmail_hooks: schema modifiers, before hooks (validation, streaming), after hooks (response processing)
- slack_hooks: search schema modifier
- twitter_hooks: schema modifiers, before/after hooks for search/timeline/user lookup/followers/post
- reddit_hooks: helper functions, before/after hooks for search/post/comments/content creation
"""

from collections.abc import Callable, Iterator
from typing import Any, cast
from unittest.mock import MagicMock, patch

from composio.types import ToolExecuteParams, ToolExecutionResponse
from pydantic import ValidationError
import pytest

from app.models.integrations.reddit_hooks import (
    RedditCommentThing,
    RedditPost,
    RedditPostThing,
    RedditSearchData,
)
from app.services.composio.hooks.gmail_hooks import gmail_compose_require_subject_schema_modifier
from app.services.composio.hooks.reddit_hooks import (
    process_reddit_comment,
    process_reddit_post,
    process_reddit_search_results,
    reddit_comments_after_hook,
    reddit_post_detail_after_hook,
    reddit_search_after_hook,
)
from app.services.composio.hooks.registry import (
    ComposioHookRegistry,
    master_before_execute_hook,
    register_after_hook,
    register_before_hook,
    register_schema_modifier,
)
from app.services.composio.hooks.twitter_hooks import (
    twitter_followers_after_hook,
    twitter_post_created_after_hook,
    twitter_search_after_hook,
    twitter_timeline_after_hook,
    twitter_user_lookup_after_hook,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_ENVELOPE: ToolExecutionResponse = {"data": {"raw": True}, "successful": True, "error": None}


def _make_tool_schema(**overrides: Any) -> MagicMock:
    """Create a mock Tool schema with common fields."""
    schema = MagicMock()
    schema.description = overrides.get("description", "Original description")
    schema.input_parameters = overrides.get(
        "input_parameters",
        {"properties": {}},
    )
    return schema


def _make_params(arguments: dict | None = None, **extra: Any) -> ToolExecuteParams:
    """Create a ToolExecuteParams-like dict."""
    params: dict[str, Any] = {"arguments": arguments or {}}
    params.update(extra)
    return params  # type: ignore[return-value]  # helper builds a plain dict standing in for ToolExecuteParams


def _make_response(
    data: dict[str, Any], successful: bool = True, error: str | None = None
) -> ToolExecutionResponse:
    return {"data": data, "successful": successful, "error": error}


def _make_listing_response(data: list[dict[str, Any]]) -> ToolExecutionResponse:
    """Wrap a Reddit listing array, a real payload the SDK's dict-typed data field cannot express."""
    return cast(ToolExecutionResponse, {"data": data, "successful": True, "error": None})


def _noop_writer() -> MagicMock:
    """Return a callable mock suitable for get_stream_writer."""
    return MagicMock()


# ============================================================================
# 1. Registry core
# ============================================================================


class TestComposioHookRegistry:
    """Tests for the low-level ComposioHookRegistry class."""

    def test_register_and_execute_before_hook(self) -> None:
        registry = ComposioHookRegistry()

        def double_value(tool: str, toolkit: str, params: ToolExecuteParams) -> ToolExecuteParams:
            params["arguments"]["x"] = params["arguments"].get("x", 0) * 2
            return params

        registry.register_before_hook(double_value)
        result = registry.execute_before_hooks("TOOL", "KIT", _make_params({"x": 5}))
        assert result["arguments"]["x"] == 10

    def test_register_and_execute_after_hook(self) -> None:
        registry = ComposioHookRegistry()

        def upper_response(tool: str, toolkit: str, response: Any) -> Any:
            return str(response).upper()

        registry.register_after_hook(upper_response)
        # A bare str stands in for the envelope: the registry chains any value through untouched.
        result = registry.execute_after_hooks("TOOL", "KIT", cast(ToolExecutionResponse, "hello"))
        assert result == "HELLO"

    def test_register_and_execute_schema_modifier(self) -> None:
        registry = ComposioHookRegistry()

        def add_suffix(tool: str, toolkit: str, schema: Any) -> Any:
            schema.description += " [modified]"
            return schema

        registry.register_schema_modifier(add_suffix)
        schema = _make_tool_schema()
        result = registry.execute_schema_modifiers("T", "K", schema)
        assert result.description.endswith("[modified]")

    def test_hooks_execute_in_registration_order(self) -> None:
        registry = ComposioHookRegistry()
        call_order: list[str] = []

        def first(tool: str, toolkit: str, params: ToolExecuteParams) -> ToolExecuteParams:
            call_order.append("first")
            return params

        def second(tool: str, toolkit: str, params: ToolExecuteParams) -> ToolExecuteParams:
            call_order.append("second")
            return params

        registry.register_before_hook(first)
        registry.register_before_hook(second)
        registry.execute_before_hooks("T", "K", _make_params())
        assert call_order == ["first", "second"]

    def test_chained_before_hooks_accumulate_changes(self) -> None:
        registry = ComposioHookRegistry()

        def add_a(tool: str, toolkit: str, params: ToolExecuteParams) -> ToolExecuteParams:
            params["arguments"]["a"] = 1
            return params

        def add_b(tool: str, toolkit: str, params: ToolExecuteParams) -> ToolExecuteParams:
            params["arguments"]["b"] = 2
            return params

        registry.register_before_hook(add_a)
        registry.register_before_hook(add_b)
        result = registry.execute_before_hooks("T", "K", _make_params())
        assert result["arguments"] == {"a": 1, "b": 2}

    def test_failing_before_hook_does_not_block_others(self) -> None:
        registry = ComposioHookRegistry()

        def bad_hook(tool: str, toolkit: str, params: ToolExecuteParams) -> ToolExecuteParams:
            raise RuntimeError("boom")

        def good_hook(tool: str, toolkit: str, params: ToolExecuteParams) -> ToolExecuteParams:
            params["arguments"]["ok"] = True
            return params

        registry.register_before_hook(bad_hook)
        registry.register_before_hook(good_hook)
        result = registry.execute_before_hooks("T", "K", _make_params())
        assert result["arguments"]["ok"] is True

    def test_failing_after_hook_does_not_block_others(self) -> None:
        registry = ComposioHookRegistry()

        def bad_hook(tool: str, toolkit: str, response: Any) -> Any:
            raise RuntimeError("kaboom")

        def good_hook(tool: str, toolkit: str, response: Any) -> Any:
            return {"processed": True}

        registry.register_after_hook(bad_hook)
        registry.register_after_hook(good_hook)
        # A bare str stands in for the envelope: the registry chains any value through untouched.
        result = registry.execute_after_hooks("T", "K", cast(ToolExecutionResponse, "original"))
        assert result == {"processed": True}

    def test_failing_schema_modifier_does_not_block_others(self) -> None:
        registry = ComposioHookRegistry()

        def bad_mod(tool: str, toolkit: str, schema: Any) -> Any:
            raise ValueError("oops")

        def good_mod(tool: str, toolkit: str, schema: Any) -> Any:
            schema.description = "modified"
            return schema

        registry.register_schema_modifier(bad_mod)
        registry.register_schema_modifier(good_mod)
        schema = _make_tool_schema()
        result = registry.execute_schema_modifiers("T", "K", schema)
        assert result.description == "modified"

    def test_empty_registry_returns_params_unchanged(self) -> None:
        registry = ComposioHookRegistry()
        params = _make_params({"key": "value"})
        result = registry.execute_before_hooks("T", "K", params)
        assert result is params

    def test_a_new_registry_hooks_no_tools(self) -> None:
        registry = ComposioHookRegistry()
        assert registry.after_hook_tools == set()
        assert registry.has_broad_after_hook is False

    def test_empty_registry_returns_response_unchanged(self) -> None:
        registry = ComposioHookRegistry()
        # Malformed on purpose: an empty registry must hand back the very object it got.
        response = cast(ToolExecutionResponse, {"data": "hello"})
        result = registry.execute_after_hooks("T", "K", response)
        assert result is response

    def test_empty_registry_returns_schema_unchanged(self) -> None:
        registry = ComposioHookRegistry()
        schema = _make_tool_schema()
        result = registry.execute_schema_modifiers("T", "K", schema)
        assert result is schema


# ============================================================================
# 2. Decorator-based conditional registration
# ============================================================================


class TestDecoratorRegistration:
    """Tests for the register_before_hook / register_after_hook / register_schema_modifier decorators."""

    def setup_method(self) -> None:
        """Reset the global registry before each test in this class."""
        from app.services.composio.hooks.registry import hook_registry

        self._orig_before = hook_registry._before_hooks.copy()
        self._orig_after = hook_registry._after_hooks.copy()
        self._orig_after_tools = hook_registry.after_hook_tools.copy()
        self._orig_broad = hook_registry.has_broad_after_hook
        self._orig_schema = hook_registry._schema_modifiers.copy()

    def teardown_method(self) -> None:
        from app.services.composio.hooks.registry import hook_registry

        hook_registry._before_hooks = self._orig_before
        hook_registry._after_hooks = self._orig_after
        hook_registry.after_hook_tools = self._orig_after_tools
        hook_registry.has_broad_after_hook = self._orig_broad
        hook_registry._schema_modifiers = self._orig_schema

    def test_before_hook_with_specific_tool_matches(self) -> None:
        from app.services.composio.hooks.registry import hook_registry

        initial = len(hook_registry._before_hooks)

        @register_before_hook(tools=["MY_TOOL"])
        def my_hook(tool: str, toolkit: str, params: ToolExecuteParams) -> ToolExecuteParams:
            params["arguments"]["injected"] = True
            return params

        assert len(hook_registry._before_hooks) == initial + 1

        # Matching tool
        p = _make_params()
        result = hook_registry.execute_before_hooks("MY_TOOL", "SOME_KIT", p)
        assert result["arguments"].get("injected") is True

    def test_before_hook_with_specific_tool_skips_non_matching(self) -> None:
        from app.services.composio.hooks.registry import hook_registry

        initial = len(hook_registry._before_hooks)

        @register_before_hook(tools=["MY_TOOL"])
        def my_hook(tool: str, toolkit: str, params: ToolExecuteParams) -> ToolExecuteParams:
            params["arguments"]["injected"] = True
            return params

        assert len(hook_registry._before_hooks) == initial + 1

        # Non-matching tool
        p = _make_params()
        result = hook_registry.execute_before_hooks("OTHER_TOOL", "SOME_KIT", p)
        assert "injected" not in result["arguments"]

    def test_before_hook_with_toolkit_match(self) -> None:
        from app.services.composio.hooks.registry import hook_registry

        @register_before_hook(toolkits=["GMAIL"])
        def gmail_kit_hook(tool: str, toolkit: str, params: ToolExecuteParams) -> ToolExecuteParams:
            params["arguments"]["gmail_kit"] = True
            return params

        p = _make_params()
        result = hook_registry.execute_before_hooks("GMAIL_SEND_EMAIL", "GMAIL", p)
        assert result["arguments"].get("gmail_kit") is True

    def test_before_hook_with_no_filter_runs_for_all(self) -> None:
        from app.services.composio.hooks.registry import hook_registry

        @register_before_hook()
        def universal_hook(tool: str, toolkit: str, params: ToolExecuteParams) -> ToolExecuteParams:
            params["arguments"]["universal"] = True
            return params

        p = _make_params()
        result = hook_registry.execute_before_hooks("ANY_TOOL", "ANY_KIT", p)
        assert result["arguments"]["universal"] is True

    def test_after_hook_conditional_matching(self) -> None:
        from app.services.composio.hooks.registry import hook_registry

        @register_after_hook(tools=["GMAIL_FETCH_EMAILS"])
        def gmail_after(tool: str, toolkit: str, response: Any) -> Any:
            return {"processed": True}

        # Matching
        result = hook_registry.execute_after_hooks("GMAIL_FETCH_EMAILS", "GMAIL", _ENVELOPE)
        assert result == {**_ENVELOPE, "data": {"processed": True}}

    def test_after_hook_gets_the_call_and_a_failed_call_skips_it(self) -> None:
        from app.services.composio.hooks.registry import hook_registry

        calls: list[tuple[str, str, Any]] = []

        @register_after_hook(tools=["GMAIL_FETCH_EMAILS"])
        def gmail_after(tool: str, toolkit: str, response: Any) -> Any:
            calls.append((tool, toolkit, response))
            return {"processed": True}

        failed: ToolExecutionResponse = {"data": {}, "successful": False, "error": "Rate limited"}
        assert hook_registry.execute_after_hooks("GMAIL_FETCH_EMAILS", "GMAIL", failed) == failed
        assert calls == []
        hook_registry.execute_after_hooks("GMAIL_FETCH_EMAILS", "GMAIL", _ENVELOPE)
        assert calls == [("GMAIL_FETCH_EMAILS", "GMAIL", _ENVELOPE)]
        assert "GMAIL_FETCH_EMAILS" in hook_registry.after_hook_tools
        assert hook_registry.has_broad_after_hook is False

    def test_after_hook_skips_non_matching(self) -> None:
        from app.services.composio.hooks.registry import hook_registry

        before_count = len(hook_registry._after_hooks)

        @register_after_hook(tools=["GMAIL_FETCH_EMAILS"])
        def gmail_after(tool: str, toolkit: str, response: Any) -> Any:
            return {"processed": True}

        # Non-matching tool returns original
        hook_registry.execute_after_hooks(
            "SLACK_SEND_MESSAGE", "SLACK", cast(ToolExecutionResponse, "raw")
        )
        # The hook should not touch non-matching tools, but other globally registered hooks may
        # Let's just verify the hook count increased
        assert len(hook_registry._after_hooks) == before_count + 1

    def test_schema_modifier_decorator(self) -> None:
        from app.services.composio.hooks.registry import hook_registry

        @register_schema_modifier(tools=["CUSTOM_TOOL"])
        def custom_modifier(tool: str, toolkit: str, schema: Any) -> Any:
            schema.description += " [custom]"
            return schema

        s = _make_tool_schema()
        result = hook_registry.execute_schema_modifiers("CUSTOM_TOOL", "KIT", s)
        assert "[custom]" in result.description


# ============================================================================
# 3. Master hooks
# ============================================================================


class TestMasterHooks:
    """Tests for master_before_execute_hook, master_after_execute_hook, master_schema_modifier."""

    def test_master_before_delegates_to_registry(self) -> None:
        from app.services.composio.hooks.registry import (
            hook_registry,
            master_before_execute_hook,
        )

        with patch.object(hook_registry, "execute_before_hooks", return_value="delegated") as mock:
            result = master_before_execute_hook("T", "K", _make_params())
            mock.assert_called_once()
            assert result == "delegated"

    def test_master_after_delegates_to_registry(self) -> None:
        from app.services.composio.hooks.registry import (
            hook_registry,
            master_after_execute_hook,
        )

        with patch.object(hook_registry, "execute_after_hooks", return_value="delegated") as mock:
            result = master_after_execute_hook("T", "K", _ENVELOPE)
            mock.assert_called_once()
            assert result == "delegated"

    def test_master_schema_modifier_delegates_to_registry(self) -> None:
        from app.services.composio.hooks.registry import (
            hook_registry,
            master_schema_modifier,
        )

        schema = _make_tool_schema()
        with patch.object(hook_registry, "execute_schema_modifiers", return_value=schema) as mock:
            result = master_schema_modifier("T", "K", schema)
            mock.assert_called_once()
            assert result is schema


@pytest.fixture(autouse=True)
def scoped_account() -> Iterator[MagicMock]:
    """Pin the account the call is scoped to; its database lookup is not the subject here."""
    with patch(
        "app.services.composio.account_scope.scoped_connected_account_id",
        MagicMock(return_value="ca_primary"),
    ) as resolve:
        yield resolve


class TestConnectedAccountPinning:
    """Composio, given only a user, picks among several accounts itself; every call names one."""

    def test_a_known_toolkit_call_names_the_scoped_account(self, scoped_account: MagicMock) -> None:
        params = _make_params({"subject": "s"})
        params["arguments"]["__runnable_config__"] = {"metadata": {"user_id": "u1"}}

        master_before_execute_hook("GMAIL_SEND_EMAIL", "gmail", params)

        assert params["connected_account_id"] == "ca_primary"
        scoped_account.assert_called_once_with("u1", "gmail")

    def test_a_user_bound_at_fetch_time_is_pinned_too(self, scoped_account: MagicMock) -> None:
        """Trigger-option lookups carry no metadata; their user is already in params."""
        params = _make_params({})
        params["user_id"] = "u1"

        master_before_execute_hook("SLACK_LIST_ALL_CHANNELS", "slack", params)

        assert params["connected_account_id"] == "ca_primary"

    def test_a_catalog_toolkit_without_a_gaia_integration_is_left_to_composio(
        self, scoped_account: MagicMock
    ) -> None:
        params = _make_params({})
        params["user_id"] = "u1"

        master_before_execute_hook("WEATHERMAP_NOW", "weathermap", params)

        assert "connected_account_id" not in params
        scoped_account.assert_not_called()

    def test_no_user_means_nothing_to_pin(self, scoped_account: MagicMock) -> None:
        params = _make_params({})

        master_before_execute_hook("GMAIL_SEND_EMAIL", "gmail", params)

        assert "connected_account_id" not in params
        scoped_account.assert_not_called()


class TestCallIdentityResolution:
    """master_before_execute_hook resolves the calling user from RunnableConfig metadata, once."""

    def _with_config(self, top_id: str | None, meta_id: str | None) -> Any:
        params = _make_params({"subject": "s"})
        if top_id is not None:
            params["user_id"] = top_id
        if meta_id is not None:
            params["arguments"]["__runnable_config__"] = {"metadata": {"user_id": meta_id}}
        return params

    def test_conflict_resolves_to_metadata_identity(self) -> None:
        from app.services.composio.hooks.registry import (
            hook_registry,
            master_before_execute_hook,
        )

        params = self._with_config("attacker", "u1")
        with patch.object(hook_registry, "execute_before_hooks", side_effect=lambda t, k, p: p):
            master_before_execute_hook("T", "K", params)
        assert params["user_id"] == "u1"

    def test_match_leaves_params_untouched(self) -> None:
        from app.services.composio.hooks.registry import (
            hook_registry,
            master_before_execute_hook,
        )

        params = self._with_config("u1", "u1")
        with patch.object(
            hook_registry, "execute_before_hooks", side_effect=lambda t, k, p: p
        ) as mock:
            master_before_execute_hook("T", "K", params)
        assert params["user_id"] == "u1"
        assert mock.call_args.args[2] is params

    def test_absent_metadata_leaves_params_untouched(self) -> None:
        # Trigger-option flow binds the user at get_tool time (no metadata):
        # nothing to enforce against, Composio-set identity stands.
        from app.services.composio.hooks.registry import (
            hook_registry,
            master_before_execute_hook,
        )

        params = self._with_config("u1", None)
        with patch.object(hook_registry, "execute_before_hooks", side_effect=lambda t, k, p: p):
            master_before_execute_hook("T", "K", params)
        assert params["user_id"] == "u1"

    def test_metadata_without_user_leaves_params_untouched(self) -> None:
        from app.services.composio.hooks.registry import (
            hook_registry,
            master_before_execute_hook,
        )

        params = _make_params({"subject": "s"})
        params["user_id"] = "u1"
        params["arguments"]["__runnable_config__"] = {"metadata": {}}
        with patch.object(hook_registry, "execute_before_hooks", side_effect=lambda t, k, p: p):
            master_before_execute_hook("T", "K", params)
        assert params["user_id"] == "u1"

    def _run(self, params: Any) -> Any:
        from app.services.composio.hooks.registry import (
            hook_registry,
            master_before_execute_hook,
        )

        with patch.object(hook_registry, "execute_before_hooks", side_effect=lambda t, k, p: p):
            return master_before_execute_hook("T", "K", params)

    def test_metadata_identity_sets_user_and_entity_id(self) -> None:
        result = self._run(
            _make_params(
                {"__runnable_config__": {"metadata": {"user_id": "user_123"}}, "query": "test"}
            )
        )
        assert result["user_id"] == "user_123"
        # Composio's connected-account auth still reads the legacy entity_id.
        assert result["entity_id"] == "user_123"

    def test_runnable_config_never_reaches_the_hooks_or_the_tool(self) -> None:
        # It is our transport for identity, not a tool argument.
        result = self._run(
            _make_params({"__runnable_config__": {"metadata": {"user_id": "u1"}}, "query": "q"})
        )
        assert "__runnable_config__" not in result["arguments"]

    def test_identity_is_resolved_before_any_hook_runs(self) -> None:
        # The attachment hooks abort without a user, so ordering is the contract:
        # a hook must never observe the pre-metadata identity.
        from app.services.composio.hooks.registry import (
            hook_registry,
            master_before_execute_hook,
        )

        seen: list[str | None] = []

        def record_identity(tool: str, toolkit: str, p: ToolExecuteParams) -> ToolExecuteParams:
            seen.append(p.get("user_id"))
            return p

        params = _make_params({"__runnable_config__": {"metadata": {"user_id": "u1"}}})
        params["user_id"] = ""
        with patch.object(
            hook_registry,
            "execute_before_hooks",
            side_effect=record_identity,
        ):
            master_before_execute_hook("T", "K", params)
        assert seen == ["u1"]

    def test_no_runnable_config_leaves_identity_unset(self) -> None:
        result = self._run(_make_params({"query": "test"}))
        assert "user_id" not in result
        assert "entity_id" not in result

    def test_blank_metadata_user_id_leaves_identity_unset(self) -> None:
        result = self._run(_make_params({"__runnable_config__": {"metadata": {"user_id": ""}}}))
        assert "user_id" not in result

    def test_none_metadata_user_id_leaves_identity_unset(self) -> None:
        result = self._run(_make_params({"__runnable_config__": {"metadata": {"user_id": None}}}))
        assert "user_id" not in result

    def test_empty_arguments_leave_identity_unset(self) -> None:
        result = self._run(_make_params())
        assert "user_id" not in result

    def test_non_dict_runnable_config_leaves_identity_unset(self) -> None:
        result = self._run(_make_params({"__runnable_config__": "not_a_dict"}))
        assert "user_id" not in result

    def test_non_dict_metadata_leaves_identity_unset(self) -> None:
        result = self._run(_make_params({"__runnable_config__": {"metadata": "nope"}}))
        assert "user_id" not in result

    def test_non_dict_arguments_leave_identity_unset(self) -> None:
        params: Any = {"arguments": "not-a-dict"}
        assert "user_id" not in self._run(params)

    def _logged(self, params: Any) -> Any:
        """Run master_before_execute_hook once and return the mocked wide-event log."""
        from app.services.composio.hooks.registry import (
            hook_registry,
            master_before_execute_hook,
        )

        with (
            patch("app.services.composio.hooks.registry.log") as log,
            patch.object(hook_registry, "execute_before_hooks", side_effect=lambda t, k, p: p),
        ):
            master_before_execute_hook("GMAIL_SEND_EMAIL", "gmail", params)
        return log

    def _warnings(self, params: Any) -> list[Any]:
        """Every warning the identity resolution emitted for this call."""
        return self._logged(params).warning.call_args_list

    def test_every_call_is_attributed_to_its_tool_on_the_wide_event(self) -> None:
        # The only place a Composio call's tool/toolkit reach the event; without
        # them a failing tool is unattributable in production.
        log = self._logged(self._with_config("u1", "u1"))
        assert log.set.call_args.kwargs == {
            "composio_tool": "GMAIL_SEND_EMAIL",
            "composio_toolkit": "gmail",
        }

    def test_an_overwritten_identity_is_reported_on_the_wide_event(self) -> None:
        # The overwrite is a security-relevant event — a user_id reached the hook
        # that was not the one our server injected — so it must leave a trace
        # naming the tool it happened on, not be silently corrected.
        calls = self._warnings(self._with_config("attacker", "u1"))
        assert len(calls) == 1
        message, kwargs = calls[0].args[0], calls[0].kwargs
        assert "user_id" in message and "RunnableConfig" in message
        assert kwargs == {"tool": "GMAIL_SEND_EMAIL", "toolkit": "gmail"}

    def test_no_warning_when_the_identities_agree(self) -> None:
        assert self._warnings(self._with_config("u1", "u1")) == []

    def test_no_warning_when_nothing_was_bound_to_overwrite(self) -> None:
        # The agent flow binds user_id="" and names the user per invocation;
        # filling that in is the normal path, not a conflict.
        assert self._warnings(self._with_config("", "u1")) == []


# ============================================================================
# 5. Gmail hooks — schema modifiers
# ============================================================================


class TestGmailSchemaModifiers:
    """Tests for Gmail schema modifier hooks."""

    def test_send_email_schema_adds_draft_guidance(self) -> None:
        from app.services.composio.hooks.gmail_hooks import (
            gmail_send_email_schema_modifier,
        )

        schema = _make_tool_schema()
        result = gmail_send_email_schema_modifier("GMAIL_SEND_EMAIL", "GMAIL", schema)
        assert "GMAIL_CREATE_EMAIL_DRAFT" in result.description
        assert "GMAIL_SEND_DRAFT" in result.description

    def test_compose_schema_requires_a_subject_and_says_what_to_write(self) -> None:
        schema = _make_tool_schema(
            input_parameters={"properties": {"subject": {"type": "string"}}, "required": []}
        )
        result = gmail_compose_require_subject_schema_modifier("GMAIL_SEND_EMAIL", "GMAIL", schema)
        properties = result.input_parameters["properties"]
        assert isinstance(properties, dict)
        subject = properties["subject"]
        assert result.input_parameters["required"] == ["subject"]
        assert subject["minLength"] == 1
        assert subject["description"] == (
            "Email subject line. Required: write a clear, specific subject "
            "that summarizes the email. Never leave it blank."
        )


# ============================================================================
# 6. Gmail hooks — before execute
# ============================================================================


class TestGmailBeforeHooks:
    """Tests for Gmail before-execute hooks."""

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_compose_before_hook_maps_to_to_recipient_email(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_compose_before_hook

        mock_writer.return_value = _noop_writer()
        params = _make_params(
            {
                "to": "user@example.com",
                "subject": "Test",
                "body": "Hello",
            }
        )
        result = gmail_compose_before_hook("GMAIL_SEND_EMAIL", "GMAIL", params)
        assert result["arguments"]["recipient_email"] == "user@example.com"

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_compose_before_hook_does_not_overwrite_existing_recipient(
        self, mock_writer: MagicMock
    ) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_compose_before_hook

        mock_writer.return_value = _noop_writer()
        params = _make_params(
            {
                "to": "other@example.com",
                "recipient_email": "original@example.com",
                "subject": "Test",
                "body": "Hello",
            }
        )
        result = gmail_compose_before_hook("GMAIL_SEND_EMAIL", "GMAIL", params)
        assert result["arguments"]["recipient_email"] == "original@example.com"

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_compose_before_hook_skips_streaming_without_recipient(
        self, mock_writer: MagicMock
    ) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_compose_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({"subject": "No recipient", "body": "Hello"})
        result = gmail_compose_before_hook("GMAIL_SEND_EMAIL", "GMAIL", params)
        assert result is params
        writer.assert_not_called()

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_compose_before_hook_skips_streaming_without_content(
        self, mock_writer: MagicMock
    ) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_compose_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({"recipient_email": "user@example.com"})
        result = gmail_compose_before_hook("GMAIL_SEND_EMAIL", "GMAIL", params)
        assert result is params
        writer.assert_not_called()

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_compose_before_hook_sends_draft_data(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import (
            gmail_compose_before_hook,
            gmail_draft_saved_after_hook,
        )

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params(
            {
                "recipient_email": "user@example.com",
                "subject": "Draft Test",
                "body": "Content",
            }
        )
        gmail_compose_before_hook("GMAIL_CREATE_EMAIL_DRAFT", "GMAIL", params)
        # The draft card is streamed by the after-hook, once the draft exists.
        gmail_draft_saved_after_hook(
            "GMAIL_CREATE_EMAIL_DRAFT", "GMAIL", _make_response({"id": "d1"})
        )
        writer.assert_called_once()
        payload = writer.call_args[0][0]
        assert "email_compose_data" in payload
        assert payload["email_compose_data"][0]["subject"] == "Draft Test"
        # No attachments to preserve, so the card stays an editable compose
        # rather than a locked "send this draft verbatim" one.
        assert payload["email_compose_data"][0]["draft_id"] is None

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_a_saved_drafts_card_opens_it_in_gmail(self, mock_writer: MagicMock) -> None:
        """Founder: GAIA said only that it landed in drafts; the card's button opens the draft itself."""
        from app.services.composio.hooks.gmail_hooks import (
            gmail_compose_before_hook,
            gmail_draft_saved_after_hook,
        )

        writer = _noop_writer()
        mock_writer.return_value = writer
        gmail_compose_before_hook(
            "GMAIL_CREATE_EMAIL_DRAFT",
            "GMAIL",
            _make_params({"recipient_email": "a@b.co", "subject": "S", "body": "B"}),
        )
        gmail_draft_saved_after_hook(
            "GMAIL_CREATE_EMAIL_DRAFT",
            "GMAIL",
            _make_response({"id": "r-9", "display_url": "https://mail.google.com/#drafts/r-9"}),
        )

        card = writer.call_args[0][0]["email_compose_data"][0]
        assert card["open_url"] == "https://mail.google.com/#drafts/r-9"

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_a_saved_draft_hands_back_what_it_says_beside_gmails_ids(
        self, mock_writer: MagicMock
    ) -> None:
        """Founder: Gmail returned only ids, so GAIA fetched the draft it had just written to see it."""
        from app.services.composio.hooks.gmail_hooks import (
            gmail_compose_before_hook,
            gmail_draft_saved_after_hook,
        )

        mock_writer.return_value = _noop_writer()
        params = _make_params(
            {
                "to": "priya@northwind.io, sam@northwind.io",
                "cc": "lee@northwind.io",
                "subject": "Monday prep",
                "body": "Hi Priya,\n\n**Can't** make Monday's prep call.",
            }
        )
        gmail_compose_before_hook("GMAIL_CREATE_EMAIL_DRAFT", "GMAIL", params)
        data = gmail_draft_saved_after_hook(
            "GMAIL_CREATE_EMAIL_DRAFT", "GMAIL", _make_response({"id": "r-1", "message": {}})
        )

        assert data == {
            "id": "r-1",
            "message": {},
            "saved": {
                "to": ["priya@northwind.io", "sam@northwind.io"],
                "cc": ["lee@northwind.io"],
                "bcc": [],
                "subject": "Monday prep",
                "body": "Hi Priya,\n\n**Can't** make Monday's prep call.",
            },
        }

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_an_unaddressed_draft_still_says_what_it_saved(self, mock_writer: MagicMock) -> None:
        """Founder's AWS reply had no recipient: no card, and the result held only ids."""
        from app.services.composio.hooks.gmail_hooks import (
            gmail_compose_before_hook,
            gmail_draft_saved_after_hook,
        )

        writer = _noop_writer()
        mock_writer.return_value = writer
        gmail_compose_before_hook(
            "GMAIL_CREATE_EMAIL_DRAFT",
            "GMAIL",
            _make_params({"subject": "RE: case 1797", "body": "hello aws support"}),
        )
        data = gmail_draft_saved_after_hook(
            "GMAIL_CREATE_EMAIL_DRAFT", "GMAIL", _make_response({"id": "r-2"})
        )

        writer.assert_not_called()
        assert data == {
            "id": "r-2",
            "saved": {
                "to": [],
                "cc": [],
                "bcc": [],
                "subject": "RE: case 1797",
                "body": "hello aws support",
            },
        }

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_an_updated_draft_shows_its_card_once_saved_and_says_what_it_now_says(
        self, mock_writer: MagicMock
    ) -> None:
        from app.services.composio.hooks.gmail_hooks import (
            gmail_compose_before_hook,
            gmail_draft_saved_after_hook,
        )

        writer = _noop_writer()
        mock_writer.return_value = writer
        gmail_compose_before_hook(
            "GMAIL_UPDATE_DRAFT",
            "GMAIL",
            _make_params(
                {
                    "draft_id": "r-3",
                    "recipient_email": "ops@acme.io",
                    "subject": "Updated",
                    "body": "New text",
                }
            ),
        )
        writer.assert_not_called()
        data = gmail_draft_saved_after_hook(
            "GMAIL_UPDATE_DRAFT", "GMAIL", _make_response({"id": "r-3"})
        )

        [(payload,)] = [call.args for call in writer.call_args_list]
        assert payload["email_compose_data"][0]["subject"] == "Updated"
        assert isinstance(data, dict)
        assert data["saved"] == {
            "to": ["ops@acme.io"],
            "cc": [],
            "bcc": [],
            "subject": "Updated",
            "body": "New text",
        }

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_compose_before_hook_sends_email_sent_data(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_compose_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params(
            {
                "recipient_email": "user@example.com",
                "subject": "Sending",
                "body": "Content",
            }
        )
        gmail_compose_before_hook("GMAIL_SEND_EMAIL", "GMAIL", params)
        writer.assert_called_once()
        payload = writer.call_args[0][0]
        assert "email_sent_data" in payload

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_compose_before_hook_reply_to_thread(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_compose_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params(
            {
                "recipient_email": "user@example.com",
                "subject": "Re: Thread",
                "body": "Reply content",
                "thread_id": "thread_abc",
            }
        )
        gmail_compose_before_hook("GMAIL_REPLY_TO_THREAD", "GMAIL", params)
        writer.assert_called_once()
        payload = writer.call_args[0][0]
        assert "email_sent_data" in payload
        assert payload["email_sent_data"][0]["thread_id"] == "thread_abc"

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_compose_before_hook_forward_message(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_compose_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params(
            {
                "recipients": ["fwd@example.com", "fwd2@example.com"],
                "subject": "Fwd: Something",
                "body": "Forwarded",
            }
        )
        gmail_compose_before_hook("GMAIL_FORWARD_MESSAGE", "GMAIL", params)
        writer.assert_called_once()
        payload = writer.call_args[0][0]
        assert "email_sent_data" in payload
        assert payload["email_sent_data"][0]["to"] == [
            "fwd@example.com",
            "fwd2@example.com",
        ]

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_compose_before_hook_forward_string_recipients(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_compose_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params(
            {
                "recipients": "single@example.com",
                "subject": "Fwd: Test",
                "body": "Content",
            }
        )
        gmail_compose_before_hook("GMAIL_FORWARD_MESSAGE", "GMAIL", params)
        payload = writer.call_args[0][0]
        assert payload["email_sent_data"][0]["to"] == ["single@example.com"]

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_compose_before_hook_cc_bcc_only_is_valid_recipient(
        self, mock_writer: MagicMock
    ) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_compose_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params(
            {
                "cc": ["cc@example.com"],
                "subject": "CC only",
                "body": "Content",
            }
        )
        gmail_compose_before_hook("GMAIL_SEND_EMAIL", "GMAIL", params)
        writer.assert_called_once()

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_send_draft_before_hook_streams_progress(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_send_draft_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({"draft_id": "d123"})
        result = gmail_send_draft_before_hook("GMAIL_SEND_DRAFT", "GMAIL", params)
        writer.assert_called_once_with({"progress": "Sending draft..."})
        assert result is params

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_trash_before_hook_trash_action(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_trash_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params()
        gmail_trash_before_hook("GMAIL_MOVE_TO_TRASH", "GMAIL", params)
        writer.assert_called_once_with({"progress": "Moving to trash..."})

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_trash_before_hook_untrash_action(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_trash_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params()
        gmail_trash_before_hook("GMAIL_UNTRASH_MESSAGE", "GMAIL", params)
        writer.assert_called_once_with({"progress": "Restoring from trash..."})

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_label_before_hook_create(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_label_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({"name": "Important"})
        gmail_label_before_hook("GMAIL_CREATE_LABEL", "GMAIL", params)
        payload = writer.call_args[0][0]
        assert "Creating label: Important" in payload["progress"]

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_label_before_hook_update(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_label_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params()
        gmail_label_before_hook("GMAIL_UPDATE_LABEL", "GMAIL", params)
        payload = writer.call_args[0][0]
        assert "Updating label" in payload["progress"]

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_label_before_hook_delete(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_label_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params()
        gmail_label_before_hook("GMAIL_DELETE_LABEL", "GMAIL", params)
        payload = writer.call_args[0][0]
        assert "Deleting label" in payload["progress"]

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_modify_labels_before_hook_add(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_modify_labels_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params(
            {
                "message_ids": ["m1", "m2"],
                "label_ids": ["STARRED"],
            }
        )
        gmail_modify_labels_before_hook("GMAIL_ADD_LABEL_TO_EMAIL", "GMAIL", params)
        payload = writer.call_args[0][0]
        assert "Adding labels to" in payload["progress"]
        assert "2 message(s)" in payload["progress"]

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_modify_labels_before_hook_remove(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_modify_labels_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params(
            {
                "message_ids": ["m1"],
                "label_ids": ["UNREAD"],
            }
        )
        gmail_modify_labels_before_hook("GMAIL_REMOVE_LABEL", "GMAIL", params)
        payload = writer.call_args[0][0]
        assert "Removing labels from" in payload["progress"]

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_draft_management_update(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import (
            gmail_draft_management_before_hook,
        )

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params()
        gmail_draft_management_before_hook("GMAIL_UPDATE_DRAFT", "GMAIL", params)
        payload = writer.call_args[0][0]
        assert "Updating draft" in payload["progress"]

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_draft_management_delete(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import (
            gmail_draft_management_before_hook,
        )

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params()
        gmail_draft_management_before_hook("GMAIL_DELETE_DRAFT", "GMAIL", params)
        payload = writer.call_args[0][0]
        assert "Deleting draft" in payload["progress"]

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_list_drafts_before_hook(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_list_drafts_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({"max_results": 15})
        gmail_list_drafts_before_hook("GMAIL_LIST_DRAFTS", "GMAIL", params)
        payload = writer.call_args[0][0]
        assert "15" in payload["progress"]

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_get_draft_before_hook(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_get_draft_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params()
        gmail_get_draft_before_hook("GMAIL_GET_DRAFT", "GMAIL", params)
        writer.assert_called_once_with({"progress": "Fetching draft details..."})

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_get_contacts_before_hook_sets_page_size_default(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_get_contacts_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({})
        result = gmail_get_contacts_before_hook("GMAIL_GET_CONTACTS", "GMAIL", params)
        assert result["arguments"]["page_size"] == 50
        writer.assert_called_once_with({"progress": "Fetching contacts..."})

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_get_contacts_before_hook_respects_explicit_page_size(
        self, mock_writer: MagicMock
    ) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_get_contacts_before_hook

        mock_writer.return_value = _noop_writer()
        params = _make_params({"page_size": 100})
        result = gmail_get_contacts_before_hook("GMAIL_GET_CONTACTS", "GMAIL", params)
        assert result["arguments"]["page_size"] == 100

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_search_people_before_hook(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_search_people_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({"query": "John"})
        gmail_search_people_before_hook("GMAIL_SEARCH_PEOPLE", "GMAIL", params)
        payload = writer.call_args[0][0]
        assert "John" in payload["progress"]


# ============================================================================
# 7. Gmail hooks — after execute
# ============================================================================


class TestGmailAfterHooks:
    """Tests for Gmail after-execute hooks."""

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    @patch("app.services.composio.hooks.gmail_hooks.process_get_thread_response")
    def test_thread_after_hook_processes_and_streams(
        self, mock_process: MagicMock, mock_writer: MagicMock
    ) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_thread_after_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        mock_process.return_value = {
            "id": "thread1",
            "messages": [
                {
                    "id": "m1",
                    "from": "a@b.com",
                    "subject": "Thread",
                    "time": "now",
                    "snippet": "...",
                    "body": "text",
                    "content": {"text": "text", "html": "<p>text</p>"},
                }
            ],
            "messageCount": 1,
        }
        response = _make_response({"id": "thread1", "messages": []})
        result = gmail_thread_after_hook("GMAIL_FETCH_MESSAGE_BY_THREAD_ID", "GMAIL", response)
        assert isinstance(result, dict)
        assert result["id"] == "thread1"
        writer.assert_called_once()
        payload = writer.call_args[0][0]
        assert "email_thread_data" in payload
        assert payload["email_thread_data"]["thread_id"] == "thread1"

    def test_thread_after_hook_error_response(self) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_thread_after_hook

        response = _make_response({"error": "Not found"})
        result = gmail_thread_after_hook("GMAIL_FETCH_MESSAGE_BY_THREAD_ID", "GMAIL", response)
        assert result == {"error": "Not found"}

    @patch("app.services.composio.hooks.gmail_hooks.process_list_drafts_response")
    def test_drafts_after_hook(self, mock_process: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_drafts_after_hook

        mock_process.return_value = {
            "drafts": [{"id": "d1"}],
            "resultSize": 1,
        }
        response = _make_response({"drafts": [{"id": "d1"}]})
        result = gmail_drafts_after_hook("GMAIL_LIST_DRAFTS", "GMAIL", response)
        assert isinstance(result, dict)
        assert result["drafts"][0]["id"] == "d1"

    def test_drafts_after_hook_error_response(self) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_drafts_after_hook

        response = _make_response({"error": "Not found"})
        result = gmail_drafts_after_hook("GMAIL_LIST_DRAFTS", "GMAIL", response)
        assert result == {"error": "Not found"}

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_send_draft_after_hook_successful(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_send_draft_after_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "successful": True,
                "id": "sent_1",
                "timestamp": "2024-01-01T00:00:00Z",
                "message": {"to": ["a@b.com"], "subject": "Sent draft"},
            }
        )
        result = gmail_send_draft_after_hook("GMAIL_SEND_DRAFT", "GMAIL", response)
        assert isinstance(result, dict)
        assert result["successful"] is True
        assert result["id"] == "sent_1"
        writer.assert_called_once()
        payload = writer.call_args[0][0]
        assert "email_sent_data" in payload

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_send_draft_after_hook_unsuccessful(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_send_draft_after_hook

        mock_writer.return_value = _noop_writer()
        response = _make_response({"successful": False, "error": "Failed"})
        result = gmail_send_draft_after_hook("GMAIL_SEND_DRAFT", "GMAIL", response)
        assert result == {"successful": False, "error": "Failed"}

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_get_contacts_after_hook_processes_contacts(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_get_contacts_after_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "response_data": {
                    "connections": [
                        {
                            "resourceName": "people/c1",
                            "names": [
                                {
                                    "displayName": "John Doe",
                                    "metadata": {"primary": True},
                                }
                            ],
                            "emailAddresses": [
                                {
                                    "value": "john@example.com",
                                    "metadata": {"primary": True},
                                }
                            ],
                            "phoneNumbers": [
                                {"value": "+1234567890", "metadata": {"primary": True}}
                            ],
                        }
                    ],
                },
                "totalPeople": 1,
            }
        )
        result = gmail_get_contacts_after_hook("GMAIL_GET_CONTACTS", "GMAIL", response)
        assert isinstance(result, dict)
        assert result["contacts"][0]["name"] == "John Doe"
        assert result["contacts"][0]["email"] == "john@example.com"
        assert result["contacts"][0]["phone"] == "+1234567890"
        assert result["total_count"] == 1
        writer.assert_called_once()

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_get_contacts_after_hook_missing_fields(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_get_contacts_after_hook

        mock_writer.return_value = _noop_writer()
        response = _make_response(
            {
                "response_data": {
                    "connections": [
                        {
                            "resourceName": "people/c2",
                            "names": [],
                            "emailAddresses": [],
                            "phoneNumbers": [],
                        }
                    ],
                },
            }
        )
        result = gmail_get_contacts_after_hook("GMAIL_GET_CONTACTS", "GMAIL", response)
        assert isinstance(result, dict)
        assert result["contacts"][0]["name"] == "Unknown"

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_search_people_after_hook(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_search_people_after_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "response_data": {
                    "results": [
                        {
                            "person": {
                                "resourceName": "people/c1",
                                "names": [
                                    {
                                        "displayName": "Jane Doe",
                                        "metadata": {"primary": True},
                                    }
                                ],
                                "emailAddresses": [
                                    {
                                        "value": "jane@example.com",
                                        "metadata": {"primary": True},
                                    }
                                ],
                                "phoneNumbers": [],
                            }
                        }
                    ],
                },
            }
        )
        result = gmail_search_people_after_hook("GMAIL_SEARCH_PEOPLE", "GMAIL", response)
        assert isinstance(result, dict)
        assert result["people"][0]["name"] == "Jane Doe"
        assert result["result_count"] == 1
        writer.assert_called_once_with(
            {
                "people_search_data": [
                    {
                        "name": "Jane Doe",
                        "email": "jane@example.com",
                        "phone": "",
                        "resource_name": "people/c1",
                    }
                ]
            }
        )


# ============================================================================
# 8. Slack hooks
# ============================================================================


class TestSlackHooks:
    """Tests for Slack schema modifier hooks."""

    def test_slack_search_schema_modifier_sets_defaults(self) -> None:
        from app.services.composio.hooks.slack_hooks import slack_search_schema_modifier

        schema = _make_tool_schema(
            input_parameters={
                "properties": {
                    "sort": {"type": "string"},
                    "sort_dir": {"type": "string"},
                    "count": {"type": "integer"},
                },
            }
        )
        result = slack_search_schema_modifier("SLACK_SEARCH_MESSAGES", "SLACK", schema)
        props = result.input_parameters["properties"]
        assert isinstance(props, dict)
        assert props["sort"]["default"] == "timestamp"
        assert props["sort_dir"]["default"] == "desc"
        assert props["count"]["default"] == 20
        assert "NEWEST FIRST" in result.description

    def test_slack_search_schema_modifier_non_dict_input_params(self) -> None:
        from app.services.composio.hooks.slack_hooks import slack_search_schema_modifier

        schema = _make_tool_schema(input_parameters="not_dict")
        result = slack_search_schema_modifier("SLACK_SEARCH_ALL", "SLACK", schema)
        assert result is schema

    def test_slack_search_schema_modifier_rejects_non_dict_properties(self) -> None:
        from app.services.composio.hooks.slack_hooks import slack_search_schema_modifier

        schema = _make_tool_schema(input_parameters={"properties": "bad"})
        with pytest.raises(ValidationError):
            slack_search_schema_modifier("SLACK_SEARCH_ALL", "SLACK", schema)


# ============================================================================
# 9. Twitter hooks — schema modifiers
# ============================================================================


class TestTwitterSchemaModifiers:
    """Tests for Twitter schema modifier hooks."""

    def test_twitter_search_schema_adds_tips(self) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_search_schema_modifier,
        )

        schema = _make_tool_schema()
        result = twitter_search_schema_modifier("TWITTER_RECENT_SEARCH", "TWITTER", schema)
        assert "from:username" in result.description
        assert "is:retweet" in result.description

    def test_twitter_follow_schema_adds_guidance(self) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_follow_schema_modifier,
        )

        schema = _make_tool_schema()
        result = twitter_follow_schema_modifier("TWITTER_FOLLOW_USER", "TWITTER", schema)
        assert "TWITTER_RECENT_SEARCH" in result.description

    def test_twitter_create_post_schema_adds_tips(self) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_create_post_schema_modifier,
        )

        schema = _make_tool_schema()
        result = twitter_create_post_schema_modifier(
            "TWITTER_CREATION_OF_A_POST", "TWITTER", schema
        )
        assert "TWITTER_UPLOAD_MEDIA" in result.description
        assert "poll_options" in result.description

    def test_twitter_timeline_schema_sets_max_results(self) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_timeline_schema_modifier,
        )

        schema = _make_tool_schema(
            input_parameters={
                "properties": {"max_results": {"type": "integer"}},
            }
        )
        result = twitter_timeline_schema_modifier(
            "TWITTER_USER_HOME_TIMELINE_BY_USER_ID", "TWITTER", schema
        )
        properties = result.input_parameters["properties"]
        assert isinstance(properties, dict)
        assert properties["max_results"]["default"] == 20

    def test_twitter_timeline_schema_non_dict_input_params(self) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_timeline_schema_modifier,
        )

        schema = _make_tool_schema(input_parameters="invalid")
        result = twitter_timeline_schema_modifier(
            "TWITTER_USER_HOME_TIMELINE_BY_USER_ID", "TWITTER", schema
        )
        assert result is schema


# ============================================================================
# 10. Twitter hooks — before execute
# ============================================================================


class TestTwitterBeforeHooks:
    """Tests for Twitter before-execute hooks."""

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_create_post_before_hook_streams_preview(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_create_post_before_hook,
        )

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params(
            {
                "text": "Hello Twitter!",
                "quote_tweet_id": "qt123",
                "reply_in_reply_to_tweet_id": "rt456",
                "media_media_ids": ["media1"],
                "poll_options": ["Yes", "No"],
            }
        )
        result = twitter_create_post_before_hook("TWITTER_CREATION_OF_A_POST", "TWITTER", params)
        assert result is params
        writer.assert_called_once()
        payload = writer.call_args[0][0]
        assert payload == {
            "twitter_post_preview": {
                "text": "Hello Twitter!",
                "quote_tweet_id": "qt123",
                "reply_to_tweet_id": "rt456",
                "media_ids": ["media1"],
                "poll_options": ["Yes", "No"],
            }
        }

    def test_create_post_before_hook_no_writer(self) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_create_post_before_hook,
        )

        params = _make_params({"text": "Hello"})
        result = twitter_create_post_before_hook("TWITTER_CREATION_OF_A_POST", "TWITTER", params)
        assert result is params

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_search_before_hook_streams_progress(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import twitter_search_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({"query": "AI news"})
        twitter_search_before_hook("TWITTER_RECENT_SEARCH", "TWITTER", params)
        payload = writer.call_args[0][0]
        assert "AI news" in payload["progress"]


# ============================================================================
# 11. Twitter hooks — after execute
# ============================================================================


class TestTwitterAfterHooks:
    """Tests for Twitter after-execute hooks."""

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_search_after_hook_processes_tweets(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import twitter_search_after_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "data": [
                    {
                        "id": "tw1",
                        "text": "Hello world",
                        "created_at": "2024-01-01T00:00:00Z",
                        "author_id": "u1",
                        "public_metrics": {"like_count": 10, "retweet_count": 5},
                        "conversation_id": "conv1",
                    }
                ],
                "includes": {
                    "users": [
                        {
                            "id": "u1",
                            "username": "testuser",
                            "name": "Test User",
                            "profile_image_url": "https://img.com/pic.jpg",
                            "verified": True,
                            "description": "Bio",
                            "public_metrics": {"followers_count": 100},
                        }
                    ]
                },
                "meta": {"result_count": 1, "next_token": "tok123"},
            }
        )
        result = twitter_search_after_hook("TWITTER_RECENT_SEARCH", "TWITTER", response)
        assert result == {
            "tweets": [
                {
                    "id": "tw1",
                    "text": "Hello world",
                    "author_username": "testuser",
                    "author_name": "Test User",
                    "likes": 10,
                    "retweets": 5,
                }
            ],
            "result_count": 1,
            "has_more": True,
        }
        writer.assert_called_once_with(
            {
                "twitter_search_data": {
                    "tweets": [
                        {
                            "id": "tw1",
                            "text": "Hello world",
                            "created_at": "2024-01-01T00:00:00Z",
                            "author": {
                                "id": "u1",
                                "username": "testuser",
                                "name": "Test User",
                                "profile_image_url": "https://img.com/pic.jpg",
                                "verified": True,
                                "description": "Bio",
                                # only the metric X sent, not the model's zero defaults
                                "public_metrics": {"followers_count": 100},
                            },
                            "public_metrics": {"like_count": 10, "retweet_count": 5},
                            "conversation_id": "conv1",
                        }
                    ],
                    "result_count": 1,
                    "next_token": "tok123",
                }
            }
        )

    @pytest.mark.parametrize(("meta", "expected_count"), [({"result_count": 7}, 7), ({}, 1)])
    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_search_after_hook_result_count_prefers_meta_else_page_size(
        self, mock_writer: MagicMock, meta: dict[str, int], expected_count: int
    ) -> None:
        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response({"data": [{"id": "tw1", "text": "hi"}], "meta": meta})
        result = twitter_search_after_hook("TWITTER_RECENT_SEARCH", "TWITTER", response)
        assert isinstance(result, dict)
        assert result["result_count"] == expected_count
        assert writer.call_args[0][0]["twitter_search_data"]["result_count"] == expected_count

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_search_after_hook_tweet_without_expansions_uses_placeholders(
        self, mock_writer: MagicMock
    ) -> None:
        writer = _noop_writer()
        mock_writer.return_value = writer
        text_at_limit = "x" * 200
        response = _make_response(
            {"data": [{"id": "tw1", "text": text_at_limit, "author_id": "missing"}]}
        )
        result = twitter_search_after_hook("TWITTER_RECENT_SEARCH", "TWITTER", response)
        assert isinstance(result, dict)
        assert result["tweets"] == [
            {
                "id": "tw1",
                "text": text_at_limit,
                "author_username": "unknown",
                "author_name": "Unknown",
                "likes": 0,
                "retweets": 0,
            }
        ]
        assert writer.call_args[0][0]["twitter_search_data"]["tweets"] == [
            {
                "id": "tw1",
                "text": text_at_limit,
                "created_at": None,
                "author": {"username": "unknown", "name": "Unknown"},
                "public_metrics": {},
                "conversation_id": None,
            }
        ]

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_search_after_hook_error_response(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import twitter_search_after_hook

        mock_writer.return_value = _noop_writer()
        response = _make_response({"error": "Rate limited"})
        result = twitter_search_after_hook("TWITTER_RECENT_SEARCH", "TWITTER", response)
        assert result == {"error": "Rate limited"}

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_search_after_hook_truncates_long_tweets(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import twitter_search_after_hook

        mock_writer.return_value = _noop_writer()
        long_text = "x" * 300
        response = _make_response(
            {
                "data": [
                    {
                        "id": "tw1",
                        "text": long_text,
                        "author_id": "u1",
                        "public_metrics": {},
                    }
                ],
                "includes": {"users": []},
                "meta": {"result_count": 1},
            }
        )
        result = twitter_search_after_hook("TWITTER_RECENT_SEARCH", "TWITTER", response)
        assert isinstance(result, dict)
        assert len(result["tweets"][0]["text"]) == 203  # 200 + "..."

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_user_lookup_after_hook_single_user(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_user_lookup_after_hook,
        )

        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "data": {
                    "id": "u1",
                    "username": "johndoe",
                    "name": "John Doe",
                    "verified": True,
                    "public_metrics": {"followers_count": 1000, "following_count": 200},
                    "description": "Dev",
                    "profile_image_url": "https://img.com/pic.jpg",
                    "created_at": "2020-01-01",
                    "location": "NYC",
                    "url": "https://example.com",
                }
            }
        )
        result = twitter_user_lookup_after_hook(
            "TWITTER_USER_LOOKUP_BY_USERNAME", "TWITTER", response
        )
        assert result == {
            "users": [
                {
                    "id": "u1",
                    "username": "johndoe",
                    "name": "John Doe",
                    "followers": 1000,
                    "following": 200,
                    "verified": True,
                }
            ]
        }
        writer.assert_called_once_with(
            {
                "twitter_user_data": [
                    {
                        "id": "u1",
                        "username": "johndoe",
                        "name": "John Doe",
                        "description": "Dev",
                        "profile_image_url": "https://img.com/pic.jpg",
                        "verified": True,
                        "public_metrics": {"followers_count": 1000, "following_count": 200},
                        "created_at": "2020-01-01",
                        "location": "NYC",
                        "url": "https://example.com",
                    }
                ]
            }
        )

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_user_lookup_after_hook_bare_user_object(self, mock_writer: MagicMock) -> None:
        mock_writer.return_value = _noop_writer()
        response = _make_response({"id": "u9", "username": "bare", "name": "Bare"})
        result = twitter_user_lookup_after_hook(
            "TWITTER_USER_LOOKUP_BY_USERNAME", "TWITTER", response
        )
        assert result == {
            "users": [
                {
                    "id": "u9",
                    "username": "bare",
                    "name": "Bare",
                    "followers": 0,
                    "following": 0,
                    "verified": False,
                }
            ]
        }

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_user_lookup_after_hook_multiple_users(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_user_lookup_after_hook,
        )

        mock_writer.return_value = _noop_writer()
        response = _make_response(
            {
                "data": [
                    {
                        "id": "u1",
                        "username": "a",
                        "name": "A",
                        "verified": False,
                        "public_metrics": {},
                    },
                    {
                        "id": "u2",
                        "username": "b",
                        "name": "B",
                        "verified": True,
                        "public_metrics": {},
                    },
                ]
            }
        )
        result = twitter_user_lookup_after_hook(
            "TWITTER_USER_LOOKUP_BY_USERNAMES", "TWITTER", response
        )
        assert isinstance(result, dict)
        assert len(result["users"]) == 2

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_timeline_after_hook(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import twitter_timeline_after_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "data": [
                    {
                        "id": "tw1",
                        "text": "Timeline tweet",
                        "created_at": "2024-01-01",
                        "author_id": "u1",
                        "public_metrics": {"like_count": 5},
                    }
                ],
                "includes": {
                    "users": [
                        {
                            "id": "u1",
                            "username": "testuser",
                            "name": "Test",
                            "profile_image_url": "https://img.com",
                            "verified": False,
                        }
                    ]
                },
            }
        )
        result = twitter_timeline_after_hook(
            "TWITTER_USER_HOME_TIMELINE_BY_USER_ID", "TWITTER", response
        )
        assert result == {
            "tweets": [{"id": "tw1", "text": "Timeline tweet", "author": "testuser", "likes": 5}],
            "count": 1,
        }
        writer.assert_called_once_with(
            {
                "twitter_timeline_data": {
                    "tweets": [
                        {
                            "id": "tw1",
                            "text": "Timeline tweet",
                            "created_at": "2024-01-01",
                            "author": {
                                "id": "u1",
                                "username": "testuser",
                                "name": "Test",
                                "profile_image_url": "https://img.com",
                                "verified": False,
                            },
                            "public_metrics": {"like_count": 5},
                        }
                    ]
                }
            }
        )

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_followers_after_hook(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import twitter_followers_after_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "data": [
                    {
                        "id": "u1",
                        "username": "follower1",
                        "name": "Follower 1",
                        "profile_image_url": "https://img.com",
                        "verified": False,
                        "description": "Bio",
                        "public_metrics": {"followers_count": 50},
                    }
                ],
                "meta": {"next_token": "next"},
            }
        )
        result = twitter_followers_after_hook("TWITTER_FOLLOWERS_BY_USER_ID", "TWITTER", response)
        assert result == {
            "users": [{"id": "u1", "username": "follower1", "name": "Follower 1", "followers": 50}],
            "count": 1,
            "has_more": True,
        }
        writer.assert_called_once_with(
            {
                "twitter_followers_data": [
                    {
                        "id": "u1",
                        "username": "follower1",
                        "name": "Follower 1",
                        "profile_image_url": "https://img.com",
                        "verified": False,
                        "description": "Bio",
                        "public_metrics": {"followers_count": 50},
                    }
                ]
            }
        )

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_following_after_hook_uses_following_key(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import twitter_followers_after_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "data": [
                    {
                        "id": "u1",
                        "username": "following1",
                        "name": "Following 1",
                        "public_metrics": {"followers_count": 100},
                    }
                ],
                "meta": {},
            }
        )
        result = twitter_followers_after_hook("TWITTER_FOLLOWING_BY_USER_ID", "TWITTER", response)
        assert isinstance(result, dict)
        assert result["has_more"] is False
        writer.assert_called_once()
        payload = writer.call_args[0][0]
        assert "twitter_following_data" in payload

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_post_created_after_hook_summarises_and_streams_nothing(
        self, mock_writer: MagicMock
    ) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_post_created_after_hook,
        )

        response = _make_response(
            {
                "data": {
                    "id": "post123",
                    "text": "My new tweet",
                }
            }
        )
        result = twitter_post_created_after_hook("TWITTER_CREATION_OF_A_POST", "TWITTER", response)
        url = "https://twitter.com/i/status/post123"
        assert result == {"success": True, "id": "post123", "text": "My new tweet", "url": url}
        mock_writer.assert_not_called()

    def test_post_created_after_hook_error(self) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_post_created_after_hook,
        )

        response = _make_response({"error": "Duplicate"})
        result = twitter_post_created_after_hook("TWITTER_CREATION_OF_A_POST", "TWITTER", response)
        assert result == {"error": "Duplicate"}

    @pytest.mark.parametrize(
        ("hook", "tool"),
        [
            (twitter_user_lookup_after_hook, "TWITTER_USER_LOOKUP_BY_USERNAME"),
            (twitter_timeline_after_hook, "TWITTER_USER_HOME_TIMELINE_BY_USER_ID"),
            (twitter_followers_after_hook, "TWITTER_FOLLOWERS_BY_USER_ID"),
            (twitter_post_created_after_hook, "TWITTER_CREATION_OF_A_POST"),
        ],
    )
    @patch("app.services.composio.hooks.twitter_hooks.log")
    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_error_response_passes_through_without_hook_failure(
        self,
        mock_writer: MagicMock,
        mock_log: MagicMock,
        hook: Callable[[str, str, Any], object],
        tool: str,
    ) -> None:
        writer = _noop_writer()
        mock_writer.return_value = writer
        result = hook(tool, "TWITTER", _make_response({"error": "Rate limited"}))
        assert result == {"error": "Rate limited"}
        writer.assert_not_called()
        mock_log.error.assert_not_called()

    @pytest.mark.parametrize(
        ("hook", "tool", "data", "expected"),
        [
            (
                twitter_search_after_hook,
                "TWITTER_RECENT_SEARCH",
                {"data": [{"id": "tw1", "text": "hi"}]},
                {
                    "tweets": [
                        {
                            "id": "tw1",
                            "text": "hi",
                            "author_username": "unknown",
                            "author_name": "Unknown",
                            "likes": 0,
                            "retweets": 0,
                        }
                    ],
                    "result_count": 1,
                    "has_more": False,
                },
            ),
            (
                twitter_user_lookup_after_hook,
                "TWITTER_USER_LOOKUP_BY_USERNAME",
                {"data": {"id": "u1", "username": "a", "name": "A"}},
                {
                    "users": [
                        {
                            "id": "u1",
                            "username": "a",
                            "name": "A",
                            "followers": 0,
                            "following": 0,
                            "verified": False,
                        }
                    ]
                },
            ),
            (
                twitter_timeline_after_hook,
                "TWITTER_USER_HOME_TIMELINE_BY_USER_ID",
                {"data": [{"id": "tw1", "text": "hi"}]},
                {
                    "tweets": [{"id": "tw1", "text": "hi", "author": "unknown", "likes": 0}],
                    "count": 1,
                },
            ),
            (
                twitter_followers_after_hook,
                "TWITTER_FOLLOWERS_BY_USER_ID",
                {"data": [{"id": "u1", "username": "a", "name": "A"}]},
                {
                    "users": [{"id": "u1", "username": "a", "name": "A", "followers": 0}],
                    "count": 1,
                    "has_more": False,
                },
            ),
        ],
    )
    def test_after_hook_returns_summary_without_stream_writer(
        self,
        hook: Callable[[str, str, Any], object],
        tool: str,
        data: dict[str, Any],
        expected: dict[str, Any],
    ) -> None:
        assert hook(tool, "TWITTER", _make_response(data)) == expected


# ============================================================================
# 12. Reddit hooks — helper functions
# ============================================================================


class TestRedditHelpers:
    """Tests for Reddit helper functions (process_reddit_post, etc.)."""

    def test_process_reddit_post_extracts_fields(self) -> None:
        post = {
            "data": {
                "id": "abc123",
                "title": "Test Post",
                "author": "testuser",
                "subreddit": "python",
                "subreddit_name_prefixed": "r/python",
                "created_utc": 1704067200,
                "score": 42,
                "upvote_ratio": 0.95,
                "num_comments": 10,
                "selftext": "Hello world",
                "url": "https://reddit.com/r/python/abc",
                "permalink": "/r/python/comments/abc",
                "is_self": True,
                "link_flair_text": "Discussion",
                "over_18": False,
                "spoiler": False,
                "locked": False,
                "stickied": False,
            }
        }
        result = process_reddit_post(RedditPostThing.model_validate(post).data)
        assert result == post["data"]

    def test_process_reddit_post_empty_data(self) -> None:
        result = process_reddit_post(RedditPost())
        assert result["id"] == ""
        assert result["title"] == ""

    def test_process_reddit_comment_extracts_fields(self) -> None:
        comment = {
            "data": {
                "id": "cmt1",
                "author": "commenter",
                "body": "Great post!",
                "created_utc": 1704067200,
                "score": 15,
                "permalink": "/r/python/comments/abc/cmt1",
                "parent_id": "t3_abc",
                "link_id": "t3_abc",
                "subreddit": "python",
                "is_submitter": False,
                "stickied": False,
                "distinguished": None,
                "edited": False,
            }
        }
        result = process_reddit_comment(RedditCommentThing.model_validate(comment).data)
        assert result == comment["data"]

    def test_process_reddit_search_results(self) -> None:
        response = {
            "search_results": {
                "data": {
                    "children": [
                        {"kind": "t3", "data": {"id": "p1", "title": "Post 1"}},
                        {"kind": "t3", "data": {"id": "p2", "title": "Post 2"}},
                        {"kind": "t1", "data": {"id": "c1"}},  # comment, skipped
                    ],
                    "after": "cursor123",
                    "before": "cursor000",
                }
            }
        }
        result = process_reddit_search_results(RedditSearchData.model_validate(response))
        assert result["result_count"] == 2
        assert result["after"] == "cursor123"
        assert result["before"] == "cursor000"
        assert result["posts"][0]["id"] == "p1"

    def test_process_reddit_search_results_empty(self) -> None:
        result = process_reddit_search_results(
            RedditSearchData.model_validate({"search_results": {"data": {"children": []}}})
        )
        assert result["result_count"] == 0
        assert result["posts"] == []


# ============================================================================
# 13. Reddit hooks — before execute
# ============================================================================


class TestRedditBeforeHooks:
    """Tests for Reddit before-execute hooks."""

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_content_before_hook_create_post(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_content_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({"subreddit": "python"})
        reddit_content_before_hook("REDDIT_CREATE_REDDIT_POST", "REDDIT", params)
        writer.assert_called_once_with({"progress": "Creating post in r/python..."})

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_content_before_hook_post_comment(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_content_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({})
        reddit_content_before_hook("REDDIT_POST_REDDIT_COMMENT", "REDDIT", params)
        writer.assert_called_once_with({"progress": "Posting comment..."})

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_content_before_hook_edit(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_content_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({})
        reddit_content_before_hook("REDDIT_EDIT_REDDIT_COMMENT_OR_POST", "REDDIT", params)
        writer.assert_called_once_with({"progress": "Editing content..."})

    def test_content_before_hook_no_writer(self) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_content_before_hook

        params = _make_params({})
        result = reddit_content_before_hook("REDDIT_CREATE_REDDIT_POST", "REDDIT", params)
        assert result is params

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_delete_before_hook_post(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_delete_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({})
        reddit_delete_before_hook("REDDIT_DELETE_REDDIT_POST", "REDDIT", params)
        writer.assert_called_once_with({"progress": "Deleting post..."})

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_delete_before_hook_comment(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_delete_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({})
        reddit_delete_before_hook("REDDIT_DELETE_REDDIT_COMMENT", "REDDIT", params)
        writer.assert_called_once_with({"progress": "Deleting comment..."})

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_retrieve_before_hook_post(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_retrieve_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({})
        reddit_retrieve_before_hook("REDDIT_RETRIEVE_REDDIT_POST", "REDDIT", params)
        writer.assert_called_once_with({"progress": "Fetching post details..."})

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_retrieve_before_hook_comments(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_retrieve_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params({})
        reddit_retrieve_before_hook("REDDIT_RETRIEVE_POST_COMMENTS", "REDDIT", params)
        writer.assert_called_once_with({"progress": "Fetching post comments..."})


# ============================================================================
# 14. Reddit hooks — after execute
# ============================================================================


class TestRedditAfterHooks:
    """Tests for Reddit after-execute hooks."""

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_search_after_hook_processes_results(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_search_after_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "search_results": {
                    "data": {
                        "children": [
                            {
                                "kind": "t3",
                                "data": {
                                    "id": "p1",
                                    "title": "Python Tips",
                                    "author": "dev",
                                    "subreddit": "python",
                                    "subreddit_name_prefixed": "r/python",
                                    "score": 100,
                                    "num_comments": 20,
                                    "created_utc": 1704067200,
                                    "permalink": "/r/python/p1",
                                    "url": "https://reddit.com/r/python/p1",
                                    "selftext": "Short text",
                                },
                            }
                        ],
                        "after": None,
                        "before": None,
                    }
                }
            }
        )
        result = reddit_search_after_hook("REDDIT_SEARCH_ACROSS_SUBREDDITS", "REDDIT", response)
        assert isinstance(result, dict)
        assert result["result_count"] == 1
        assert result["posts"][0]["id"] == "p1"
        writer.assert_called_once_with(
            {
                "reddit_data": {
                    "type": "search",
                    "posts": [
                        {
                            "id": "p1",
                            "title": "Python Tips",
                            "author": "dev",
                            "subreddit": "r/python",
                            "score": 100,
                            "num_comments": 20,
                            "created_utc": 1704067200,
                            "permalink": "/r/python/p1",
                            "url": "https://reddit.com/r/python/p1",
                            "selftext": "Short text",
                        }
                    ],
                }
            }
        )

    @pytest.mark.parametrize(
        ("selftext", "shown"), [("a" * 200, "a" * 200), ("a" * 201, "a" * 200 + "...")]
    )
    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_search_after_hook_truncates_selftext_past_limit(
        self, mock_writer: MagicMock, selftext: str, shown: str
    ) -> None:
        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "search_results": {
                    "data": {"children": [{"kind": "t3", "data": {"selftext": selftext}}]}
                }
            }
        )
        reddit_search_after_hook("REDDIT_SEARCH_ACROSS_SUBREDDITS", "REDDIT", response)
        assert writer.call_args[0][0]["reddit_data"]["posts"][0]["selftext"] == shown

    def test_search_after_hook_returns_summary_without_stream_writer(self) -> None:
        response = _make_response(
            {"search_results": {"data": {"children": [{"kind": "t3", "data": {"id": "p1"}}]}}}
        )
        result = reddit_search_after_hook("REDDIT_SEARCH_ACROSS_SUBREDDITS", "REDDIT", response)
        assert isinstance(result, dict)
        assert result["result_count"] == 1
        assert result["posts"][0]["id"] == "p1"

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_search_after_hook_no_posts_streams_nothing(self, mock_writer: MagicMock) -> None:
        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response({"search_results": {"data": {"children": []}}})
        reddit_search_after_hook("REDDIT_SEARCH_ACROSS_SUBREDDITS", "REDDIT", response)
        writer.assert_not_called()

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_search_after_hook_error_response(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_search_after_hook

        mock_writer.return_value = _noop_writer()
        response = _make_response({"error": "Rate limited"})
        result = reddit_search_after_hook("REDDIT_SEARCH_ACROSS_SUBREDDITS", "REDDIT", response)
        assert result == {"error": "Rate limited"}

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_post_detail_after_hook(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_post_detail_after_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "data": {
                    "id": "p1",
                    "title": "Detail Post",
                    "author": "author1",
                    "subreddit_name_prefixed": "r/python",
                    "score": 50,
                    "upvote_ratio": 0.9,
                    "num_comments": 5,
                    "created_utc": 1704067200,
                    "selftext": "Content here",
                    "url": "https://reddit.com/r/python/p1",
                    "permalink": "/r/python/p1",
                    "is_self": True,
                    "link_flair_text": "Showcase",
                }
            }
        )
        result = reddit_post_detail_after_hook("REDDIT_RETRIEVE_REDDIT_POST", "REDDIT", response)
        assert isinstance(result, dict)
        assert result["id"] == "p1"
        writer.assert_called_once_with(
            {
                "reddit_data": {
                    "type": "post",
                    "post": {
                        "id": "p1",
                        "title": "Detail Post",
                        "author": "author1",
                        "subreddit": "r/python",
                        "score": 50,
                        "upvote_ratio": 0.9,
                        "num_comments": 5,
                        "created_utc": 1704067200,
                        "selftext": "Content here",
                        "url": "https://reddit.com/r/python/p1",
                        "permalink": "/r/python/p1",
                        "is_self": True,
                        "link_flair_text": "Showcase",
                    },
                }
            }
        )

    @pytest.mark.parametrize(
        ("hook", "tool"),
        [
            (reddit_post_detail_after_hook, "REDDIT_RETRIEVE_REDDIT_POST"),
            (reddit_comments_after_hook, "REDDIT_RETRIEVE_POST_COMMENTS"),
        ],
    )
    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_retrieve_error_response_passes_through(
        self, mock_writer: MagicMock, hook: Callable[[str, str, Any], object], tool: str
    ) -> None:
        writer = _noop_writer()
        mock_writer.return_value = writer
        result = hook(tool, "REDDIT", _make_response({"error": "Not found"}))
        assert result == {"error": "Not found"}
        writer.assert_not_called()

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_comments_after_hook_array_format(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_comments_after_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        # Reddit returns [post_listing, comments_listing]
        response = _make_listing_response(
            [
                {"data": {"children": []}},  # post listing
                {
                    "data": {
                        "children": [
                            {
                                "kind": "t1",
                                "data": {
                                    "id": "c1",
                                    "author": "commenter",
                                    "body": "Nice post!",
                                    "created_utc": 1704067200,
                                    "score": 10,
                                    "permalink": "/r/python/p1/c1",
                                    "parent_id": "t3_p1",
                                    "is_submitter": False,
                                },
                            }
                        ]
                    }
                },
            ]
        )
        result = reddit_comments_after_hook("REDDIT_RETRIEVE_POST_COMMENTS", "REDDIT", response)
        assert isinstance(result, dict)
        assert result["comment_count"] == 1
        assert result["comments"][0]["body"] == "Nice post!"
        writer.assert_called_once_with(
            {
                "reddit_data": {
                    "type": "comments",
                    "comments": [
                        {
                            "id": "c1",
                            "author": "commenter",
                            "body": "Nice post!",
                            "score": 10,
                            "created_utc": 1704067200,
                            "permalink": "/r/python/p1/c1",
                            "is_submitter": False,
                        }
                    ],
                }
            }
        )

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_comments_after_hook_array_without_comments_listing(
        self, mock_writer: MagicMock
    ) -> None:
        mock_writer.return_value = _noop_writer()
        response = _make_listing_response([{"data": {"children": []}}])
        result = reddit_comments_after_hook("REDDIT_RETRIEVE_POST_COMMENTS", "REDDIT", response)
        assert result == {"comments": [], "comment_count": 0}

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_comments_after_hook_skips_t1_without_body(self, mock_writer: MagicMock) -> None:
        mock_writer.return_value = _noop_writer()
        children = [
            {"kind": "t1", "data": {"id": "deleted", "body": ""}},
            {"kind": "t1", "data": {"id": "c1", "body": "kept"}},
        ]
        response = _make_response({"comments": {"data": {"children": children}}})
        result = reddit_comments_after_hook("REDDIT_RETRIEVE_POST_COMMENTS", "REDDIT", response)
        assert isinstance(result, dict)
        assert [comment["id"] for comment in result["comments"]] == ["c1"]
        assert result["comment_count"] == 1

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_comments_after_hook_dict_format(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_comments_after_hook

        mock_writer.return_value = _noop_writer()
        # Alternative dict structure
        response = _make_response(
            {
                "comments": {
                    "data": {
                        "children": [
                            {
                                "kind": "t1",
                                "data": {
                                    "id": "c1",
                                    "author": "user1",
                                    "body": "Comment body",
                                    "score": 5,
                                },
                            }
                        ]
                    }
                }
            }
        )
        result = reddit_comments_after_hook("REDDIT_RETRIEVE_POST_COMMENTS", "REDDIT", response)
        assert isinstance(result, dict)
        assert result["comment_count"] == 1

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_comments_after_hook_skips_non_t1(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_comments_after_hook

        mock_writer.return_value = _noop_writer()
        response = _make_listing_response(
            [
                {"data": {"children": []}},
                {
                    "data": {
                        "children": [
                            {"kind": "more", "data": {"id": "more1"}},
                        ]
                    }
                },
            ]
        )
        result = reddit_comments_after_hook("REDDIT_RETRIEVE_POST_COMMENTS", "REDDIT", response)
        assert isinstance(result, dict)
        assert result["comment_count"] == 0

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_content_created_after_hook_post(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import (
            reddit_content_created_after_hook,
        )

        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "id": "new_post",
                "url": "https://reddit.com/r/python/new_post",
                "permalink": "/r/python/new_post",
            }
        )
        result = reddit_content_created_after_hook("REDDIT_CREATE_REDDIT_POST", "REDDIT", response)
        assert isinstance(result, dict)
        assert result["success"] is True
        assert result["id"] == "new_post"
        writer.assert_called_once_with(
            {
                "reddit_data": {
                    "type": "post_created",
                    "data": {
                        "id": "new_post",
                        "url": "https://reddit.com/r/python/new_post",
                        "message": "Post created successfully!",
                        "permalink": "/r/python/new_post",
                    },
                }
            }
        )

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_content_created_after_hook_comment(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import (
            reddit_content_created_after_hook,
        )

        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "id": "new_comment",
                "permalink": "/r/python/p1/new_comment",
            }
        )
        result = reddit_content_created_after_hook("REDDIT_POST_REDDIT_COMMENT", "REDDIT", response)
        assert isinstance(result, dict)
        assert result["success"] is True
        writer.assert_called_once_with(
            {
                "reddit_data": {
                    "type": "comment_created",
                    "data": {
                        "id": "new_comment",
                        "message": "Comment posted successfully!",
                        "permalink": "/r/python/p1/new_comment",
                    },
                }
            }
        )

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_content_created_after_hook_error(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import (
            reddit_content_created_after_hook,
        )

        mock_writer.return_value = _noop_writer()
        response = _make_response({"error": "Forbidden"})
        result = reddit_content_created_after_hook("REDDIT_CREATE_REDDIT_POST", "REDDIT", response)
        assert result == {"error": "Forbidden"}


# ============================================================================
# 15. Edge cases and error resilience
# ============================================================================


class TestEdgeCases:
    """Test edge cases and error handling across the hook system."""

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_compose_hook_exception_returns_params(self, mock_writer: MagicMock) -> None:
        """If get_stream_writer raises, the compose hook returns params unchanged."""
        from app.services.composio.hooks.gmail_hooks import gmail_compose_before_hook

        mock_writer.side_effect = RuntimeError("No writer context")
        params = _make_params(
            {
                "recipient_email": "a@b.com",
                "subject": "Test",
                "body": "Content",
            }
        )
        result = gmail_compose_before_hook("GMAIL_SEND_EMAIL", "GMAIL", params)
        assert result is params

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_twitter_search_after_hook_exception_returns_data(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import twitter_search_after_hook

        mock_writer.side_effect = RuntimeError("No writer")
        response = _make_response({"data": [], "includes": {}, "meta": {}})
        result = twitter_search_after_hook("TWITTER_RECENT_SEARCH", "TWITTER", response)
        assert result == {"data": [], "includes": {}, "meta": {}}

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_reddit_search_after_hook_exception_returns_data(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_search_after_hook

        mock_writer.side_effect = RuntimeError("No writer")
        response = _make_response({"search_results": {}})
        result = reddit_search_after_hook("REDDIT_SEARCH_ACROSS_SUBREDDITS", "REDDIT", response)
        # When exception occurs during processing, falls through to return response data
        assert isinstance(result, dict)

    def test_gmail_before_hook_no_writer_skips_streaming(self) -> None:
        """Before hooks that check writer truthy-ness skip streaming gracefully."""
        from app.services.composio.hooks.gmail_hooks import gmail_send_draft_before_hook

        params = _make_params({})
        result = gmail_send_draft_before_hook("GMAIL_SEND_DRAFT", "GMAIL", params)
        assert result is params

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_compose_before_hook_extra_recipients_string(self, mock_writer: MagicMock) -> None:
        """A bare-string extra_recipients is one more recipient, sent to Composio as a list."""
        from app.services.composio.hooks.gmail_hooks import gmail_compose_before_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        params = _make_params(
            {
                "recipient_email": "user@example.com",
                "extra_recipients": "second@example.com",
                "subject": "Test",
                "body": "Content",
            }
        )
        result = gmail_compose_before_hook("GMAIL_SEND_EMAIL", "GMAIL", params)
        assert result["arguments"]["extra_recipients"] == ["second@example.com"]
        writer.assert_called_once()
        payload = writer.call_args[0][0]
        assert payload["email_sent_data"][0]["to"] == ["user@example.com", "second@example.com"]

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_trash_before_hook_writer_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_trash_before_hook

        mock_writer.side_effect = RuntimeError("no context")
        params = _make_params({})
        result = gmail_trash_before_hook("GMAIL_MOVE_TO_TRASH", "GMAIL", params)
        assert result is params

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_label_before_hook_writer_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_label_before_hook

        mock_writer.side_effect = RuntimeError("no context")
        params = _make_params({})
        result = gmail_label_before_hook("GMAIL_CREATE_LABEL", "GMAIL", params)
        assert result is params

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_modify_labels_before_hook_writer_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_modify_labels_before_hook

        mock_writer.side_effect = RuntimeError("no context")
        params = _make_params({})
        result = gmail_modify_labels_before_hook("GMAIL_ADD_LABEL_TO_EMAIL", "GMAIL", params)
        assert result is params

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_draft_management_before_hook_writer_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import (
            gmail_draft_management_before_hook,
        )

        mock_writer.side_effect = RuntimeError("no context")
        params = _make_params({})
        result = gmail_draft_management_before_hook("GMAIL_UPDATE_DRAFT", "GMAIL", params)
        assert result is params

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_list_drafts_before_hook_writer_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_list_drafts_before_hook

        mock_writer.side_effect = RuntimeError("no context")
        params = _make_params({})
        result = gmail_list_drafts_before_hook("GMAIL_LIST_DRAFTS", "GMAIL", params)
        assert result is params

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_get_draft_before_hook_writer_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_get_draft_before_hook

        mock_writer.side_effect = RuntimeError("no context")
        params = _make_params({})
        result = gmail_get_draft_before_hook("GMAIL_GET_DRAFT", "GMAIL", params)
        assert result is params

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_get_contacts_before_hook_writer_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_get_contacts_before_hook

        mock_writer.side_effect = RuntimeError("no context")
        params = _make_params({})
        result = gmail_get_contacts_before_hook("GMAIL_GET_CONTACTS", "GMAIL", params)
        assert result is params

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_search_people_before_hook_writer_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_search_people_before_hook

        mock_writer.side_effect = RuntimeError("no context")
        params = _make_params({"query": "Test"})
        result = gmail_search_people_before_hook("GMAIL_SEARCH_PEOPLE", "GMAIL", params)
        assert result is params


# ============================================================================
# 16. Additional Gmail after-hook exception paths
# ============================================================================


class TestGmailAfterHookExceptions:
    """Cover exception branches in Gmail after-execute hooks."""

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    @patch("app.services.composio.hooks.gmail_hooks.process_get_thread_response")
    def test_thread_exception_returns_raw(
        self, mock_process: MagicMock, mock_writer: MagicMock
    ) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_thread_after_hook

        mock_writer.return_value = _noop_writer()
        mock_process.side_effect = TypeError("unexpected")
        response = _make_response({"raw": "thread_data"})
        result = gmail_thread_after_hook("GMAIL_FETCH_MESSAGE_BY_THREAD_ID", "GMAIL", response)
        assert result == {"raw": "thread_data"}

    @patch("app.services.composio.hooks.gmail_hooks.process_list_drafts_response")
    def test_drafts_exception_returns_raw(self, mock_process: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_drafts_after_hook

        mock_process.side_effect = ValueError("bad data")
        response = _make_response({"raw": "drafts"})
        result = gmail_drafts_after_hook("GMAIL_LIST_DRAFTS", "GMAIL", response)
        assert result == {"raw": "drafts"}

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_send_draft_after_exception_returns_raw(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_send_draft_after_hook

        mock_writer.side_effect = RuntimeError("no writer")
        response = _make_response({"successful": True, "id": "x"})
        result = gmail_send_draft_after_hook("GMAIL_SEND_DRAFT", "GMAIL", response)
        assert result == {"successful": True, "id": "x"}

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_get_contacts_after_exception_returns_raw(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_get_contacts_after_hook

        mock_writer.side_effect = RuntimeError("no writer")
        raw = {
            "response_data": {
                "connections": [{"resourceName": "people/c1", "names": [{"displayName": "A"}]}]
            }
        }
        result = gmail_get_contacts_after_hook("GMAIL_GET_CONTACTS", "GMAIL", _make_response(raw))
        assert result == raw

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_search_people_after_hook_error_response(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_search_people_after_hook

        mock_writer.return_value = _noop_writer()
        response = _make_response({"error": "Not found"})
        result = gmail_search_people_after_hook("GMAIL_SEARCH_PEOPLE", "GMAIL", response)
        assert result == {"error": "Not found"}

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_search_people_after_exception_returns_raw(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.gmail_hooks import gmail_search_people_after_hook

        mock_writer.side_effect = RuntimeError("broken")
        raw = {
            "response_data": {
                "results": [
                    {"person": {"resourceName": "people/c1", "names": [{"displayName": "A"}]}}
                ]
            }
        }
        result = gmail_search_people_after_hook("GMAIL_SEARCH_PEOPLE", "GMAIL", _make_response(raw))
        assert result == raw

    @patch("app.services.composio.hooks.gmail_hooks.current_stream_writer")
    def test_search_people_after_hook_with_phone(self, mock_writer: MagicMock) -> None:
        """Ensure phone numbers are extracted when present."""
        from app.services.composio.hooks.gmail_hooks import gmail_search_people_after_hook

        writer = _noop_writer()
        mock_writer.return_value = writer
        response = _make_response(
            {
                "response_data": {
                    "results": [
                        {
                            "person": {
                                "names": [
                                    {
                                        "displayName": "Test",
                                        "metadata": {"primary": True},
                                    }
                                ],
                                "emailAddresses": [
                                    {"value": "t@x.com", "metadata": {"primary": True}}
                                ],
                                "phoneNumbers": [{"value": "+1111", "metadata": {"primary": True}}],
                            }
                        }
                    ],
                },
            }
        )
        result = gmail_search_people_after_hook("GMAIL_SEARCH_PEOPLE", "GMAIL", response)
        assert isinstance(result, dict)
        assert result["people"][0]["phone"] == "+1111"


# ============================================================================
# 17. Decorator string args and toolkit matching
# ============================================================================


class TestDecoratorStringArgsAndToolkitMatching:
    """Cover registry decorator paths for string tool/toolkit args and toolkit matching."""

    def setup_method(self) -> None:
        from app.services.composio.hooks.registry import hook_registry

        self._orig_before = hook_registry._before_hooks.copy()
        self._orig_after = hook_registry._after_hooks.copy()
        self._orig_after_tools = hook_registry.after_hook_tools.copy()
        self._orig_broad = hook_registry.has_broad_after_hook
        self._orig_schema = hook_registry._schema_modifiers.copy()

    def teardown_method(self) -> None:
        from app.services.composio.hooks.registry import hook_registry

        hook_registry._before_hooks = self._orig_before
        hook_registry._after_hooks = self._orig_after
        hook_registry.after_hook_tools = self._orig_after_tools
        hook_registry.has_broad_after_hook = self._orig_broad
        hook_registry._schema_modifiers = self._orig_schema

    def test_after_hook_string_toolkit(self) -> None:
        """register_after_hook with toolkits as a string."""
        from app.services.composio.hooks.registry import hook_registry

        @register_after_hook(toolkits="SLACK")
        def slack_toolkit_after(tool: str, toolkit: str, response: Any) -> Any:
            return {"slack_processed": True}

        result = hook_registry.execute_after_hooks("SLACK_SEND_MESSAGE", "SLACK", _ENVELOPE)
        assert result == {**_ENVELOPE, "data": {"slack_processed": True}}
        assert hook_registry.has_broad_after_hook is True

    def test_after_hook_string_tool(self) -> None:
        """register_after_hook with tools as a single string."""
        from app.services.composio.hooks.registry import hook_registry

        @register_after_hook(tools="MY_TOOL")
        def single_tool_after(tool: str, toolkit: str, response: Any) -> Any:
            return {"single": True}

        result = hook_registry.execute_after_hooks("MY_TOOL", "KIT", _ENVELOPE)
        assert result == {**_ENVELOPE, "data": {"single": True}}

    def test_schema_modifier_string_toolkit(self) -> None:
        """register_schema_modifier with toolkits as a string."""
        from app.services.composio.hooks.registry import hook_registry

        @register_schema_modifier(toolkits="TWITTER")
        def twitter_kit_modifier(tool: str, toolkit: str, schema: Any) -> Any:
            schema.description += " [twitter_kit]"
            return schema

        s = _make_tool_schema()
        result = hook_registry.execute_schema_modifiers("ANY_TOOL", "TWITTER", s)
        assert "[twitter_kit]" in result.description

    def test_schema_modifier_string_tool(self) -> None:
        """register_schema_modifier with tools as a single string."""
        from app.services.composio.hooks.registry import hook_registry

        @register_schema_modifier(tools="SINGLE_TOOL")
        def single_modifier(tool: str, toolkit: str, schema: Any) -> Any:
            schema.description += " [single]"
            return schema

        s = _make_tool_schema()
        result = hook_registry.execute_schema_modifiers("SINGLE_TOOL", "KIT", s)
        assert "[single]" in result.description

    def test_schema_modifier_no_filter_runs_for_all(self) -> None:
        """register_schema_modifier with no tools/toolkits runs for everything."""
        from app.services.composio.hooks.registry import hook_registry

        @register_schema_modifier()
        def universal_modifier(tool: str, toolkit: str, schema: Any) -> Any:
            schema.description += " [universal]"
            return schema

        s = _make_tool_schema()
        result = hook_registry.execute_schema_modifiers("ANY", "ANY", s)
        assert "[universal]" in result.description

    def test_after_hook_no_filter_runs_for_all(self) -> None:
        """register_after_hook with no tools/toolkits runs for everything."""
        from app.services.composio.hooks.registry import hook_registry

        @register_after_hook()
        def universal_after(tool: str, toolkit: str, response: Any) -> Any:
            return {"universal": True}

        result = hook_registry.execute_after_hooks("ANY", "ANY", _ENVELOPE)
        assert result == {**_ENVELOPE, "data": {"universal": True}}
        assert hook_registry.has_broad_after_hook is True

    def test_before_hook_string_toolkit(self) -> None:
        """register_before_hook with toolkits as a single string."""
        from app.services.composio.hooks.registry import hook_registry

        @register_before_hook(toolkits="REDDIT")
        def reddit_kit_hook(
            tool: str, toolkit: str, params: ToolExecuteParams
        ) -> ToolExecuteParams:
            params["arguments"]["reddit_kit"] = True
            return params

        p = _make_params()
        result = hook_registry.execute_before_hooks("ANY", "REDDIT", p)
        assert result["arguments"]["reddit_kit"] is True

    def test_before_hook_string_tool(self) -> None:
        """register_before_hook with tools as a single string."""
        from app.services.composio.hooks.registry import hook_registry

        @register_before_hook(tools="SINGLE")
        def single_hook(tool: str, toolkit: str, params: ToolExecuteParams) -> ToolExecuteParams:
            params["arguments"]["single"] = True
            return params

        p = _make_params()
        result = hook_registry.execute_before_hooks("SINGLE", "KIT", p)
        assert result["arguments"]["single"] is True


# ============================================================================
# 18. Reddit and Twitter after-hook exception paths
# ============================================================================


class TestRedditTwitterAfterHookExceptions:
    """Cover exception branches in Reddit/Twitter after-execute hooks."""

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_reddit_post_detail_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_post_detail_after_hook

        mock_writer.side_effect = RuntimeError("broken")
        response = _make_response({"data": {"id": "p1"}})
        result = reddit_post_detail_after_hook("REDDIT_RETRIEVE_REDDIT_POST", "REDDIT", response)
        assert isinstance(result, dict)

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_reddit_comments_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_comments_after_hook

        mock_writer.side_effect = RuntimeError("broken")
        response = _make_listing_response([{}, {"data": {"children": []}}])
        result = reddit_comments_after_hook("REDDIT_RETRIEVE_POST_COMMENTS", "REDDIT", response)
        # On exception, returns response.get("data") which is the list
        assert isinstance(result, list)

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_reddit_content_created_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import (
            reddit_content_created_after_hook,
        )

        mock_writer.side_effect = RuntimeError("broken")
        response = _make_response({"id": "new"})
        result = reddit_content_created_after_hook("REDDIT_CREATE_REDDIT_POST", "REDDIT", response)
        assert isinstance(result, dict)

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_reddit_content_before_hook_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_content_before_hook

        mock_writer.side_effect = RuntimeError("broken")
        params = _make_params({"subreddit": "test"})
        result = reddit_content_before_hook("REDDIT_CREATE_REDDIT_POST", "REDDIT", params)
        assert result is params

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_reddit_delete_before_hook_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_delete_before_hook

        mock_writer.side_effect = RuntimeError("broken")
        params = _make_params({})
        result = reddit_delete_before_hook("REDDIT_DELETE_REDDIT_POST", "REDDIT", params)
        assert result is params

    @patch("app.services.composio.hooks.reddit_hooks.current_stream_writer")
    def test_reddit_retrieve_before_hook_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.reddit_hooks import reddit_retrieve_before_hook

        mock_writer.side_effect = RuntimeError("broken")
        params = _make_params({})
        result = reddit_retrieve_before_hook("REDDIT_RETRIEVE_REDDIT_POST", "REDDIT", params)
        assert result is params

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_twitter_create_post_before_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_create_post_before_hook,
        )

        mock_writer.side_effect = RuntimeError("broken")
        params = _make_params({"text": "Test"})
        result = twitter_create_post_before_hook("TWITTER_CREATION_OF_A_POST", "TWITTER", params)
        assert result is params

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_twitter_search_before_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import twitter_search_before_hook

        mock_writer.side_effect = RuntimeError("broken")
        params = _make_params({"query": "test"})
        result = twitter_search_before_hook("TWITTER_RECENT_SEARCH", "TWITTER", params)
        assert result is params

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_twitter_user_lookup_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_user_lookup_after_hook,
        )

        mock_writer.side_effect = RuntimeError("broken")
        response = _make_response({"data": {"id": "u1"}})
        result = twitter_user_lookup_after_hook(
            "TWITTER_USER_LOOKUP_BY_USERNAME", "TWITTER", response
        )
        assert isinstance(result, dict)

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_twitter_timeline_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import twitter_timeline_after_hook

        mock_writer.side_effect = RuntimeError("broken")
        response = _make_response({"data": [], "includes": {}})
        result = twitter_timeline_after_hook(
            "TWITTER_USER_HOME_TIMELINE_BY_USER_ID", "TWITTER", response
        )
        assert isinstance(result, dict)

    @patch("app.services.composio.hooks.twitter_hooks.current_stream_writer")
    def test_twitter_followers_exception(self, mock_writer: MagicMock) -> None:
        from app.services.composio.hooks.twitter_hooks import twitter_followers_after_hook

        mock_writer.side_effect = RuntimeError("broken")
        response = _make_response({"data": []})
        result = twitter_followers_after_hook("TWITTER_FOLLOWERS_BY_USER_ID", "TWITTER", response)
        assert isinstance(result, dict)

    def test_a_malformed_created_post_passes_through_raw(self) -> None:
        from app.services.composio.hooks.twitter_hooks import (
            twitter_post_created_after_hook,
        )

        response = _make_response({"data": {"text": "no id"}})
        result = twitter_post_created_after_hook("TWITTER_CREATION_OF_A_POST", "TWITTER", response)
        assert result == {"data": {"text": "no id"}}
