import asyncio
from collections.abc import ItemsView, Iterator, Mapping, Sequence, ValuesView
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast, override

from langchain_core.tools import BaseTool

from app.config.oauth_config import all_integrations
from app.config.settings import settings
from app.constants.browser import BROWSER_TOOL_CATEGORY, BrowserTool
from app.constants.catalog import CATALOG_WARMUP_CONCURRENCY
from app.constants.log_tags import LogTag
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider, providers
from app.models.execute_models import ToolEffect
from app.models.mcp_config import ComposioConfig, SubAgentConfig
from app.models.oauth_models import OAuthIntegration
from app.services.mcp.mcp_tools_service import RawToolMetadata, store_mcp_tools_batch
from shared.py.wide_events import log

if TYPE_CHECKING:
    from app.services.composio.composio_service import ComposioService


def get_composio_service() -> "ComposioService":
    """Resolve the Composio service at call time. Importing
    ``app.services.composio.composio_service`` at module level drags the
    Composio SDK, ``app.patches`` and every custom tool in behind it (~4s of
    import per process/xdist worker) into everything that merely imports the
    tool registry; the registry only needs the service inside the async
    provider-registration paths."""
    from app.services.composio.composio_service import (
        get_composio_service as _get_composio_service,
    )

    return _get_composio_service()


# Desktop-executed tools (screenshot, clipboard, ...) — discovery and binding
# are gated to desktop-app conversations in retrieval.py.
DESKTOP_TOOL_CATEGORY: str = "desktop"
DESKTOP_TOOL_SPACE: str = "desktop"


#: get_category_of_tool's answer for a tool no category holds.
UNKNOWN_TOOL_CATEGORY = "unknown"


class DynamicToolDict(Mapping[str, BaseTool]):
    """
    A dict-like wrapper that provides live access to the tool registry.

    This allows tools added to the registry after graph compilation
    to be accessible to the agent.
    """

    def __init__(self, registry: "ToolRegistry") -> None:
        self._registry = registry
        self._extra_tools: dict[str, BaseTool] = {}

    @override
    def __getitem__(self, key: str) -> BaseTool:
        # Check extra tools first (like activate_integration)
        if key in self._extra_tools:
            return self._extra_tools[key]
        # Then check registry
        tool_dict = self._registry._get_tool_dict_internal()
        if key in tool_dict:
            return tool_dict[key]
        raise KeyError(key)

    @override
    def __iter__(self) -> Iterator[str]:
        seen = set()
        for key in self._extra_tools:
            if key not in seen:
                seen.add(key)
                yield key
        for key in self._registry._get_tool_dict_internal():
            if key not in seen:
                seen.add(key)
                yield key

    @override
    def __len__(self) -> int:
        return len(
            set(self._extra_tools.keys()) | set(self._registry._get_tool_dict_internal().keys())
        )

    @override
    def __contains__(self, key: object) -> bool:
        return key in self._extra_tools or key in self._registry._get_tool_dict_internal()

    def update(self, other: dict[str, BaseTool]) -> None:
        """Add extra tools (like activate_integration) that aren't in the registry."""
        self._extra_tools.update(other)

    @override
    def values(self) -> ValuesView[BaseTool]:
        """Return all tool values for ToolNode initialization."""
        all_tools = dict(self._registry._get_tool_dict_internal())
        all_tools.update(self._extra_tools)
        return all_tools.values()

    @override
    def items(self) -> ItemsView[str, BaseTool]:
        """Return all (name, tool) pairs from the registry plus extras."""
        all_tools = dict(self._registry._get_tool_dict_internal())
        all_tools.update(self._extra_tools)
        return all_tools.items()


class _CatalogToolMeta:
    """Lightweight provider-tool metadata (name + description) used to index the
    Composio catalog at warmup *without* materializing a StructuredTool.

    Duck-types the ``.name``/``.description`` access that ``index_tools_to_store``
    needs, so it flows through the existing catalog indexing path. The executable
    StructuredTool is built lazily, per provider, in ``register_provider_tools``
    when that provider's subagent is first created.
    """

    __slots__ = ("description", "name")

    def __init__(self, name: str, description: str) -> None:
        self.name = name
        self.description = description


class Tool:
    """Simplified tool object that holds individual tool metadata."""

    def __init__(
        self,
        tool: BaseTool,
        name: str | None = None,
        is_core: bool = False,
        destructive: bool | None = None,
        effect: ToolEffect | None = None,
    ) -> None:
        self.tool = tool
        self.name = name or tool.name
        self.is_core = is_core
        # HIL destructive flag: None = unclassified (LLM classifier decides
        # later); True/False = reviewed (internal tools + curated slugs).
        self.destructive = destructive
        self.effect = effect


@dataclass(frozen=True)
class WholeCategory:
    """Every tool of a category, including tools added to it later."""


@dataclass(frozen=True)
class CategoryOptions:
    """Category-level placement and visibility metadata.

    Grouped so ``ToolCategory`` and ``ToolRegistry._add_category`` describe the
    same cluster of settings with one object instead of five parallel arguments.
    """

    space: str = "general"
    # True for integration-specific categories (Composio toolkits) that need
    # the user to have connected that integration; core built-in categories
    # leave it False. `get_core_categories` filters on this flag.
    require_integration: bool = False
    integration_name: str | None = None
    is_delegated: bool = False
    # Internal categories hold agent-only plumbing tools (sandbox, control
    # flow, instruction loading) that must never surface in the user-facing
    # tool/slash-command listings, but stay available to the executor.
    internal: bool = False
    # The agent's own turn machinery (finishing, the execute proxy): it reaches no user data of
    # its own, so a run answering a connected app's ask may use it though no app may call it.
    turn_machinery: bool = False
    # The tools an outside app (Connected apps) may call: named, or the whole category.
    # Empty by default, so a new category, or a new tool outside a named set, is unexposed.
    # Never a tool whose result reaches the user only as a chat card (dropped off the graph).
    external_tools: frozenset[str] | WholeCategory = frozenset()
    # What the consent page calls this category, for a person deciding whether to trust an app.
    consent_label: str | None = None

    def __post_init__(self) -> None:
        if self.internal and self.external_tools:
            raise ValueError("an internal category holds agent plumbing and exposes no tool")
        if self.external_tools and not self.require_integration and self.consent_label is None:
            raise ValueError("a category open to outside apps names itself in consent_label")

    def check(self, category: str, tool_names: set[str]) -> None:
        """Raise ValueError when external_tools names a tool the category does not hold."""
        if isinstance(self.external_tools, WholeCategory):
            return
        unknown = self.external_tools - tool_names
        if unknown:
            raise ValueError(
                f"{category}: external_tools names no tool of the category: {sorted(unknown)}"
            )


@dataclass(frozen=True)
class CategoryRisk:
    """Curated classification sets for a category's tools (see ``ToolCategory.add_tools``).

    Tools that ask in every HIL mode are ``ALWAYS_ASK_TOOLS`` (app.constants.hil).
    """

    read_tools: frozenset[str] | None
    destructive_tools: set[str] | None = None

    def check(self, category: str, tool_names: set[str]) -> None:
        """Raise ValueError on a read tool the category does not hold, or one also destructive."""
        if self.read_tools is None:
            return
        unknown = self.read_tools - tool_names
        if unknown:
            raise ValueError(
                f"{category}: read_tools names no tool of the category: {sorted(unknown)}"
            )
        overlap = self.read_tools & (self.destructive_tools or set())
        if overlap:
            raise ValueError(f"{category}: read_tools overlap destructive_tools: {sorted(overlap)}")


class ToolCategory:
    """Category that holds tools and category-level metadata."""

    def __init__(
        self,
        name: str,
        options: CategoryOptions | None = None,
    ) -> None:
        options = options or CategoryOptions()
        self.name = name
        self.space = options.space
        # True for integration-specific categories (Composio toolkits) that need
        # the user to have connected that integration; core built-in categories
        # leave it False. `get_core_categories` filters on this flag.
        self.require_integration = options.require_integration
        self.integration_name = options.integration_name
        self.is_delegated = options.is_delegated
        # Internal categories hold agent-only plumbing tools (sandbox, control
        # flow, instruction loading) that must never surface in the user-facing
        # tool/slash-command listings, but stay available to the executor.
        self.internal = options.internal
        self.turn_machinery = options.turn_machinery
        self.external_tools = options.external_tools
        self.consent_label = options.consent_label
        self.tools: list[Tool] = []

    def exposes(self, tool_name: str) -> bool:
        """Whether an outside app may call this category's tool."""
        return isinstance(self.external_tools, WholeCategory) or tool_name in self.external_tools

    def add_tool(
        self,
        tool: BaseTool,
        is_core: bool = False,
        name: str | None = None,
        destructive: bool | None = None,
        effect: ToolEffect | None = None,
    ) -> None:
        """Add a tool to this category."""
        self.tools.append(
            Tool(tool=tool, name=name, is_core=is_core, destructive=destructive, effect=effect)
        )

    def add_tools(
        self,
        tools: Sequence[BaseTool],
        is_core: bool = False,
        destructive_tools: set[str] | None = None,
        read_tools: frozenset[str] | None = None,
    ) -> None:
        """Add multiple tools to this category.

        ``destructive_tools`` and ``read_tools`` are curated sets of tool names: when
        provided, every tool is stamped by membership (so an empty set marks the whole
        category reviewed-safe, or all-write); when ``None`` the tools stay unclassified
        and the HIL LLM classifier, or the tool's own metadata, decides at gate time.
        """
        for tool in tools:
            destructive = None if destructive_tools is None else (tool.name in destructive_tools)
            effect = None
            if read_tools is not None:
                effect = ToolEffect.READ if tool.name in read_tools else ToolEffect.WRITE
            self.add_tool(tool, is_core=is_core, destructive=destructive, effect=effect)

    def get_tool_objects(self) -> list[BaseTool]:
        """Get the actual tool objects for binding."""
        return [tool.tool for tool in self.tools]

    def get_core_tools(self) -> list[Tool]:
        """Get only core tools from this category."""
        return [tool for tool in self.tools if tool.is_core]


class ToolInfo:
    """Metadata for a tool."""

    def __init__(self, tool: BaseTool, space: str) -> None:
        self.tool = tool
        self.space = space

    tool: BaseTool
    space: str


class ToolRegistry:
    """Modern tool registry with category-based organization."""

    def __init__(self) -> None:
        self._categories: dict[str, ToolCategory] = {}
        # name -> (category_name, Tool) index. Tool names are globally unique,
        # so this serves per-tool-call lookups without scanning every category.
        self._tools_by_name: dict[str, tuple[str, Tool]] = {}

    def setup(self) -> None:
        """Initialize and (re)register every tool category on this registry."""
        self._initialize_categories()

    def _add_category(
        self,
        name: str,
        tools: Sequence[BaseTool] | None = None,
        core_tools: Sequence[BaseTool] | None = None,
        options: CategoryOptions | None = None,
        *,
        risk: CategoryRisk,
    ) -> None:
        """Create and register a category; raise ValueError when its risk sets misname a tool.

        ``risk`` is the category's curated classification (see ``ToolCategory.add_tools``).
        Every in-repo category passes explicit sets (empty when none apply) so in-repo
        tools are never left unclassified; ``None`` is reserved for provider (Composio,
        custom MCP) tools that the HIL LLM classifier and their own metadata resolve.
        """
        options = options or CategoryOptions()
        space = options.space
        tool_names = {tool.name for tool in (*(core_tools or ()), *(tools or ()))}
        risk.check(name, tool_names)
        options.check(name, tool_names)
        replacing = name in self._categories
        prior_tools_count = len(self._categories[name].tools) if replacing else 0
        category = ToolCategory(
            name=name,
            options=options,
        )
        if core_tools:
            category.add_tools(
                core_tools,
                is_core=True,
                destructive_tools=risk.destructive_tools,
                read_tools=risk.read_tools,
            )
        if tools:
            category.add_tools(
                tools, destructive_tools=risk.destructive_tools, read_tools=risk.read_tools
            )
        self._categories[name] = category
        if replacing:
            # Drop the replaced category's entries so removed tools don't linger.
            self._tools_by_name = {k: v for k, v in self._tools_by_name.items() if v[0] != name}
        for registered in category.tools:
            self._tools_by_name[registered.name] = (name, registered)
        log.set(
            tool_category={
                "name": name,
                "space": space,
                "tools_in": len(tools) if tools else 0,
                "core_tools_in": len(core_tools) if core_tools else 0,
                "final_count": len(category.tools),
                "replacing": replacing,
                "prior_tools_count": prior_tools_count,
            }
        )
        log.info(
            f"{LogTag.TOOL} _add_category",
            category_name=name,
            space=space,
            tools_in=len(tools) if tools else 0,
            core_in=len(core_tools) if core_tools else 0,
            final=len(category.tools),
            replacing=replacing,
            prior_tools_count=prior_tools_count,
        )

    def _initialize_categories(self) -> None:
        """Initialize core tool categories. Provider tools are loaded lazily.

        The destructive built-ins are code-reviewed: ``send_notification`` (external
        delivery) and ``execute_workflow`` (autonomous run-now). Everything else is
        reversible / user-owned / read-only / sandbox-local and therefore safe.
        """

        # NOTE: Import tool modules lazily to avoid circular imports during app startup.
        from app.agents.tools import (
            access_tool,
            account_tools,
            artifact_tool,
            browser_tools,
            chat_tool,
            code_tool,
            context_tool,
            day_review_tools,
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
            timeline_tool,
            todo_tool,
            tracked_todo_tools,
            weather_tool,
            webpage_tool,
            workflow_tool,
        )

        self._add_category(
            "search",
            tools=[
                webpage_tool.web_search_tool,
                webpage_tool.fetch_webpages,
                research_tool.deep_research,
                *download_tool.tools,
            ],
            # download writes into the conversation's session workspace.
            options=CategoryOptions(
                external_tools=frozenset({"web_search_tool", "fetch_webpages", "deep_research"}),
                consent_label="Web search",
            ),
            risk=CategoryRisk(
                read_tools=frozenset({"web_search_tool", "fetch_webpages", "deep_research"}),
                destructive_tools=set(),
            ),
        )

        self._add_category(
            "documents",
            tools=[file_tools.search_uploaded_files],
            risk=CategoryRisk(
                read_tools=frozenset({"search_uploaded_files"}), destructive_tools=set()
            ),
        )

        self._add_category(
            "notifications",
            tools=[*notification_tool.tools],
            options=CategoryOptions(
                external_tools=WholeCategory(), consent_label="Your notifications"
            ),
            risk=CategoryRisk(
                read_tools=frozenset(
                    {
                        "get_notifications",
                        "get_notification_count",
                        "get_notification_preferences",
                        "search_notifications",
                    }
                ),
                destructive_tools={"send_notification"},
            ),
        )
        # Account-center mutations ask in every mode (ALWAYS_ASK_TOOLS); manage_linked_account
        # is argument-gated instead — see hil/policy.ARGUMENT_GATED_TOOLS.
        self._add_category(
            "account",
            tools=[*account_tools.tools],
            # Approval rules, standing permissions and linked accounts would let an
            # outside app widen its own access.
            options=CategoryOptions(
                external_tools=frozenset(
                    {
                        "set_briefing_schedule",
                        "set_selected_voice",
                        "update_notification_settings",
                        "update_preferences",
                    }
                ),
                consent_label="Your GAIA settings",
            ),
            risk=CategoryRisk(read_tools=frozenset(), destructive_tools=set()),
        )  # pragma: no mutate -- closing paren is whitespace-only (AST-equivalent)
        tracked_todo_reads = frozenset(
            {"list_tracked_todos", "list_trigger_fields", "search_todo_context"}
        )
        self._add_category(
            "tracked_todos",
            tools=[*tracked_todo_tools.tools, *inbox_desk_tools.tools, *day_review_tools.tools],
            # Reads only: a tracked todo's executor runs outlive a revoke and skip the ask turn.
            options=CategoryOptions(
                space="tasks", external_tools=tracked_todo_reads, consent_label="Your tracked tasks"
            ),
            risk=CategoryRisk(read_tools=tracked_todo_reads, destructive_tools=set()),
        )
        self._add_category(
            "todos",
            tools=[*todo_tool.tools],
            options=CategoryOptions(
                is_delegated=True,
                integration_name="todos",
                space="todos",
                external_tools=WholeCategory(),
                consent_label="Your todos",
            ),
            risk=CategoryRisk(
                read_tools=frozenset(
                    {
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
                    }
                ),
                destructive_tools={"delete_todo", "bulk_delete_todos", "delete_project"},
            ),
        )
        # A non-delegated category in the general space: activating "reminders" binds these, and
        # a search finds them without it.
        self._add_category(
            "reminders",
            tools=[*reminder_tool.tools],
            options=CategoryOptions(external_tools=WholeCategory(), consent_label="Your reminders"),
            risk=CategoryRisk(
                read_tools=frozenset(
                    {"get_reminder_tool", "list_user_reminders_tool", "search_reminders_tool"}
                ),
                destructive_tools=set(),
            ),
        )
        self._add_category(
            "skills",
            tools=skill_tools.tools,
            options=CategoryOptions(
                is_delegated=True,
                integration_name="skills",
                space="skills",
                # A skill is instructions GAIA's agent follows; writing one edits them.
                external_tools=frozenset({"list_installed_skills"}),
                consent_label="Your installed skills",
            ),
            risk=CategoryRisk(
                # Installing, creating and updating ask in every HIL mode (ALWAYS_ASK_TOOLS).
                read_tools=frozenset({"list_installed_skills"}),
                destructive_tools=set(),
            ),
        )

        # General tools - directly accessible by executor
        self._add_category(
            "workflows",
            tools=workflow_tool.tools,
            # create_workflow can end in a draft card the user confirms in the chat.
            options=CategoryOptions(
                external_tools=frozenset(
                    {
                        "edit_workflow",
                        "execute_workflow",
                        "get_workflow",
                        "list_workflows",
                        "pause_workflow",
                        "resume_workflow",
                        "search_triggers",
                    }
                ),
                consent_label="Your workflows",
            ),
            risk=CategoryRisk(
                read_tools=frozenset({"get_workflow", "list_workflows", "search_triggers"}),
                destructive_tools={"execute_workflow"},
            ),
        )
        self._add_category(
            "playbooks",
            tools=playbook_tools.tools,
            risk=CategoryRisk(
                read_tools=frozenset({"read_playbook", "read_run_record"}), destructive_tools=set()
            ),
        )
        self._add_category(
            "control",
            tools=[
                finish_task_tool.finish_task,
            ],
            options=CategoryOptions(internal=True, turn_machinery=True),
            risk=CategoryRisk(read_tools=frozenset(), destructive_tools=set()),
        )
        if settings.deployment.gaia_support:
            self._add_category(
                "support",
                # A draft card the user submits, or sent for them where no card can be: that one asks.
                tools=[*support_tool.tools],
                risk=CategoryRisk(
                    read_tools=frozenset(), destructive_tools={"send_support_request"}
                ),
            )
        # A checkout link is inert until the user chooses to pay it, so nothing
        # here is destructive — gating "show me how to upgrade" behind an
        # approval prompt would be absurd.
        self._add_category(
            "billing",
            tools=[*subscription_tool.tools],
            options=CategoryOptions(
                external_tools=frozenset({"get_subscription_details"}),
                consent_label="Your GAIA plan",
            ),
            risk=CategoryRisk(
                read_tools=frozenset(
                    {"get_subscription_details", "get_payment_details", "get_billing_link"}
                ),
                destructive_tools=set(),
            ),
        )
        if settings.CODE_MAP_URL is not None:
            self._add_category(
                "own_code",
                tools=[*code_tool.tools],
                options=CategoryOptions(internal=True),
                risk=CategoryRisk(read_tools=frozenset({"read_own_code"}), destructive_tools=set()),
            )
        # What GAIA did and why, failures included: never an outside app's to read.
        self._add_category(
            "timeline",
            tools=[*timeline_tool.tools, *chat_tool.tools],
            options=CategoryOptions(internal=True),
            risk=CategoryRisk(
                read_tools=frozenset({"timeline", "read_chat"}), destructive_tools=set()
            ),
        )
        self._add_category(
            "manual",
            tools=[*manual_tool.tools],
            options=CategoryOptions(
                external_tools=WholeCategory(), consent_label="GAIA's help docs"
            ),
            risk=CategoryRisk(read_tools=frozenset({"read_manual"}), destructive_tools=set()),
        )
        self._add_category(
            "memory",
            tools=memory_tools.tools,
            options=CategoryOptions(
                external_tools=WholeCategory(),
                consent_label="What GAIA remembers about you",
            ),
            risk=CategoryRisk(
                read_tools=frozenset(
                    {
                        "get_journal",
                        "read_memory_document",
                        "search_conversations",
                        "search_journal",
                        "search_memory",
                    }
                ),
                destructive_tools=set(),
            ),
        )
        self._add_category(
            "integrations",
            tools=[
                *integration_tool.tools,
                *integration_account_tools.tools,
                *access_tool.tools,
            ],
            # Connecting, publishing, pairing a device or running on one would let an
            # outside app widen its own reach.
            options=CategoryOptions(
                external_tools=frozenset({"find_integrations", "list_devices"}),
                consent_label="Which apps and devices you have connected",
            ),
            risk=CategoryRisk(
                read_tools=frozenset({"find_integrations", "list_devices"}),
                # approve_device_pairing and disconnect_integration ask in every HIL mode
                # (ALWAYS_ASK_TOOLS). A catalog connect needs no approval, since the user's
                # own sign-in is the consent; a server_url connect always asks (policy.py).
                destructive_tools=set(),
            ),
        )
        self._add_category(
            "instructions",
            tools=[*instructions_tools.tools],
            options=CategoryOptions(internal=True),
            # Both update tools ask in every HIL mode (ALWAYS_ASK_TOOLS).
            risk=CategoryRisk(
                read_tools=frozenset({"get_user_instructions"}), destructive_tools=set()
            ),
        )
        from app.agents.tools import coding

        # Sandbox coding tools (bash/read/write/edit) are agent-only plumbing
        # that act only inside the user's isolated sandbox.
        self._add_category(
            "development",
            tools=[*coding.tools],
            options=CategoryOptions(internal=True),
            risk=CategoryRisk(
                read_tools=frozenset({"read", "grep", "query_json"}), destructive_tools=set()
            ),
        )
        from app.agents.tools.execute import execute_tool, schema_tool

        # The execute proxy is never classified by its own name: the HIL gate
        # unwraps args["tool_name"] and classifies the REAL tool (hil/utils).
        self._add_category(
            "execute",
            tools=[execute_tool.execute, schema_tool.get_tool_schema],
            options=CategoryOptions(internal=True, turn_machinery=True),
            risk=CategoryRisk(read_tools=frozenset({"get_tool_schema"}), destructive_tools=set()),
        )
        self._add_category(
            "creative",
            tools=[
                image_tool.generate_image,
                flowchart_tool.create_flowchart,
                artifact_tool.create_artifact,
            ],
            # An artifact or an image reaches the user only in the conversation it was made in.
            options=CategoryOptions(
                external_tools=frozenset({"create_flowchart"}), consent_label="Diagrams"
            ),
            risk=CategoryRisk(read_tools=frozenset({"create_flowchart"}), destructive_tools=set()),
        )
        self._add_category(
            "weather",
            tools=[weather_tool.get_weather],
            options=CategoryOptions(external_tools=WholeCategory(), consent_label="Weather"),
            risk=CategoryRisk(read_tools=frozenset({"get_weather"}), destructive_tools=set()),
        )
        self._add_category(
            "context",
            tools=[context_tool.gather_context],
            options=CategoryOptions(
                external_tools=WholeCategory(),
                consent_label="Today's overview from your connected apps",
            ),
            risk=CategoryRisk(read_tools=frozenset({"gather_context"}), destructive_tools=set()),
        )
        # browser_submit is gated by HIL: the user approves each final step it takes.
        if settings.deployment.browser_automation:
            self._add_category(
                BROWSER_TOOL_CATEGORY,
                tools=browser_tools.tools,
                # browser_python both reads and acts on the page, so no browser tool only reads.
                risk=CategoryRisk(read_tools=frozenset(), destructive_tools={BrowserTool.SUBMIT}),
            )
        # Desktop-executed tools live in their own space so discovery can be
        # gated to conversations that originate from the desktop app. They act on
        # the user's own machine and are reversible, so none are destructive.
        self._add_category(
            DESKTOP_TOOL_CATEGORY,
            tools=[*desktop_tools.tools],
            options=CategoryOptions(space=DESKTOP_TOOL_SPACE),
            risk=CategoryRisk(
                read_tools=frozenset({"list_windows", "read_clipboard"}), destructive_tools=set()
            ),
        )

    async def register_provider_tools(
        self,
        toolkit_name: str,
        space_name: str,
        specific_tools: list[str] | None = None,
        exclude_tools: list[str] | None = None,
    ) -> ToolCategory:
        """
        Register provider tools on-demand when an integration is first used.
        Tools are loaded from Composio and indexed in the catalog.
        """
        if toolkit_name in self._categories:
            return self._categories[toolkit_name]

        log.info(
            f"{LogTag.TOOL} Registering provider tools",
            toolkit_name=toolkit_name,
            space_name=space_name,
        )

        composio_service = get_composio_service()

        if specific_tools:
            tools = await composio_service.get_tools_by_name(specific_tools)
            if exclude_tools:
                tools = [t for t in tools if t.name not in exclude_tools]
        else:
            tools = await composio_service.get_tools(
                tool_kit=toolkit_name, exclude_tools=exclude_tools
            )

        self._add_category(
            name=toolkit_name,
            tools=tools,
            options=CategoryOptions(
                require_integration=True,
                integration_name=toolkit_name,
                is_delegated=True,
                space=space_name,
                # A provider toolkit is the user's own integration, so an app may reach all of it.
                external_tools=WholeCategory(),
            ),
            risk=CategoryRisk(
                read_tools=None,
                destructive_tools=integration_destructive_tools(toolkit_name),
            ),
        )

        await self._index_category_tools(toolkit_name)

        log.info(
            f"{LogTag.TOOL} Registered tools for toolkit",
            tool_count=len(tools),
            toolkit_name=toolkit_name,
        )
        return self._categories[toolkit_name]

    async def populate_provider_catalog(
        self, only: Sequence[OAuthIntegration] | None = None
    ) -> int:
        """Index provider-tool METADATA for retrieval and the /tools catalog
        *without* materializing executable StructuredTools.

        only limits the run to those integrations (one the admin just enabled);
        None indexes the whole catalog.

        Replaces an eager warmup that wrapped every one of the ~1.6k catalog
        tools into a StructuredTool (a Pydantic args-model + closure per tool,
        ~100KB each) and kept them resident for the whole process lifetime —
        the single largest contributor to backend RSS. Here we only:

          1. fetch raw tool metadata (name + description) per toolkit,
          2. index name+description into the catalog so retrieval works, and
          3. store name+description in Postgres so the /tools listing is complete.

        Executable tools are built lazily, per provider, when that provider's
        subagent is first created (``register_provider_tools``), so a process
        only ever holds the working set of tools it actually uses.
        """
        # index_tools_to_store lives in tool_catalog, which imports
        # get_tool_registry from this module — keep this one local to break the
        # import cycle (see _index_category_tools below).
        from app.db.vector.tool_catalog import index_tools_to_store

        composio_service = get_composio_service()

        # Unavailable integrations are hidden from retrieval and the marketplace
        # and refuse connect, so indexing their toolkits only spends startup on
        # Composio round trips for tools nobody can reach.
        integrations = [
            (integration, composio_config, subagent_config)
            for integration in (all_integrations() if only is None else only)
            if (
                integration.available
                and integration.managed_by == "composio"
                and (composio_config := integration.composio_config)
                and (subagent_config := integration.subagent_config)
                and subagent_config.has_subagent
            )
        ]

        catalog_batch: list[tuple[str, list[RawToolMetadata]]] = []
        total = 0
        warmup_slots = asyncio.Semaphore(CATALOG_WARMUP_CONCURRENCY)

        async def load_metadata(
            integration: OAuthIntegration,
            composio_config: ComposioConfig,
            subagent_config: SubAgentConfig,
        ) -> None:
            """Load tool metadata (setups, inputs) for the provider catalog."""
            nonlocal total
            toolkit = composio_config.toolkit
            space = subagent_config.tool_space
            specific = subagent_config.specific_tools
            exclude = set(subagent_config.exclude_tools or [])
            async with warmup_slots:
                try:
                    raw_tools = await composio_service.get_raw_tools_metadata(
                        tool_kit=toolkit, specific_tools=specific
                    )
                except Exception as e:
                    log.error(
                        f"{LogTag.TOOL} Failed to load catalog metadata",
                        toolkit=toolkit,
                        error_type=type(e).__name__,
                    )
                    return

                metas = [
                    _CatalogToolMeta(name=t.slug, description=t.description)
                    for t in raw_tools
                    if t.slug not in exclude
                ]
                if not metas:
                    return

                # Reuse the existing indexing path; it only reads .name/.description
                # and is idempotent via the content-hash diff, so the
                # later per-provider register_provider_tools re-index is a no-op.
                try:
                    await index_tools_to_store([(m, space) for m in metas])
                except Exception as e:
                    log.error(
                        f"{LogTag.TOOL} Failed to index catalog metadata",
                        toolkit=toolkit,
                        error_type=type(e).__name__,
                    )
                    return

                catalog_batch.append(
                    (
                        integration.id,
                        [{"name": m.name, "description": m.description} for m in metas],
                    )
                )
                total += len(metas)

        # return_exceptions so one toolkit's failure can't abort the whole
        # population run and leave the catalog half-indexed.
        results = await asyncio.gather(
            *[load_metadata(*i) for i in integrations], return_exceptions=True
        )
        for (_, composio_config, _), result in zip(integrations, results):
            if isinstance(result, Exception):
                log.error(
                    f"{LogTag.TOOL} Catalog metadata population failed",
                    toolkit=composio_config.toolkit,
                    error_type=type(result).__name__,
                )

        if catalog_batch:
            try:
                await store_mcp_tools_batch(catalog_batch)
            except Exception as e:
                log.warning(
                    f"{LogTag.TOOL} Failed to store provider catalog metadata to Postgres",
                    error_type=type(e).__name__,
                )

        log.info(
            f"{LogTag.TOOL} Provider catalog metadata indexed (no StructuredTools materialized)",
            tool_count=total,
            toolkit_count=len(integrations),
        )
        return total

    async def _index_category_tools(self, category_name: str) -> None:
        """Index tools from a category into the catalog.

        Delegates the content-hash diff to index_tools_to_store().

        All tools in a category share the same `space` (namespace) by design —
        _add_category assigns a single space to the entire category, so
        index_tools_to_store always receives a homogeneous list.
        """
        # Import here to avoid circular import
        from app.db.vector.tool_catalog import index_tools_to_store

        category = self._categories.get(category_name)
        if not category:
            log.warning(
                f"{LogTag.TOOL} _index_category_tools: category not in registry",
                category_name=category_name,
                known_categories=sorted(self._categories.keys())[:20],
            )
            return

        category_tools_count = len(category.tools)
        log.set(
            tool_index={
                "category": category_name,
                "space": category.space,
                "category_tools_count": category_tools_count,
            }
        )
        log.info(
            f"{LogTag.TOOL} _index_category_tools",
            category_name=category_name,
            space=category.space,
            category_tools_count=category_tools_count,
        )

        tools_with_space = [(tool.tool, category.space) for tool in category.tools]
        if not tools_with_space:
            log.warning(
                f"{LogTag.TOOL} _index_category_tools: category has 0 tools, nothing to index — caller likely passed empty tools to _add_category",
                category_name=category_name,
                space=category.space,
            )
            return

        await index_tools_to_store(tools_with_space)

    def get_category(self, name: str) -> ToolCategory | None:
        """Get a specific category by name."""
        return self._categories.get(name)

    def get_category_by_space(self, space: str) -> ToolCategory | None:
        """Get a category by its tool space value.

        Searches all categories and returns the first one where category.space matches.
        This handles dynamic category names like mcp_{integration}_{user_id}.
        """
        for category in self._categories.values():
            if category.space == space:
                return category
        return None

    def get_all_category_objects(
        self, ignore_categories: list[str] | None = None
    ) -> dict[str, ToolCategory]:
        """Get all categories as ToolCategory objects."""
        ignore_categories = ignore_categories or []
        return {
            name: category
            for name, category in self._categories.items()
            if name not in ignore_categories
        }

    def get_category_of_tool(self, tool_name: str) -> str:
        """Get the category of a specific tool by name."""
        entry = self._tools_by_name.get(tool_name)
        return entry[0] if entry else UNKNOWN_TOOL_CATEGORY

    def get_tool_meta(self, tool_name: str) -> Tool | None:
        """Return the registry ``Tool`` wrapper for a tool name, or None.

        Served from the name index — this sits on the HIL gate's per-tool-call
        path, where a scan over every category × tool is measurable waste.
        """
        entry = self._tools_by_name.get(tool_name)
        return entry[1] if entry else None

    def is_tool_destructive(self, tool_name: str) -> bool | None:
        """HIL risk flag for a tool: True/False if reviewed, None if unclassified
        or absent from the registry."""
        meta = self.get_tool_meta(tool_name)
        return meta.destructive if meta else None

    def mark_tool_destructive(self, tool_name: str, value: bool) -> None:
        """Write an LLM classification back onto the live registry (custom tools)."""
        meta = self.get_tool_meta(tool_name)
        if meta is not None:
            meta.destructive = value

    def get_all_tools_for_search(self, include_delegated: bool = True) -> list[Tool]:
        """
        Get all tool objects for semantic search (includes delegated tools).

        Returns:
            List of Tool objects for semantic search.
        """
        tools: list[Tool] = []
        for category in self._categories.values():
            if category.is_delegated and not include_delegated:
                continue
            tools.extend(category.tools)
        return tools

    def get_core_tools(self) -> list[Tool]:
        """
        Get all core tools across all categories.

        Returns:
            List of core Tool objects.
        """
        core_tools = []
        for category in self._categories.values():
            core_tools.extend(category.get_core_tools())
        return core_tools

    def get_core_categories(self) -> list[ToolCategory]:
        """
        Get all core categories (those that don't require integration).

        Core categories are the built-in tool categories that are always
        available, as opposed to integration-specific categories that
        require user authentication.

        Returns:
            List of core ToolCategory objects.
        """
        return [
            category for category in self._categories.values() if not category.require_integration
        ]

    def _get_tool_dict_internal(self) -> dict[str, BaseTool]:
        """Internal method to get current tool dict (used by DynamicToolDict)."""
        all_tools = self.get_all_tools_for_search()
        return {tool.name: tool.tool for tool in all_tools}

    def get_tool_dict(self) -> DynamicToolDict:
        """Get a dynamic dictionary mapping tool names to tool instances for agent binding.

        Returns a DynamicToolDict that provides live access to tools,
        allowing tools added after graph compilation to be accessible.
        """
        return DynamicToolDict(self)

    def get_tool_names(self) -> list[str]:
        """Get list of all tool names including delegated ones."""
        tools = self.get_all_tools_for_search()
        return [tool.name for tool in tools]


def integration_destructive_tools(name: str) -> set[str] | None:
    """Curated HIL destructive tools for an integration, matched by id or (for
    Composio) toolkit. ``None`` (uncurated) leaves the tools unclassified so the
    HIL LLM classifier resolves them at gate time (fail closed)."""
    for integration in all_integrations():
        toolkit = integration.composio_config.toolkit if integration.composio_config else None
        if integration.id == name or (toolkit and toolkit.lower() == name.lower()):
            return (
                None
                if integration.destructive_tools is None
                else set(integration.destructive_tools)
            )
    return None


async def get_tool_registry() -> ToolRegistry:
    """
    Accessor for the global tool registry instance.

    Note: We can use sync access here because the tool registry is
    initialized with auto_initialize=True in the lazy provider.

    Returns:
        The global ToolRegistry instance.
    """
    tool_registry = await providers.aget("tool_registry")

    if tool_registry is None:
        raise RuntimeError("ToolRegistry is not available")

    # providers.aget declares -> Any | None; init_tool_registry (below) always
    # registers a real ToolRegistry instance under this provider name.
    return cast(ToolRegistry, tool_registry)


@lazy_provider(
    name="tool_registry",
    required_keys=[],
    strategy=MissingKeyStrategy.ERROR,
    auto_initialize=True,
)
async def init_tool_registry() -> ToolRegistry:
    """Construct and return a fully populated ToolRegistry singleton."""
    tool_registry = ToolRegistry()
    tool_registry.setup()
    return tool_registry
