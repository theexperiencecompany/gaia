"""Unit tests for the tool registry (DynamicToolDict, ToolCategory, ToolRegistry)."""

from collections.abc import Mapping
from typing import ClassVar
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.tools import BaseTool
import pytest

from app.agents.tools.core.registry import (
    CategoryOptions,
    CategoryRisk,
    DynamicToolDict,
    Tool,
    ToolCategory,
    ToolRegistry,
)
from app.config.settings import settings
from app.constants import hil as hil_constants
from app.constants.agents import PLAYBOOK_TOOL_NAMES
from app.models.execute_models import ToolEffect
from app.services.hil.declared_effect import declared_effect
from shared.py.wide_events import log
from tests.helpers import present


def _make_mock_tool(name: str) -> BaseTool:
    """Create a minimal mock BaseTool with the given name."""
    tool = MagicMock(spec=BaseTool)
    tool.name = name
    tool.metadata = None
    return tool


def _placement(category: ToolCategory) -> dict[str, object]:
    """Every placement/visibility flag a category carries, as one comparable dict."""
    return {
        "space": category.space,
        "require_integration": category.require_integration,
        "integration_name": category.integration_name,
        "is_delegated": category.is_delegated,
        "internal": category.internal,
    }


#: What a category gets when it passes no CategoryOptions at all.
_DEFAULT_PLACEMENT: dict[str, object] = {
    "space": "general",
    "require_integration": False,
    "integration_name": None,
    "is_delegated": False,
    "internal": False,
}

_UNDECLARED = CategoryRisk(read_tools=None)


class TestToolCategory:
    def test_add_tool(self):
        category = ToolCategory(name="test_cat")
        mock_tool = _make_mock_tool("my_tool")
        category.add_tool(mock_tool)

        assert len(category.tools) == 1
        assert category.tools[0].name == "my_tool"
        assert category.tools[0].tool is mock_tool
        # Defaults: not core, unclassified HIL risk.
        assert category.tools[0].is_core is False
        assert category.tools[0].destructive is None

    def test_add_tool_with_custom_name(self):
        category = ToolCategory(name="test_cat")
        mock_tool = _make_mock_tool("original_name")
        category.add_tool(mock_tool, name="custom_name")

        assert category.tools[0].name == "custom_name"

    def test_add_tools_bulk(self):
        category = ToolCategory(name="test_cat")
        tools = [_make_mock_tool(f"tool_{i}") for i in range(3)]
        category.add_tools(tools)

        assert len(category.tools) == 3

    def test_add_tools_classifies_destructive_by_membership(self):
        """A curated set classifies every tool by name membership; no set at all leaves the HIL risk unclassified (None) for the LLM classifier."""
        category = ToolCategory(name="test_cat")
        dangerous = _make_mock_tool("dangerous")
        safe = _make_mock_tool("safe")
        unclassified = _make_mock_tool("mystery")
        category.add_tools([dangerous, safe], destructive_tools={"dangerous"})
        category.add_tools([unclassified])

        by_name = {tool.name: tool.destructive for tool in category.tools}
        assert by_name == {"dangerous": True, "safe": False, "mystery": None}

    def test_add_tools_classifies_effect_by_read_set_membership(self):
        category = ToolCategory(name="test_cat")
        category.add_tools(
            [_make_mock_tool("list_x"), _make_mock_tool("delete_x")],
            read_tools=frozenset({"list_x"}),
        )
        category.add_tools([_make_mock_tool("mystery")])

        assert {tool.name: tool.effect for tool in category.tools} == {
            "list_x": ToolEffect.READ,
            "delete_x": ToolEffect.WRITE,
            "mystery": None,
        }

    def test_get_tool_objects_returns_base_tools(self):
        category = ToolCategory(name="test_cat")
        tools = [_make_mock_tool(f"tool_{i}") for i in range(2)]
        category.add_tools(tools)

        result = category.get_tool_objects()
        assert result == tools

    def test_get_core_tools_filters_correctly(self):
        category = ToolCategory(name="test_cat")
        core = _make_mock_tool("core_tool")
        non_core = _make_mock_tool("non_core_tool")
        category.add_tool(core, is_core=True)
        category.add_tool(non_core, is_core=False)

        core_tools = category.get_core_tools()
        assert len(core_tools) == 1
        assert core_tools[0].name == "core_tool"
        assert core_tools[0].is_core is True

    def test_category_metadata(self):
        category = ToolCategory(
            name="gmail",
            options=CategoryOptions(
                space="email",
                require_integration=True,
                integration_name="gmail",
                is_delegated=True,
            ),
        )
        assert category.name == "gmail"
        assert category.space == "email"
        assert category.require_integration is True
        assert category.integration_name == "gmail"
        assert category.is_delegated is True

    def test_empty_category_returns_empty_lists(self):
        category = ToolCategory(name="empty")
        assert category.get_tool_objects() == []
        assert category.get_core_tools() == []


class TestDynamicToolDict:
    def _make_registry_with_tools(self, tool_names: list[str]) -> ToolRegistry:
        registry = ToolRegistry()
        tools = [_make_mock_tool(n) for n in tool_names]
        registry._add_category("test", tools=tools, risk=_UNDECLARED)
        return registry

    def test_getitem_from_registry(self):
        registry = self._make_registry_with_tools(["search", "fetch"])
        dtd = DynamicToolDict(registry)

        result = dtd["search"]
        assert result.name == "search"

    def test_getitem_from_extra_tools(self):
        registry = self._make_registry_with_tools(["search"])
        dtd = DynamicToolDict(registry)
        handoff = _make_mock_tool("handoff")
        dtd.update({"handoff": handoff})

        assert dtd["handoff"] is handoff

    def test_getitem_extra_takes_precedence(self):
        registry = self._make_registry_with_tools(["overlap"])
        dtd = DynamicToolDict(registry)
        override = _make_mock_tool("overlap")
        dtd.update({"overlap": override})

        assert dtd["overlap"] is override

    def test_getitem_raises_key_error(self):
        registry = self._make_registry_with_tools(["search"])
        dtd = DynamicToolDict(registry)

        with pytest.raises(KeyError):
            dtd["nonexistent"]

    def test_len_counts_all(self):
        registry = self._make_registry_with_tools(["a", "b"])
        dtd = DynamicToolDict(registry)
        dtd.update({"c": _make_mock_tool("c")})

        assert len(dtd) == 3

    def test_len_deduplicates_overlapping_keys(self):
        registry = self._make_registry_with_tools(["a", "b"])
        dtd = DynamicToolDict(registry)
        dtd.update({"a": _make_mock_tool("a")})

        assert len(dtd) == 2

    def test_iter_yields_all_keys(self):
        registry = self._make_registry_with_tools(["x", "y"])
        dtd = DynamicToolDict(registry)
        dtd.update({"z": _make_mock_tool("z")})

        assert set(dtd) == {"x", "y", "z"}

    @pytest.mark.regression
    def test_its_names_follow_the_registry_after_they_were_asked_for(self):
        """Regression: keys() was a copy, so an app activated later was not the executor's to load."""
        registry = self._make_registry_with_tools(["x"])
        dtd = DynamicToolDict(registry)
        dtd.update({"z": _make_mock_tool("z")})
        names = dtd.keys()

        registry._add_category("late", tools=[_make_mock_tool("y")], risk=_UNDECLARED)

        assert "y" in names
        assert set(names) == {"x", "y", "z"}

    def test_iter_no_duplicates(self):
        registry = self._make_registry_with_tools(["a"])
        dtd = DynamicToolDict(registry)
        dtd.update({"a": _make_mock_tool("a")})

        keys = list(dtd)
        assert keys == ["a"]

    def test_contains(self):
        registry = self._make_registry_with_tools(["search"])
        dtd = DynamicToolDict(registry)
        dtd.update({"handoff": _make_mock_tool("handoff")})

        assert "search" in dtd
        assert "handoff" in dtd
        assert "missing" not in dtd

    def test_keys_values_items(self):
        registry = self._make_registry_with_tools(["a"])
        dtd = DynamicToolDict(registry)
        dtd.update({"b": _make_mock_tool("b")})

        assert set(dtd.keys()) == {"a", "b"}
        assert len(list(dtd.values())) == 2
        assert len(list(dtd.items())) == 2

    def test_mapping_protocol(self):
        """DynamicToolDict satisfies the Mapping ABC."""
        registry = self._make_registry_with_tools(["t"])
        dtd = DynamicToolDict(registry)
        assert isinstance(dtd, Mapping)


class TestToolRegistry:
    def test_add_category(self):
        registry = ToolRegistry()
        tools = [_make_mock_tool("tool_a"), _make_mock_tool("tool_b")]
        registry._add_category(
            "my_cat", tools=tools, options=CategoryOptions(space="custom_space"), risk=_UNDECLARED
        )

        cat = registry.get_category("my_cat")
        assert cat is not None
        assert cat.space == "custom_space"
        assert len(cat.tools) == 2

    def test_add_category_with_core_tools(self):
        registry = ToolRegistry()
        core = [_make_mock_tool("core_1")]
        regular = [_make_mock_tool("reg_1")]
        registry._add_category("mixed", tools=regular, core_tools=core, risk=_UNDECLARED)

        cat = present(registry.get_category("mixed"))
        assert len(cat.tools) == 2
        core_tools = cat.get_core_tools()
        assert len(core_tools) == 1
        assert core_tools[0].name == "core_1"

    def test_core_tools_receive_the_hil_stamps_too(self):
        """_add_category calls add_tools twice (core_tools and tools); without stamping both, a destructive core tool would silently lose its stamp and stop asking for approval."""
        registry = ToolRegistry()
        registry._add_category(
            "mixed",
            core_tools=[_make_mock_tool("core_gated"), _make_mock_tool("core_plain")],
            tools=[_make_mock_tool("reg_dangerous")],
            risk=CategoryRisk(read_tools=None, destructive_tools={"reg_dangerous", "core_gated"}),
        )

        stamps = {t.name: t for t in present(registry.get_category("mixed")).tools}
        assert stamps["core_gated"].destructive is True
        assert stamps["core_plain"].destructive is False
        assert stamps["reg_dangerous"].destructive is True

    def test_core_tools_receive_the_effect_stamp_too(self):
        registry = ToolRegistry()
        registry._add_category(
            "mixed",
            core_tools=[_make_mock_tool("core_read")],
            tools=[_make_mock_tool("reg_write")],
            risk=CategoryRisk(read_tools=frozenset({"core_read"})),
        )

        tools = present(registry.get_category("mixed")).tools
        stamps = {"core_read": ToolEffect.READ, "reg_write": ToolEffect.WRITE}
        assert {t.name: t.effect for t in tools} == stamps
        assert {t.name: declared_effect(t.tool) for t in tools} == stamps

    def test_a_read_tool_the_category_does_not_hold_fails_registration(self):
        """A typo would otherwise demote a read tool to WRITE in silence."""
        registry = ToolRegistry()

        with pytest.raises(
            ValueError, match=r"cat: read_tools names no tool of the category: \['lsit_items'\]"
        ):
            registry._add_category(
                "cat",
                tools=[_make_mock_tool("list_items")],
                risk=CategoryRisk(read_tools=frozenset({"lsit_items"})),
            )

        assert registry.get_category("cat") is None

    def test_a_tool_both_read_and_destructive_fails_registration(self):
        registry = ToolRegistry()

        with pytest.raises(
            ValueError, match=r"cat: read_tools overlap destructive_tools: \['send'\]"
        ):
            registry._add_category(
                "cat",
                tools=[_make_mock_tool("send")],
                risk=CategoryRisk(read_tools=frozenset({"send"}), destructive_tools={"send"}),
            )

        assert registry.get_category("cat") is None

    def test_replacing_category_drops_stale_name_index(self):
        """Re-registering a category must evict its previous tools from the name index, or removed tools keep resolving to a dead category."""
        registry = ToolRegistry()
        registry._add_category("cat", tools=[_make_mock_tool("old_tool")], risk=_UNDECLARED)
        registry._add_category("cat", tools=[_make_mock_tool("new_tool")], risk=_UNDECLARED)

        assert registry.get_category_of_tool("old_tool") == "unknown"
        assert registry.get_tool_meta("old_tool") is None
        assert registry.get_category_of_tool("new_tool") == "cat"

    def test_get_category_returns_none_for_missing(self):
        registry = ToolRegistry()
        assert registry.get_category("nonexistent") is None

    def test_get_category_by_space(self):
        registry = ToolRegistry()
        registry._add_category(
            "cat1",
            tools=[_make_mock_tool("t1")],
            options=CategoryOptions(space="email"),
            risk=_UNDECLARED,
        )
        registry._add_category(
            "cat2",
            tools=[_make_mock_tool("t2")],
            options=CategoryOptions(space="todos"),
            risk=_UNDECLARED,
        )

        result = registry.get_category_by_space("email")
        assert result is not None
        assert result.name == "cat1"

    def test_get_category_by_space_returns_none(self):
        registry = ToolRegistry()
        assert registry.get_category_by_space("nonexistent") is None

    def test_get_tool_names(self):
        registry = ToolRegistry()
        registry._add_category(
            "cat1", tools=[_make_mock_tool("a"), _make_mock_tool("b")], risk=_UNDECLARED
        )
        registry._add_category("cat2", tools=[_make_mock_tool("c")], risk=_UNDECLARED)

        names = registry.get_tool_names()
        assert set(names) == {"a", "b", "c"}

    def test_get_tool_dict_returns_dynamic(self):
        registry = ToolRegistry()
        registry._add_category("cat", tools=[_make_mock_tool("t")], risk=_UNDECLARED)

        dtd = registry.get_tool_dict()
        assert isinstance(dtd, DynamicToolDict)
        assert "t" in dtd

    def test_get_category_of_tool(self):
        registry = ToolRegistry()
        registry._add_category("search", tools=[_make_mock_tool("web_search")], risk=_UNDECLARED)
        registry._add_category("memory", tools=[_make_mock_tool("store_memory")], risk=_UNDECLARED)

        assert registry.get_category_of_tool("web_search") == "search"
        assert registry.get_category_of_tool("store_memory") == "memory"
        assert registry.get_category_of_tool("unknown_tool") == "unknown"

    def test_get_all_tools_for_search_includes_delegated(self):
        registry = ToolRegistry()
        registry._add_category("cat1", tools=[_make_mock_tool("a")], risk=_UNDECLARED)
        registry._add_category(
            "cat2",
            tools=[_make_mock_tool("b")],
            options=CategoryOptions(is_delegated=True),
            risk=_UNDECLARED,
        )

        all_tools = registry.get_all_tools_for_search(include_delegated=True)
        names = [t.name for t in all_tools]
        assert "a" in names
        assert "b" in names

    def test_get_all_tools_for_search_excludes_delegated(self):
        registry = ToolRegistry()
        registry._add_category("cat1", tools=[_make_mock_tool("a")], risk=_UNDECLARED)
        registry._add_category(
            "cat2",
            tools=[_make_mock_tool("b")],
            options=CategoryOptions(is_delegated=True),
            risk=_UNDECLARED,
        )

        non_delegated = registry.get_all_tools_for_search(include_delegated=False)
        names = [t.name for t in non_delegated]
        assert "a" in names
        assert "b" not in names

    def test_get_core_categories(self):
        registry = ToolRegistry()
        registry._add_category("builtin", tools=[_make_mock_tool("a")], risk=_UNDECLARED)
        registry._add_category(
            "integration",
            tools=[_make_mock_tool("b")],
            options=CategoryOptions(require_integration=True),
            risk=_UNDECLARED,
        )

        core_cats = registry.get_core_categories()
        names = [c.name for c in core_cats]
        assert "builtin" in names
        assert "integration" not in names

    def test_get_all_category_objects_with_ignore(self):
        registry = ToolRegistry()
        registry._add_category("keep", tools=[_make_mock_tool("a")], risk=_UNDECLARED)
        registry._add_category("ignore", tools=[_make_mock_tool("b")], risk=_UNDECLARED)

        result = registry.get_all_category_objects(ignore_categories=["ignore"])
        assert "keep" in result
        assert "ignore" not in result


class TestToolWrapper:
    def test_tool_defaults_name_from_base_tool(self):
        base = _make_mock_tool("auto_name")
        tool = Tool(tool=base)
        assert tool.name == "auto_name"
        assert tool.is_core is False

    def test_tool_custom_name_override(self):
        base = _make_mock_tool("original")
        tool = Tool(tool=base, name="override", is_core=True)
        assert tool.name == "override"
        assert tool.is_core is True


# _initialize_categories() is exercised for real here (not stubbed like every
# other test via _patch_initialize_categories below), so its category metadata,
# integration flags, and HIL destructive-tool classification are actually asserted.

# name -> (space, require_integration, integration_name, is_delegated, internal)
_EXPECTED_CATEGORY_METADATA: dict[str, tuple[str, bool, str | None, bool, bool]] = {
    "search": ("general", False, None, False, False),
    "documents": ("general", False, None, False, False),
    "notifications": ("general", False, None, False, False),
    "account": ("general", False, None, False, False),
    "tracked_todos": ("tasks", False, None, False, False),
    "todos": ("todos", False, "todos", True, False),
    "reminders": ("general", False, None, False, False),
    "skills": ("skills", False, "skills", True, False),
    "workflows": ("general", False, None, False, False),
    "playbooks": ("general", False, None, False, False),
    "control": ("general", False, None, False, True),
    "support": ("general", False, None, False, False),
    "billing": ("general", False, None, False, False),
    "manual": ("general", False, None, False, False),
    "memory": ("general", False, None, False, False),
    "connectors": ("general", True, "connector", False, False),
    "integrations": ("general", False, None, False, False),
    "instructions": ("general", False, None, False, True),
    "development": ("general", False, None, False, True),
    "execute": ("general", False, None, False, True),
    "creative": ("general", False, None, False, False),
    "weather": ("general", False, None, False, False),
    "browser": ("general", False, None, False, False),
    "context": ("general", False, None, False, False),
    "desktop": ("desktop", False, None, False, False),
}

# The HIL-reviewed built-ins that must come out marked destructive,
# per the docstring on _initialize_categories.
_EXPECTED_DESTRUCTIVE_TOOL_NAMES = {
    "send_notification",
    "execute_workflow",
    "browser_submit",
    "delete_todo",
    "bulk_delete_todos",
    "delete_project",
}


#: Tools that ask the user in every HIL mode, including the always_allow default.
#: Standing-instruction writes are here because what the agent saves rides in every
#: later conversation: text planted in an email must never persist without a yes.
_EXPECTED_ALWAYS_GATE_TOOL_NAMES = {
    "approve_device_pairing",
    "disconnect_integration",
    "set_briefing_schedule",
    "set_selected_voice",
    "update_notification_settings",
    "update_preferences",
    "update_user_instructions",
    "update_integration_instructions",
    "set_approval_rule",
    "grant_standing_permission",
    "revoke_standing_permission",
    "publish_integration",
    "unpublish_integration",
    # Every drafted workflow is created by approving its draft.
    "create_drafted_workflow",
    # A skill's text rides in later runs like a saved instruction.
    "install_skill_from_github",
    "create_skill",
    "save_learned_skill",
    "update_skill",
}


#: The in-repo tools a read-only caller may run: every one only reads GAIA's or a
#: provider's state. Everything else registered by _initialize_categories is WRITE.
_EXPECTED_READ_TOOL_NAMES = {
    "web_search_tool",
    "fetch_webpages",
    "deep_research",
    "search_uploaded_files",
    "get_notifications",
    "get_notification_count",
    "get_notification_preferences",
    "search_notifications",
    "list_tracked_todos",
    "list_trigger_fields",
    "search_todo_context",
    "get_all_labels",
    "get_today_todos",
    "get_todo_statistics",
    "get_todos_by_label",
    "get_todos_summary",
    "get_upcoming_todos",
    "list_projects",
    "list_todos",
    "search_todos",
    "semantic_search_todos",
    "get_reminder_tool",
    "list_user_reminders_tool",
    "search_reminders_tool",
    "list_installed_skills",
    "get_workflow",
    "list_workflows",
    "search_triggers",
    "read_playbook",
    "read_run_record",
    "get_subscription_details",
    "read_manual",
    "get_journal",
    "read_memory_document",
    "search_conversations",
    "search_journal",
    "search_memory",
    "find_integrations",
    "list_devices",
    "get_user_instructions",
    "read",
    "grep",
    "query_json",
    "get_tool_schema",
    "create_flowchart",
    "get_weather",
    "gather_context",
    "list_windows",
    "read_clipboard",
}


@pytest.fixture(scope="module")
def initialized_registry() -> ToolRegistry:
    """Return a registry built by the real _initialize_categories() body, not the stub."""
    registry = ToolRegistry()
    registry._initialize_categories()
    return registry


@pytest.fixture(scope="module")
def expected_category_tool_names() -> dict[str, set[str]]:
    """Return expected tool-name membership per category, read from the same tool modules _initialize_categories() itself imports."""
    from app.agents.tools import (
        access_tool,
        account_tools,
        artifact_tool,
        browser_tools,
        coding,
        connector_tools,
        context_tool,
        desktop_tools,
        download_tool,
        file_tools,
        finish_task_tool,
        flowchart_tool,
        image_tool,
        inbox_desk_tools,
        instructions_tools,
        integration_account_tools,
        integration_tool,
        manual_tool,
        memory_tools,
        notification_tool,
        playbook_tools,
        reminder_tool,
        research_tool,
        skill_tools,
        subscription_tool,
        support_tool,
        todo_tool,
        tracked_todo_tools,
        weather_tool,
        webpage_tool,
        workflow_tool,
    )
    from app.agents.tools.execute import execute_tool, schema_tool

    return {
        "search": {
            webpage_tool.web_search_tool.name,
            webpage_tool.fetch_webpages.name,
            research_tool.deep_research.name,
            *(t.name for t in download_tool.tools),
        },
        "documents": {file_tools.search_uploaded_files.name},
        "notifications": {t.name for t in notification_tool.tools},
        "account": {t.name for t in account_tools.tools},
        "tracked_todos": {t.name for t in [*tracked_todo_tools.tools, *inbox_desk_tools.tools]},
        "todos": {t.name for t in todo_tool.tools},
        "reminders": {t.name for t in reminder_tool.tools},
        "skills": {t.name for t in skill_tools.tools},
        "workflows": {t.name for t in workflow_tool.tools},
        "playbooks": {t.name for t in playbook_tools.tools},
        "control": {finish_task_tool.finish_task.name},
        "support": {support_tool.create_support_ticket.name},
        "billing": {t.name for t in subscription_tool.tools},
        "manual": {t.name for t in manual_tool.tools},
        "memory": {t.name for t in memory_tools.tools},
        "connectors": {connector_tools.run_connector.name},
        "integrations": {
            t.name
            for t in [
                *integration_tool.tools,
                *integration_account_tools.tools,
                *access_tool.tools,
                connector_tools.define_connector,
            ]
        },
        "instructions": {t.name for t in instructions_tools.tools},
        "development": {t.name for t in coding.tools},
        "execute": {execute_tool.execute.name, schema_tool.get_tool_schema.name},
        "creative": {
            image_tool.generate_image.name,
            flowchart_tool.create_flowchart.name,
            artifact_tool.create_artifact.name,
        },
        "weather": {weather_tool.get_weather.name},
        "browser": {t.name for t in browser_tools.tools},
        "context": {context_tool.gather_context.name},
        "desktop": {t.name for t in desktop_tools.tools},
    }


class TestInitializeCategoriesReal:
    def test_category_names_match_expected_set(
        self,
        initialized_registry: ToolRegistry,
        expected_category_tool_names: dict[str, set[str]],
    ):
        # `initialized_registry` is module-scoped: `_initialize_categories()` runs
        # once, in whichever test runs first, and mutation testing only credits
        # that test — so every `_add_category(...)` invariant is asserted here.
        assert set(initialized_registry._categories.keys()) == set(
            _EXPECTED_CATEGORY_METADATA.keys()
        )
        for name, expected_tool_names in expected_category_tool_names.items():
            category = initialized_registry.get_category(name)
            assert category is not None
            assert {tool.name for tool in category.tools} == expected_tool_names

        destructive_names = {
            tool.name
            for category in initialized_registry._categories.values()
            for tool in category.tools
            if tool.destructive
        }
        assert destructive_names == _EXPECTED_DESTRUCTIVE_TOOL_NAMES

    @pytest.mark.parametrize("name", list(_EXPECTED_CATEGORY_METADATA.keys()))
    def test_category_metadata_matches_expected(
        self, initialized_registry: ToolRegistry, name: str
    ):
        space, require_integration, integration_name, is_delegated, internal = (
            _EXPECTED_CATEGORY_METADATA[name]
        )
        category = initialized_registry.get_category(name)

        assert category is not None
        assert category.space == space
        assert category.require_integration is require_integration
        assert category.integration_name == integration_name
        assert category.is_delegated is is_delegated
        assert category.internal is internal

    def test_no_tool_is_left_unclassified(self, initialized_registry: ToolRegistry):
        """HIL invariant from the docstring: every internal category passes an explicit destructive_tools set, so no tool from _initialize_categories should ever be left with destructive=None (unreviewed)."""
        all_tools = [
            tool
            for category in initialized_registry._categories.values()
            for tool in category.tools
        ]
        assert all_tools, "expected _initialize_categories to register tools"
        assert all(tool.destructive is not None for tool in all_tools)

    def test_destructive_tools_are_exactly_the_reviewed_set(
        self, initialized_registry: ToolRegistry
    ):
        destructive_names = {
            tool.name
            for category in initialized_registry._categories.values()
            for tool in category.tools
            if tool.destructive
        }
        assert destructive_names == _EXPECTED_DESTRUCTIVE_TOOL_NAMES

    def test_always_ask_tools_are_exactly_the_reviewed_set_and_all_registered(
        self, initialized_registry: ToolRegistry
    ):
        """A renamed tool would leave a dead name here and silently stop asking."""
        registered = {
            tool.name
            for category in initialized_registry._categories.values()
            for tool in category.tools
        }
        assert hil_constants.ALWAYS_ASK_TOOLS == _EXPECTED_ALWAYS_GATE_TOOL_NAMES
        assert registered >= hil_constants.ALWAYS_ASK_TOOLS

    @pytest.mark.parametrize("name", list(_EXPECTED_CATEGORY_METADATA.keys()))
    def test_category_tool_membership_matches_source_modules(
        self,
        initialized_registry: ToolRegistry,
        expected_category_tool_names: dict[str, set[str]],
        name: str,
    ):
        category = initialized_registry.get_category(name)
        assert category is not None
        assert {tool.name for tool in category.tools} == expected_category_tool_names[name]


# ---------------------------------------------------------------------------
# Helpers shared by async tests
# ---------------------------------------------------------------------------

_CORE_CATEGORY_NAMES = [
    "search",
    "documents",
    "notifications",
    "todos",
    "reminders",
    "skills",
    "workflows",
    "support",
    "memory",
    "filesystem",
    "integrations",
    "development",
    "creative",
    "weather",
    "context",
]


class TestSupportCategory:
    def test_a_self_hosted_registry_has_no_support_ticket_tool(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "selfhost")
        registry = ToolRegistry()
        registry._initialize_categories()

        assert registry.get_category("support") is None
        assert "create_support_ticket" not in registry.get_tool_names()


class TestBrowserCategory:
    def test_a_self_hosted_registry_has_no_browser_tool(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "selfhost")
        registry = ToolRegistry()
        registry._initialize_categories()

        assert registry.get_category("browser") is None
        assert "browser_open" not in registry.get_tool_names()


class TestBillingCategory:
    def test_billing_category_registers_the_subscription_tools(self):
        """A checkout link is inert until the user pays it, so nothing in the billing category may be marked destructive or the upgrade flow could trip HIL."""
        registry = ToolRegistry()
        registry._initialize_categories()

        category = registry.get_category("billing")
        assert category is not None
        assert sorted(tool.name for tool in category.tools) == [
            "create_upgrade_link",
            "get_subscription_details",
        ]
        assert all(tool.destructive is False for tool in category.tools)
        assert category.internal is False


class TestCoreInitializationContract:
    """The real initializer's HIL contract, pinned by name.

    These assertions are deliberately exact: a renamed/mangled category, a
    dropped tool list, or an uncurated destructive set would silently change
    which tools the executor can reach and how the HIL gate judges them.
    """

    def test_search_documents_and_notifications_register_expected_tools(self):
        registry = ToolRegistry()
        registry._initialize_categories()

        search = registry.get_category("search")
        documents = registry.get_category("documents")
        notifications = registry.get_category("notifications")
        assert search is not None
        assert documents is not None
        assert notifications is not None

        assert [tool.name for tool in search.tools] == [
            "web_search_tool",
            "fetch_webpages",
            "deep_research",
            "download",
        ]
        assert [tool.name for tool in documents.tools] == ["search_uploaded_files"]
        assert [tool.name for tool in notifications.tools] == [
            "get_notifications",
            "search_notifications",
            "get_notification_count",
            "mark_notifications_read",
            "send_notification",
            "get_notification_preferences",
        ]

    def test_every_initialized_tool_has_an_explicit_hil_classification(self):
        """No built-in tool may ship unclassified (destructive=None): the HIL gate would fall to the LLM classifier for code-reviewed tools."""
        registry = ToolRegistry()
        registry._initialize_categories()

        unclassified = [
            (category.name, tool.name)
            for category in registry.get_all_category_objects().values()
            for tool in category.tools
            if tool.destructive is None
        ]
        assert unclassified == []

        assert registry.is_tool_destructive("send_notification") is True
        assert registry.is_tool_destructive("web_search_tool") is False
        assert registry.is_tool_destructive("search_uploaded_files") is False

    def test_account_category_pins_the_forced_ask_settings_tools(self):
        """The account settings tools ask in every mode; manage_linked_account rides the argument gate instead and nothing here is destructive."""
        registry = ToolRegistry()
        registry._initialize_categories()

        category = registry.get_category("account")
        assert category is not None
        assert [tool.name for tool in category.tools] == [
            "update_notification_settings",
            "update_preferences",
            "set_selected_voice",
            "set_briefing_schedule",
            "manage_linked_account",
            "set_approval_rule",
            "grant_standing_permission",
            "revoke_standing_permission",
            "set_brief_rule",
            "remove_brief_rule",
            "list_brief_rules",
        ]
        assert {
            tool.name for tool in category.tools if tool.name in hil_constants.ALWAYS_ASK_TOOLS
        } == {
            "update_notification_settings",
            "update_preferences",
            "set_selected_voice",
            "set_briefing_schedule",
            "set_approval_rule",
            "grant_standing_permission",
            "revoke_standing_permission",
        }
        assert all(tool.destructive is False for tool in category.tools)

    def test_instructions_category_pins_both_saves_as_forced_ask(self):
        """What the agent saves rides in every later conversation, so both writers ask in every mode; the read does not."""
        registry = ToolRegistry()
        registry._initialize_categories()

        category = registry.get_category("instructions")
        assert category is not None
        assert {
            tool.name for tool in category.tools if tool.name in hil_constants.ALWAYS_ASK_TOOLS
        } == {
            "update_user_instructions",
            "update_integration_instructions",
        }
        assert all(tool.destructive is False for tool in category.tools)


def _patch_initialize_categories():
    """Return a patcher that replaces _initialize_categories with a lightweight stub, avoiding imports of all production tool modules.

    The stub registers exactly the categories listed in _CORE_CATEGORY_NAMES so tests can assert
    on category presence without pulling in tool dependencies.
    """

    def _stub_initialize(self: ToolRegistry):
        for cat_name in _CORE_CATEGORY_NAMES:
            self._add_category(
                cat_name, tools=[_make_mock_tool(f"{cat_name}_tool")], risk=_UNDECLARED
            )

    return patch.object(ToolRegistry, "_initialize_categories", _stub_initialize)


def _patch_index_category_tools():
    """Return a patcher that makes _index_category_tools a no-op coroutine."""
    return patch.object(
        ToolRegistry,
        "_index_category_tools",
        new_callable=lambda: lambda *_: AsyncMock(return_value=None),
    )


# ---------------------------------------------------------------------------
# Async tests
# ---------------------------------------------------------------------------


class TestToolRegistryAsync:
    async def test_setup_initializes_all_categories(self):
        """setup() must populate registry.categories with the expected structure."""
        registry = ToolRegistry()

        with _patch_initialize_categories():
            registry.setup()

        for name in _CORE_CATEGORY_NAMES:
            cat = registry.get_category(name)
            assert cat is not None, f"category '{name}' missing after setup()"
            assert isinstance(cat, ToolCategory)
            assert len(cat.tools) > 0, f"category '{name}' has no tools after setup()"

    async def test_setup_idempotent(self):
        """Calling setup() twice must not duplicate tools."""
        registry = ToolRegistry()

        with _patch_initialize_categories():
            registry.setup()
            counts_after_first = {
                name: len(present(registry.get_category(name)).tools)
                for name in _CORE_CATEGORY_NAMES
            }

            registry.setup()
            counts_after_second = {
                name: len(present(registry.get_category(name)).tools)
                for name in _CORE_CATEGORY_NAMES
            }

        # _initialize_categories replaces the dict entry each call, so counts
        # stay equal — duplicates would manifest as a larger count.
        assert counts_after_first == counts_after_second

    async def test_register_provider_tools_with_composio(self):
        """register_provider_tools() must store composio tools in the registry."""
        fake_tools = [_make_mock_tool("GMAIL_SEND"), _make_mock_tool("GMAIL_READ")]
        mock_composio_service = MagicMock()
        mock_composio_service.get_tools = AsyncMock(return_value=fake_tools)

        registry = ToolRegistry()

        with (
            patch(
                "app.agents.tools.core.registry.get_composio_service",
                return_value=mock_composio_service,
            ),
            patch.object(
                registry,
                "_index_category_tools",
                new=AsyncMock(return_value=None),
            ),
        ):
            category = await registry.register_provider_tools(
                toolkit_name="GMAIL",
                space_name="email",
            )

        assert category is not None
        tool_names = [t.name for t in category.tools]
        assert "GMAIL_SEND" in tool_names
        assert "GMAIL_READ" in tool_names
        assert len(category.tools) == 2
        mock_composio_service.get_tools.assert_awaited_once_with(
            tool_kit="GMAIL", exclude_tools=None
        )

    async def test_register_provider_tools_pins_placement_and_curated_risk(self):
        """A provider category is integration-gated, delegated to its subagent, and parked in the caller's space, and its HIL risk comes from the curated set for that toolkit, not an uncurated None."""
        fake_tools = [
            _make_mock_tool("GMAIL_SEND_EMAIL"),
            _make_mock_tool("GMAIL_FETCH_EMAILS"),
            _make_mock_tool("GMAIL_CREATE_FILTER"),
        ]
        mock_composio_service = MagicMock()
        mock_composio_service.get_tools = AsyncMock(return_value=fake_tools)

        registry = ToolRegistry()

        with (
            patch(
                "app.agents.tools.core.registry.get_composio_service",
                return_value=mock_composio_service,
            ),
            patch.object(registry, "_index_category_tools", new=AsyncMock(return_value=None)),
        ):
            category = await registry.register_provider_tools(
                toolkit_name="GMAIL",
                space_name="email",
            )

        assert _placement(category) == {
            "space": "email",
            "require_integration": True,
            "integration_name": "GMAIL",
            "is_delegated": True,
            "internal": False,
        }
        # GMAIL_SEND_EMAIL is on the toolkit's list, GMAIL_CREATE_FILTER asks by its name
        # and GMAIL_FETCH_EMAILS does not ask; None for either means "ask the classifier".
        assert {tool.name: tool.destructive for tool in category.tools} == {
            "GMAIL_SEND_EMAIL": True,
            "GMAIL_FETCH_EMAILS": False,
            "GMAIL_CREATE_FILTER": True,
        }

    async def test_register_provider_tools_skips_existing_category(self):
        """register_provider_tools() must not re-register an already-loaded toolkit."""
        registry = ToolRegistry()
        existing_tool = _make_mock_tool("EXISTING_TOOL")
        registry._add_category("GITHUB", tools=[existing_tool], risk=_UNDECLARED)

        mock_composio_service = MagicMock()
        mock_composio_service.get_tools = AsyncMock(return_value=[])

        # The early-return path fires before any composio import, so no patch needed.
        result = await registry.register_provider_tools(
            toolkit_name="GITHUB",
            space_name="github",
        )

        # Must return the existing category without calling get_tools
        assert result is registry.get_category("GITHUB")
        mock_composio_service.get_tools.assert_not_awaited()

    # load_user_mcp_tools tests were removed when the per-user MCP cache was deleted; MCP tools
    # now live in MCPClient and per-subagent builds read them live — coverage moved to
    # tests/integration/agents/test_subagent_handoff.py.


@pytest.mark.unit
class TestInitializeCategories:
    """The category map itself, which nothing asserted before.

    _initialize_categories is the single place every in-repo tool is bound
    to a category, and the category is what retrieval, the HIL risk gate and the
    frontend icon all key on. A registration silently dropped or renamed here
    makes a tool unreachable rather than broken, so nothing fails loudly.
    """

    @pytest.fixture
    def registry(self) -> ToolRegistry:
        registry = ToolRegistry()
        registry._initialize_categories()
        return registry

    #: One tool per category, so a dropped or renamed registration is caught.
    EXPECTED: ClassVar[dict[str, str]] = {
        "write_playbook": "playbooks",
        "read_playbook": "playbooks",
        "decline_playbook": "playbooks",
        "disable_playbook": "playbooks",
        "create_tracked_todo": "tracked_todos",
        "finish_task": "control",
    }

    def test_every_named_tool_lands_in_its_category(self, registry: ToolRegistry) -> None:
        for tool_name, category in self.EXPECTED.items():
            assert registry.get_category_of_tool(tool_name) == category, (
                f"{tool_name} must stay in the {category!r} category"
            )

    def test_the_playbook_category_holds_exactly_the_playbook_tools(
        self, registry: ToolRegistry
    ) -> None:
        names = {tool.name for tool in registry._categories["playbooks"].tools}

        assert names == set(PLAYBOOK_TOOL_NAMES)
        assert "read_run_record" in names

    def test_playbook_tools_are_curated_as_non_destructive(self, registry: ToolRegistry) -> None:
        """None sends a tool to the LLM risk classifier; an explicit empty set means curated non-destructive — writing a playbook has no side effect on user data, so it must be the latter."""
        for tool in registry._categories["playbooks"].tools:
            assert tool.destructive is False, (
                f"{tool.name} must be curated non-destructive, not left to the classifier"
            )


@pytest.mark.unit
class TestInitializedCategoryContract:
    """Every literal _initialize_categories hands to a category, pinned.

    The registry is built once at startup and nothing else re-derives these
    values, so a nulled space, a dropped is_delegated, a case-mangled
    integration_name or a lost tool list makes a tool land in the wrong
    space or vanish rather than break — no caller fails loudly.
    """

    @pytest.fixture
    def registry(self) -> ToolRegistry:
        registry = ToolRegistry()
        registry._initialize_categories()
        return registry

    #: category name -> the placement fields that differ from _DEFAULT_PLACEMENT.
    PLACEMENT_OVERRIDES: ClassVar[dict[str, dict[str, object]]] = {
        "search": {},
        "documents": {},
        "notifications": {},
        "account": {},
        "tracked_todos": {"space": "tasks"},
        "todos": {"space": "todos", "integration_name": "todos", "is_delegated": True},
        "reminders": {},
        "skills": {"space": "skills", "integration_name": "skills", "is_delegated": True},
        "workflows": {},
        "playbooks": {},
        "control": {"internal": True},
        "support": {},
        "billing": {},
        "manual": {},
        "memory": {},
        "connectors": {"require_integration": True, "integration_name": "connector"},
        "integrations": {},
        "instructions": {"internal": True},
        "development": {"internal": True},
        "execute": {"internal": True},
        "creative": {},
        "weather": {},
        "browser": {},
        "context": {},
        "desktop": {"space": "desktop"},
    }

    def test_every_tool_declares_its_effect_and_the_read_set_is_the_reviewed_one(
        self, registry: ToolRegistry
    ) -> None:
        all_tools = [tool for category in registry._categories.values() for tool in category.tools]
        assert all_tools, "expected _initialize_categories to register tools"
        assert all(tool.effect is not None for tool in all_tools)
        assert {
            tool.name for tool in all_tools if tool.effect is ToolEffect.READ
        } == _EXPECTED_READ_TOOL_NAMES

    def test_the_whole_category_placement_map_is_pinned(self, registry: ToolRegistry) -> None:
        expected = {
            name: {**_DEFAULT_PLACEMENT, **overrides}
            for name, overrides in self.PLACEMENT_OVERRIDES.items()
        }
        actual = {
            name: _placement(category)
            for name, category in registry.get_all_category_objects().items()
        }

        assert actual == expected

    def test_single_purpose_categories_hold_exactly_their_tools(
        self, registry: ToolRegistry
    ) -> None:
        """These categories are registered on one line each, so a dropped tools= argument leaves a silently empty category behind."""
        names = {
            name: {tool.name for tool in registry._categories[name].tools}
            for name in ("manual", "memory", "weather", "context", "execute")
        }

        assert names == {
            "manual": {"read_manual"},
            "memory": {
                "add_memory",
                "search_memory",
                "update_memory",
                "forget_memory",
                "search_journal",
                "search_conversations",
                "get_journal",
                "read_memory_document",
                "update_memory_document",
            },
            "weather": {"get_weather"},
            "context": {"gather_context"},
            "execute": {"execute", "get_tool_schema"},
        }

    def test_the_destructive_built_ins_are_stamped_alone(self, registry: ToolRegistry) -> None:
        """execute_workflow is the only irreversible built-in here; a mangled curated-set member would downgrade a tool that must stop at HIL to safe."""
        workflows = {
            tool.name: tool.destructive for tool in registry._categories["workflows"].tools
        }
        integrations = {
            tool.name: tool.destructive for tool in registry._categories["integrations"].tools
        }

        assert workflows == {
            "search_triggers": False,
            "create_workflow": False,
            # Always asks: the approval is the user confirming the draft.
            "create_drafted_workflow": False,
            "list_workflows": False,
            "get_workflow": False,
            "execute_workflow": True,
            "pause_workflow": False,
            "resume_workflow": False,
            "edit_workflow": False,
        }
        assert integrations == {
            "find_integrations": False,
            # The user's own sign-in is the consent; a custom server_url still asks (policy.py).
            "connect_integration": False,
            # A label on the user's own account; reversible, so it runs without asking.
            "rename_integration_account": False,
            # Which account is the default; reversible, so it runs without asking.
            "set_primary_integration_account": False,
            # Always asks: revoking the grant is undone only by signing in again.
            "disconnect_integration": False,
            # Saves a private connector and shows its card, the consent; the key is never handled here.
            "define_connector": False,
            # Read-only: says whether an app or site is signed in.
            "check_access": False,
            # Always asks: publishing puts the integration on the public marketplace.
            "publish_integration": False,
            # Always asks: taking a public listing down is a visible external change.
            "unpublish_integration": False,
            # Read-only device catalog lookup.
            "list_devices": False,
            # Emits the onboarding card; no mutation.
            "add_device": False,
            # Always asks, not destructive — surfaces the approve link.
            "approve_device_pairing": False,
            # Deliberately NEITHER destructive NOR always-ask: pairing the device IS
            # the grant. RCE surface with no HIL stop — gate expected to be added back
            # before this ships to production.
            "run_on_device": False,
        }

    def test_integrations_always_gate_set_is_exactly_the_forced_tools(
        self, registry: ToolRegistry
    ) -> None:
        """Dropping any forced tool silently removes the human gate on a security-sensitive action."""
        gated = {
            tool.name
            for tool in registry._categories["integrations"].tools
            if tool.name in hil_constants.ALWAYS_ASK_TOOLS
        }
        assert gated == {
            "approve_device_pairing",
            "disconnect_integration",
            "publish_integration",
            "unpublish_integration",
        }


@pytest.mark.unit
class TestAddCategoryWideEvent:
    """_add_category reports the category it just built on the wide event.

    The registry is assembled once at startup, so this is the only record of
    which space a category landed in and whether it replaced an earlier
    registration — the fields are read from production events, not from code.
    """

    def test_the_reported_category_matches_what_was_registered(self):
        registry = ToolRegistry()
        events: list[dict[str, object]] = []
        emitted: list[tuple[str, dict[str, object]]] = []

        with (
            patch.object(log, "set", lambda **kwargs: events.append(kwargs)),
            patch.object(log, "info", lambda message, **kwargs: emitted.append((message, kwargs))),
        ):
            registry._add_category(
                "logged",
                tools=[_make_mock_tool("regular")],
                core_tools=[_make_mock_tool("core")],
                options=CategoryOptions(space="custom_space"),
                risk=_UNDECLARED,
            )
            registry._add_category(
                "logged",
                tools=[_make_mock_tool("replacement")],
                options=CategoryOptions(space="custom_space"),
                risk=_UNDECLARED,
            )

        assert [event["tool_category"] for event in events] == [
            {
                "name": "logged",
                "space": "custom_space",
                "tools_in": 1,
                "core_tools_in": 1,
                "final_count": 2,
                "replacing": False,
                "prior_tools_count": 0,
            },
            {
                "name": "logged",
                "space": "custom_space",
                "tools_in": 1,
                "core_tools_in": 0,
                "final_count": 1,
                "replacing": True,
                "prior_tools_count": 2,
            },
        ]
        assert [kwargs["space"] for _, kwargs in emitted] == ["custom_space", "custom_space"]


@pytest.mark.unit
class TestAddCategoryOptions:
    """_add_category forwards its keyword options to ToolCategory and nothing else decides their defaults (mutation survivors 2026-08-28: the default values and the option keys were not pinned)."""

    def test_defaults_are_tool_category_defaults(self):
        registry = ToolRegistry()
        registry._add_category("bare", risk=_UNDECLARED)
        category = registry._categories["bare"]
        assert category.space == "general"
        assert category.require_integration is False
        assert category.integration_name is None
        assert category.is_delegated is False
        assert category.internal is False

    def test_every_option_lands_on_the_category(self):
        registry = ToolRegistry()
        registry._add_category(
            "full",
            options=CategoryOptions(
                space="productivity",
                require_integration=True,
                integration_name="gmail",
                is_delegated=True,
                internal=True,
            ),
            risk=_UNDECLARED,
        )
        category = registry._categories["full"]
        assert category.space == "productivity"
        assert category.require_integration is True
        assert category.integration_name == "gmail"
        assert category.is_delegated is True
        assert category.internal is True
