"""The contract every Composio custom tool has to satisfy to work at all.

75 custom tools across 23 toolkits are registered by decorator, and the SDK
validates almost nothing about them at registration time. Each invariant below
fails the same way in production — the tool registers, appears in the model's
tool list, gets called, and returns something useless — so none of them
announces itself as a bug. They are cheap to check once, over every tool, here.

Registration needs no credentials and no network: the client is constructed with
a throwaway key and the decorator only records the function.
"""

from __future__ import annotations

from collections.abc import Iterator
import importlib
import inspect
import json
from pathlib import Path
import pkgutil
import re
from typing import cast

from composio import Composio
from langchain_core.tools import BaseTool
import pytest
from scripts.sync_composio_tools import PinnedToolkit, pinned_toolkit

from app.agents import prompts
from app.agents.tools.execute.effect import voices_write_intent, writes_to_an_app
from app.agents.tools.execute.resolver import ResolvedTool
from app.config.oauth_config import OAUTH_INTEGRATIONS
from app.constants.hil import COMPOSIO_CUSTOM_READ_TOOLS
from app.constants.hil_tool_names import NAME_RULES, name_rule
from app.constants.skills import BUILTIN_SKILLS_DIRNAME, SKILLS_PACKAGE_DIRNAME
from app.models.execute_models import ToolEffect
from app.models.mcp_config import ComposioConfig
from app.services.composio.custom_tools.registry import CustomToolsRegistry
from app.services.composio.langchain_composio_service import ComposioClient, LangchainProvider
from app.services.hil.declared_effect import declared_effect

# Imported for its side effect: app.patches installs the custom-tool schema
# patches at import time, and the contracts asserted below depend on them.
importlib.import_module("app.patches")


#: The signature the SDK calls a toolkit-bound custom tool with
#: (``CustomTool.invoke_trusted``). A tool declaring anything else raises a
#: TypeError at call time, long after registration reported success.
REQUIRED_PARAMS = ["request", "execute_request", "auth_credentials"]


@pytest.fixture(scope="module")
def registered() -> tuple[dict, CustomToolsRegistry]:
    """Every custom tool the app registers, and the registry that did it."""
    client = cast(
        "ComposioClient",
        Composio(api_key="test-key-not-real"),  # pragma: allowlist secret
    )
    registry = CustomToolsRegistry()
    registry.initialize(client)
    return client.tools._custom_tools.custom_tools_registry, registry


class TestNoToolIsAsync:
    def test_every_custom_tool_is_a_sync_function(self, registered):
        """An async custom tool silently returns an un-awaited coroutine as success; the SDK's async guard covers only the tool-router path, not custom_tool."""
        tools, _ = registered

        offenders = [slug for slug, tool in tools.items() if inspect.iscoroutinefunction(tool.f)]

        assert offenders == [], (
            "these custom tools are async; they will return an un-awaited "
            f"coroutine as a successful result: {offenders}"
        )

    def test_no_tool_returns_an_awaitable_by_being_a_partial_of_one(self, registered):
        """Same corruption, one indirection further out."""
        tools, _ = registered

        offenders = [
            slug
            for slug, tool in tools.items()
            if inspect.isawaitable(getattr(tool.f, "func", None))
            or inspect.iscoroutinefunction(getattr(tool.f, "func", None))
        ]

        assert offenders == []


class TestSignatures:
    def test_every_toolkit_tool_takes_the_parameters_the_sdk_passes(self, registered):
        """A wrong parameter name raises TypeError only when a user triggers the tool, never at registration or in CI."""
        tools, _ = registered
        wrong = {}

        for slug, tool in tools.items():
            if tool.toolkit is None:
                continue
            params = list(inspect.signature(tool.f).parameters)
            if params != REQUIRED_PARAMS:
                wrong[slug] = params

        assert wrong == {}, f"custom tools with a signature the SDK cannot call: {wrong}"

    def test_every_tool_declares_a_request_model(self, registered):
        """Without a request model, nothing validates the LLM's arguments before they reach the provider."""
        tools, _ = registered

        assert [slug for slug, tool in tools.items() if tool.request_model is None] == []


class TestRegistryAgreesWithReality:
    def test_every_declared_tool_name_actually_registered(self, registered):
        """A declared slug that drifts from its decorated function is requested forever and never found, losing that action with no error."""
        tools, registry = registered
        declared = {
            name
            for toolkit, _ in registry._toolkit_registrations()
            for name in registry.get_tool_names(toolkit)
        }

        assert declared - set(tools) == set(), (
            f"declared but never registered: {sorted(declared - set(tools))}"
        )

    def test_every_registered_tool_is_declared(self, registered):
        """The reverse drift: a registered tool absent from its toolkit's list is dead weight, never offered to any model."""
        tools, registry = registered
        declared = {
            name
            for toolkit, _ in registry._toolkit_registrations()
            for name in registry.get_tool_names(toolkit)
        }

        assert set(tools) - declared == set(), (
            f"registered but never offered: {sorted(set(tools) - declared)}"
        )

    def test_no_slug_is_claimed_by_two_toolkits(self, registered):
        """A duplicate slug silently replaces the earlier tool; which toolkit's action survives depends on registration order."""
        _, registry = registered
        seen: dict[str, str] = {}
        clashes: dict[str, tuple[str, str]] = {}

        for toolkit, _ in registry._toolkit_registrations():
            for name in registry.get_tool_names(toolkit):
                if name in seen:
                    clashes[name] = (seen[name], toolkit)
                seen[name] = toolkit

        assert clashes == {}, f"slug claimed by two toolkits: {clashes}"

    def test_every_configured_toolkit_registered_something(self, registered):
        """A toolkit whose register function returns nothing silently connects with no custom tools."""
        _, registry = registered

        empty = [
            toolkit
            for toolkit, _ in registry._toolkit_registrations()
            if not registry.get_tool_names(toolkit)
        ]

        assert empty == [], f"toolkits that registered no custom tools: {empty}"

    def test_a_registry_nobody_initialized_says_so(self):
        assert CustomToolsRegistry().is_initialized is False

    def test_initialization_is_idempotent(self, registered):
        """Re-registering on repeat initialization would collide slugs with themselves and drift the count upward."""
        tools, registry = registered
        before = len(tools)

        registry.initialize(registry._composio)

        assert len(tools) == before


#: Every app with a reviewed ask-first list: its name, its config, and the list.
REVIEWED: list[tuple[ComposioConfig, list[str]]] = [
    (each.composio_config, each.destructive_tools)
    for each in OAUTH_INTEGRATIONS
    if each.composio_config is not None and each.destructive_tools is not None
]


#: Apps that opened with tools they had renamed: the check fails for each without the fix.
OPENED_WITH_OLD_NAMES = {"MICROSOFT_TEAMS", "NOTION", "GOOGLEDOCS", "GOOGLETASKS", "LINEAR"}
BUILTIN_SKILLS_DIR = (
    Path(prompts.__path__[0]).parent / SKILLS_PACKAGE_DIRNAME / BUILTIN_SKILLS_DIRNAME
)


def _instructions() -> Iterator[tuple[str, str]]:
    """Yield every prompt and builtin skill the model reads, each with where it is written."""
    for module in pkgutil.iter_modules(prompts.__path__):
        written = vars(importlib.import_module(f"{prompts.__name__}.{module.name}"))
        yield from ((module.name, each) for each in written.values() if isinstance(each, str))
    for page in sorted(BUILTIN_SKILLS_DIR.rglob("*.md")):
        yield page.relative_to(BUILTIN_SKILLS_DIR).as_posix(), page.read_text()


class TestNamedToolsExist:
    """A tool renamed by its app leaves its old name in our lists, where it silently does nothing.

    On the ask-first list the new name then runs unasked; among those an app opens with, the app
    starts without the tool and has to search for it.
    """

    @pytest.fixture(scope="class")
    def pinned(self) -> dict[str, PinnedToolkit]:
        fixture = Path(__file__).parents[2] / "fixtures" / "composio_catalogue.json"
        return cast("dict[str, PinnedToolkit]", json.loads(fixture.read_text()))

    @pytest.mark.parametrize(
        ("config", "asks_first"), REVIEWED, ids=lambda v: getattr(v, "toolkit", "")
    )
    def test_every_listed_tool_exists_at_the_pinned_version(
        self,
        config: ComposioConfig,
        asks_first: list[str],
        pinned: dict[str, PinnedToolkit],
        registered: tuple[dict, CustomToolsRegistry],
    ) -> None:
        catalogue = pinned[config.toolkit.upper()]
        assert catalogue["version"] == config.toolkit_version, (
            "the pinned version changed: run scripts/sync_composio_tools.py, then review the "
            "app's ask-first list against the tools it added or renamed"
        )
        ours, _ = registered
        assert [name for name in asks_first if name not in {*catalogue["tools"], *ours}] == []
        assert catalogue["unreviewed"] == [], (
            "hil_tool_names.py decides new tools by their names: put each it would wrongly let "
            "through on the app's ask-first list, then empty unreviewed"
        )

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("config", "asks_first"), REVIEWED, ids=lambda v: getattr(v, "toolkit", "")
    )
    def test_every_tool_is_listed_or_falls_under_a_rule_that_says_why(
        self,
        config: ComposioConfig,
        asks_first: list[str],
        pinned: dict[str, PinnedToolkit],
        registered: tuple[dict, CustomToolsRegistry],
    ) -> None:
        toolkit = config.toolkit.upper()
        _, registry = registered
        tools = {*pinned[toolkit]["tools"], *registry.get_tool_names(toolkit)}
        unknown = tools - {*asks_first} - COMPOSIO_CUSTOM_READ_TOOLS
        assert {tool for tool in unknown if name_rule(toolkit, tool) is None} == set(), (
            "no rule knows what these write, so each call asks: list the ones that reach people, "
            "open access, delete for good or pay in hil_destructive_tools.py, and give the others "
            "a rule with its reason in hil_tool_names.py"
        )

    @pytest.mark.parametrize(
        ("config", "asks_first"), REVIEWED, ids=lambda v: getattr(v, "toolkit", "")
    )
    def test_no_tool_that_asks_is_named_like_a_read(
        self, config: ComposioConfig, asks_first: list[str]
    ) -> None:
        """A listed write that a reading rule fits shows the rule would wave its like through."""
        rules = {tool: name_rule(config.toolkit, tool) for tool in asks_first}
        assert [tool for tool, rule in rules.items() if rule and "only reads" in rule.why] == []

    def test_every_rule_decides_some_tool(self, pinned: dict[str, PinnedToolkit]) -> None:
        used = {name_rule(app, tool) for app, each in pinned.items() for tool in each["tools"]}
        assert [rule.why for rule in NAME_RULES if rule not in used] == []

    def test_a_tool_an_app_gains_waits_for_a_review_until_somebody_clears_it(self) -> None:
        reviewed: PinnedToolkit = {"version": "1", "tools": ["A", "B"], "unreviewed": []}

        gained = pinned_toolkit(reviewed, "2", ["B", "C"])
        assert gained == {"version": "2", "tools": ["B", "C"], "unreviewed": ["C"]}
        # Running the script again is no review.
        assert pinned_toolkit(gained, "3", ["B", "C", "D"])["unreviewed"] == ["C", "D"]
        assert pinned_toolkit(None, "1", ["A"])["unreviewed"] == ["A"]

    @pytest.mark.parametrize(
        ("config", "opens_with"),
        [
            pytest.param(
                each.composio_config,
                each.subagent_config.auto_bind_tools,
                id=each.composio_config.toolkit,
                marks=[pytest.mark.regression]
                if each.composio_config.toolkit.upper() in OPENED_WITH_OLD_NAMES
                else [],
            )
            for each in OAUTH_INTEGRATIONS
            if each.composio_config is not None
            and each.subagent_config is not None
            and each.subagent_config.auto_bind_tools is not None
        ],
    )
    def test_every_tool_an_app_opens_with_exists_at_the_pinned_version(
        self,
        config: ComposioConfig,
        opens_with: list[str],
        pinned: dict[str, PinnedToolkit],
        registered: tuple[dict, CustomToolsRegistry],
    ) -> None:
        ours, _ = registered
        there = {*pinned[config.toolkit.upper()]["tools"], *ours}
        assert [name for name in opens_with if name not in there] == []

    @pytest.mark.regression
    def test_every_tool_a_prompt_or_skill_names_exists_at_the_pinned_version(
        self,
        pinned: dict[str, PinnedToolkit],
        registered: tuple[dict, CustomToolsRegistry],
    ) -> None:
        ours, _ = registered
        there = {*ours, *(tool for app in pinned.values() for tool in app["tools"])}
        events = {
            trigger.slug for each in OAUTH_INTEGRATIONS for trigger in each.associated_triggers
        }
        an_apps = re.compile(rf"\b(?:{'|'.join(pinned)})(?:_[A-Z0-9]+)+\b")

        dead = {
            (where, name)
            for where, text in _instructions()
            for name in an_apps.findall(text)
            if name not in there | events
        }

        assert dead == set()


class TestReadsAreDeclared:
    """The SDK tags every custom tool [], which reads as a write, so a read-only run was refused them all."""

    @pytest.fixture(scope="class")
    def wrapped(self, registered: tuple[dict, CustomToolsRegistry]) -> dict[str, BaseTool]:
        tools, _ = registered
        provider = LangchainProvider()
        return {
            slug: provider.wrap_tool(tool.info, lambda slug, arguments: {})
            for slug, tool in tools.items()
        }

    def test_every_declared_read_is_a_registered_tool(self, wrapped: dict[str, BaseTool]) -> None:
        assert set(wrapped) >= COMPOSIO_CUSTOM_READ_TOOLS

    @pytest.mark.regression
    async def test_a_read_only_run_may_call_every_declared_read(
        self, wrapped: dict[str, BaseTool]
    ) -> None:
        refused = [
            slug
            for slug in sorted(COMPOSIO_CUSTOM_READ_TOOLS)
            if await writes_to_an_app(ResolvedTool(slug, wrapped[slug], is_integration=True))
        ]
        assert refused == []

    def test_every_other_custom_tool_stays_a_write_and_says_so(
        self, wrapped: dict[str, BaseTool]
    ) -> None:
        """A new read left out of the set fails here, as nothing in its text names a write."""
        others = {
            slug: tool for slug, tool in wrapped.items() if slug not in COMPOSIO_CUSTOM_READ_TOOLS
        }
        assert {declared_effect(tool) for tool in others.values()} == {ToolEffect.WRITE}
        silent = [
            slug
            for slug, tool in others.items()
            if not voices_write_intent(tool.name, tool.description)
        ]
        assert silent == []
