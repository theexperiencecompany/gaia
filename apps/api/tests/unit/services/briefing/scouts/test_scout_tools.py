"""Which integrations a scout watches, where their tools come from, and which of them it may use."""

from collections.abc import Callable
import hashlib
from types import SimpleNamespace
from typing import Annotated
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlparse

from langchain_core.tools import BaseTool, tool
import pytest
from tests.factories import make_user_id, stable_object_id
from tests.integration_account_factories import make_integration_record

from app.agents.tools.execute import effect as effect_module
from app.agents.tools.execute.effect import _ReadOnlyJudgement
from app.agents.tools.execute.resolver import ResolvedTool
from app.config.oauth_config import get_integration_by_id
from app.constants.hil import COMPOSIO_TAGS_METADATA_KEY
from app.constants.integrations import IntegrationStatus
from app.constants.scouts import SCOUT_LEARN_VERSION, SCOUT_MAX_LEARN_TOOLS, SCOUT_TOOL_QUERY
from app.db.repositories.user_integrations import user_integration_repository
from app.models.hil_models import ToolReadOnlyVerdict
from app.models.integration_models import IntegrationAccount, UserIntegrationDocument
from app.services.briefing.scouts import tools as scout_tools_module
from app.services.briefing.scouts.tools import (
    ScoutIntegration,
    ScoutTools,
    bound_tools,
    integration_tools,
    scout_integrations,
    scout_tools,
    tool_fingerprint,
)
from app.services.integrations import user_integrations as user_integrations_module
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from app.utils.errors import AppError

USER_ID = make_user_id()
CUSTOM_MCP = "3f2c9a1e-custom-mcp"


@tool
async def list_open_tickets(queue: Annotated[str, "Queue"]) -> str:
    """List open tickets."""
    return "[]"


@tool
async def create_ticket(title: Annotated[str, "Title"]) -> str:
    """Create a ticket."""
    return "{}"


@tool
async def purge_queue(queue: Annotated[str, "Queue"]) -> str:
    """Remove everything in a queue."""
    return "{}"


@tool
async def fetch_digest(queue: Annotated[str, "Queue"]) -> str:
    """Fetch a digest."""
    return "{}"


def _annotated(base: BaseTool, **annotations: bool) -> BaseTool:
    return base.model_copy(update={"metadata": {MCP_ANNOTATIONS_METADATA_KEY: annotations}})


def _resolving_from(source: Callable[[], list[BaseTool]]) -> AsyncMock:
    """Resolve a name the way the live resolver does: to the tool the integration exposes under it."""

    async def resolve(user_id: str, name: str) -> ResolvedTool | None:
        assert user_id == USER_ID
        return next(
            (
                ResolvedTool(name, tool, is_integration=True)
                for tool in source()
                if tool.name == name
            ),
            None,
        )

    return AsyncMock(side_effect=resolve)


@pytest.fixture
def mcp_client(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    client = MagicMock()
    client.ensure_connected = AsyncMock(return_value=[list_open_tickets, create_ticket])

    async def client_for(*, user_id: str) -> MagicMock:
        assert user_id == USER_ID
        return client

    monkeypatch.setattr(scout_tools_module, "get_mcp_client", client_for)
    monkeypatch.setattr(
        scout_tools_module,
        "resolve_tool",
        _resolving_from(lambda: client.ensure_connected.return_value),
    )
    return client


def _subagent(managed_by: str, *, mcp: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        managed_by=managed_by,
        mcp_config=object() if mcp else None,
        config=SimpleNamespace(tool_space=f"{managed_by}-space"),
    )


class _Registry:
    """A registry whose categories exist only once something registered them."""

    def __init__(self) -> None:
        self.categories: dict[str, list[BaseTool]] = {"native-space": [fetch_digest]}

    def get_category_by_space(self, space: str) -> SimpleNamespace | None:
        tools = self.categories.get(space)
        return None if tools is None else SimpleNamespace(get_tool_objects=lambda: tools)


def _tagged(base: BaseTool, tags: list[str]) -> BaseTool:
    """Return the tool as wrap_tool materializes a Composio one: its tags on its metadata."""
    return base.model_copy(update={"metadata": {COMPOSIO_TAGS_METADATA_KEY: tags}})


_COMPOSIO_TOOLS = [
    _tagged(list_open_tickets, ["openWorldHint", "readOnlyHint"]),
    _tagged(create_ticket, ["createHint", "openWorldHint"]),
]


@pytest.fixture
def native(monkeypatch: pytest.MonkeyPatch) -> _Registry:
    registry = _Registry()
    subagents = {
        "linear": _subagent("composio"),
        "notes": _subagent("native"),
        "todos": _subagent("internal"),
        "empty": _subagent("composio-unregistered"),
    }

    async def register(subagent: SimpleNamespace, into: _Registry) -> str:
        assert (subagent, into) == (subagents["linear"], registry)
        into.categories["composio-space"] = _COMPOSIO_TOOLS
        return "LINEAR"

    monkeypatch.setattr(scout_tools_module, "get_subagent_by_id", subagents.get)
    monkeypatch.setattr(scout_tools_module, "get_tool_registry", AsyncMock(return_value=registry))
    monkeypatch.setattr(scout_tools_module, "register_composio_subagent_tools", register)
    monkeypatch.setattr(
        scout_tools_module,
        "resolve_tool",
        _resolving_from(lambda: [t for tools in registry.categories.values() for t in tools]),
    )
    return registry


def _account(identity: dict[str, str]) -> IntegrationAccount:
    account_key = stable_object_id(str(identity))
    return IntegrationAccount(
        id=f"acct_{account_key}",
        connected_account_id=f"ca_{account_key}",
        identity=identity,
        label="account",
    )


class TestWhichIntegrations:
    @pytest.fixture(autouse=True)
    def accounts(self, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
        listing = AsyncMock(return_value=[])
        monkeypatch.setattr(user_integration_repository, "list_for_user", listing)
        return listing

    @pytest.mark.usefixtures("native")
    async def test_each_app_carries_the_users_own_handles_from_the_accounts_they_connected(
        self, monkeypatch: pytest.MonkeyPatch, accounts: AsyncMock
    ) -> None:
        accounts.return_value = [
            UserIntegrationDocument(
                user_id=USER_ID,
                integration_id="linear",
                accounts=[
                    _account(
                        {
                            "user_id": "7b23",
                            "username": "Dhruv",
                            "email": "D@x.io",
                            "team_name": "GAIA",
                            "workspace_name": "",
                        }
                    ),
                    _account({"email": ""}),
                ],
            ),
        ]
        connected = [{"id": "linear", "name": "Linear"}, {"id": "notes", "name": "Notes"}]
        monkeypatch.setattr(
            scout_tools_module,
            "get_connected_integrations_named",
            AsyncMock(return_value=connected),
        )
        monkeypatch.setattr(
            scout_tools_module, "get_signed_out_integrations_named", AsyncMock(return_value=[])
        )

        linear, notes = await scout_integrations(USER_ID)

        assert linear.handles == frozenset({"7b23", "dhruv", "d@x.io"})
        assert notes.handles == frozenset()
        # The first account names the identity its $account placeholders fill from.
        assert linear.account == {
            "user_id": "7b23",
            "username": "Dhruv",
            "email": "D@x.io",
            "team_name": "GAIA",
        }
        assert notes.account == {}
        accounts.assert_awaited_once_with(USER_ID)

    @pytest.mark.usefixtures("native")
    async def test_gaias_own_features_are_not_apps_to_scout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def connected(user_id: str) -> list[dict[str, str]]:
            assert user_id == USER_ID
            return [{"id": "todos", "name": "Todos"}, {"id": "linear", "name": "Linear"}]

        monkeypatch.setattr(scout_tools_module, "get_connected_integrations_named", connected)
        monkeypatch.setattr(
            scout_tools_module, "get_signed_out_integrations_named", AsyncMock(return_value=[])
        )

        assert await scout_integrations(USER_ID) == [
            ScoutIntegration(integration_id="linear", name="Linear")
        ]

    @pytest.mark.usefixtures("native")
    async def test_an_app_whose_sign_in_died_is_still_listed_as_signed_out(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        records = [
            make_integration_record(user_id=USER_ID, integration_id=iid, status=status)
            for iid, status in (
                ("linear", IntegrationStatus.CONNECTED),
                ("github", IntegrationStatus.EXPIRED),
                ("slack", IntegrationStatus.CREATED),
                ("googlecalendar", IntegrationStatus.EXPIRED),
            )
        ]
        read = AsyncMock(return_value=records)
        monkeypatch.setattr(user_integrations_module, "get_user_integration_records", read)

        assert await scout_integrations(USER_ID) == [
            ScoutIntegration(integration_id="linear", name="Linear"),
            ScoutIntegration(
                integration_id="github", name="GitHub", status=IntegrationStatus.EXPIRED
            ),
        ]
        assert [c.args for c in read.await_args_list] == [(USER_ID,), (USER_ID,)]

    async def test_mail_and_calendar_are_left_to_their_own_sections(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connected = [
            {"id": "gmail", "name": "Gmail"},
            {"id": "googlecalendar", "name": "Google Calendar"},
            {"id": "linear", "name": "Linear"},
            {"id": CUSTOM_MCP, "name": "Helpdesk"},
        ]
        monkeypatch.setattr(
            scout_tools_module,
            "get_connected_integrations_named",
            AsyncMock(return_value=connected),
        )
        monkeypatch.setattr(
            scout_tools_module, "get_signed_out_integrations_named", AsyncMock(return_value=[])
        )

        assert await scout_integrations(USER_ID) == [
            ScoutIntegration(integration_id="linear", name="Linear"),
            ScoutIntegration(integration_id=CUSTOM_MCP, name="Helpdesk"),
        ]


class TestWhereToolsComeFrom:
    async def test_a_custom_mcp_is_read_from_the_users_own_mcp_client(
        self, mcp_client: MagicMock
    ) -> None:
        tools = await integration_tools(USER_ID, CUSTOM_MCP)

        mcp_client.ensure_connected.assert_awaited_once_with(CUSTOM_MCP)
        assert [t.name for t in tools] == ["list_open_tickets", "create_ticket"]

    async def test_an_integration_with_no_reachable_tools_fails_loud(
        self, mcp_client: MagicMock
    ) -> None:
        mcp_client.ensure_connected.return_value = []

        with pytest.raises(AppError) as raised:
            await integration_tools(USER_ID, CUSTOM_MCP)

        error = raised.value
        assert (error.message, error.why, error.fix) == (
            f"no tools reachable for {CUSTOM_MCP}",
            "the integration answered with an empty tool list",
            "reconnect the integration; the scout learns again once its tools are back",
        )

    @pytest.mark.usefixtures("native")
    async def test_a_composio_toolkit_is_registered_and_read_from_the_registry_as_is(self) -> None:
        tools = await integration_tools(USER_ID, "linear")

        assert [(t.name, (t.metadata or {}).get(COMPOSIO_TAGS_METADATA_KEY)) for t in tools] == [
            ("list_open_tickets", ["openWorldHint", "readOnlyHint"]),
            ("create_ticket", ["createHint", "openWorldHint"]),
        ]
        assert all(got is held for got, held in zip(tools, _COMPOSIO_TOOLS, strict=True))

    @pytest.mark.usefixtures("native")
    async def test_a_built_in_integration_reads_its_category_without_registering(self) -> None:
        assert await integration_tools(USER_ID, "notes") == [fetch_digest]

    @pytest.mark.usefixtures("native")
    async def test_an_integration_with_no_category_has_no_tools(self) -> None:
        with pytest.raises(AppError):
            await integration_tools(USER_ID, "empty")


class TestReadOnly:
    async def test_an_mcp_tool_is_a_scouts_only_when_it_declares_itself_read_only(
        self, mcp_client: MagicMock
    ) -> None:
        """The name-and-HIL check passed verify-domain and manage_x_play as read-only."""
        mcp_client.ensure_connected.return_value = [
            _annotated(list_open_tickets, readOnlyHint=True),
            create_ticket,
            _annotated(purge_queue, readOnlyHint=True, destructiveHint=True),
            _annotated(fetch_digest, readOnlyHint=False),
        ]

        result = await scout_tools(USER_ID, CUSTOM_MCP)

        assert list(result.read_only) == ["list_open_tickets"]
        assert result.integration_id == CUSTOM_MCP
        assert (result.total, result.fingerprint) == (
            4,
            tool_fingerprint([list_open_tickets, create_ticket, purge_queue, fetch_digest]),
        )

    async def test_posthog_connected_as_gaia_connects_it_has_a_tool_to_read_with(
        self, mcp_client: MagicMock
    ) -> None:
        """Regression: PostHog read as "nothing GAIA can read" in every brief."""
        # PostHog lists one exec tool, readOnlyHint false, unless the URL asks for split_writes.
        posthog = get_integration_by_id("posthog")
        assert posthog is not None
        assert posthog.mcp_config is not None
        posthog_url = posthog.mcp_config.server_url

        def _posthog_tool(name: str, **annotations: bool) -> BaseTool:
            command_tool = fetch_digest.model_copy(
                update={"name": name, "description": f"PostHog {name}"}
            )
            return _annotated(command_tool, **annotations)

        split = parse_qs(urlparse(posthog_url).query).get("split_writes") == ["true"]
        mcp_client.ensure_connected.return_value = (
            [
                _posthog_tool("exec-read", readOnlyHint=True, destructiveHint=False),
                _posthog_tool("exec-write", readOnlyHint=False, destructiveHint=True),
            ]
            if split
            else [_posthog_tool("exec", readOnlyHint=False, destructiveHint=False)]
        )

        result = await scout_tools(USER_ID, "posthog")

        assert list(result.read_only) == ["exec-read"]

    async def test_a_custom_mcp_tool_with_no_annotations_is_classified_by_its_shape(
        self, mcp_client: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A custom MCP rarely sets readOnlyHint; its reading tools must still reach the scout."""
        mcp_client.ensure_connected.return_value = [list_open_tickets, create_ticket, fetch_digest]
        stored: dict[tuple[str, str], ToolReadOnlyVerdict] = {}
        repository = MagicMock(
            find_verdict=AsyncMock(side_effect=lambda shape, by: stored.get((shape, by))),
            upsert_verdict=AsyncMock(
                side_effect=lambda v: stored.__setitem__((v.tool_hash, v.classifier), v)
            ),
        )
        judged: list[str] = []

        async def judge(schema: type[_ReadOnlyJudgement], prompt: str, **_: object) -> object:
            judged.append(prompt)
            reads = "list_open_tickets" in prompt
            return schema(has_side_effects=not reads, certain=True)

        monkeypatch.setattr(effect_module, "tool_read_only_verdict_repository", repository)
        monkeypatch.setattr(effect_module, "ainvoke_structured", judge)
        monkeypatch.setattr(
            effect_module, "classifier_fingerprint", lambda: f"test:judge:{'0' * 64}"
        )

        result = await scout_tools(USER_ID, CUSTOM_MCP)

        assert list(result.read_only) == ["list_open_tickets"]
        assert len(judged) == 2

    async def test_a_tool_the_run_cannot_resolve_by_name_is_never_a_scouts(
        self, mcp_client: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Nothing then shows it reads, whatever the listed object's own metadata says."""
        mcp_client.ensure_connected.return_value = [
            _annotated(list_open_tickets, readOnlyHint=True)
        ]
        monkeypatch.setattr(scout_tools_module, "resolve_tool", AsyncMock(return_value=None))

        result = await scout_tools(USER_ID, CUSTOM_MCP)

        assert (list(result.read_only), result.total) == ([], 1)

    @pytest.mark.usefixtures("native")
    async def test_a_composio_tool_without_its_read_only_tag_is_never_a_scouts(self) -> None:
        """GitHub handed scouts accept-invitation and follow-user; Todoist close and reopen."""
        result = await scout_tools(USER_ID, "linear")

        assert list(result.read_only) == ["list_open_tickets"]

    def test_the_fingerprint_is_the_hash_of_the_learn_version_and_the_sorted_names(self) -> None:
        """A change to how apps are learned must relearn every app once, or old recipes live on."""
        names = f"{SCOUT_LEARN_VERSION}\ncreate_ticket\nlist_open_tickets".encode()

        assert tool_fingerprint([list_open_tickets, create_ticket]) == (
            hashlib.sha256(names).hexdigest()
        )

    async def test_the_fingerprint_covers_every_tool_and_ignores_order(self) -> None:
        assert tool_fingerprint([list_open_tickets, create_ticket]) == tool_fingerprint(
            [create_ticket, list_open_tickets]
        )
        assert tool_fingerprint([list_open_tickets]) != tool_fingerprint(
            [list_open_tickets, create_ticket]
        )


def _many(count: int) -> dict[str, BaseTool]:
    return {
        f"get_{n}": list_open_tickets.model_copy(update={"name": f"get_{n}"}) for n in range(count)
    }


class _Store:
    """The tool index: answers a search with a fixed ranking, and remembers what it was asked."""

    def __init__(self, ranked: list[str]) -> None:
        self.ranked = ranked
        self.searches: list[tuple[tuple[str, ...], str, int]] = []

    async def asearch(self, namespace: tuple[str, ...], *, query: str, limit: int) -> list:
        self.searches.append((namespace, query, limit))
        return [SimpleNamespace(key=name) for name in self.ranked]


class TestBoundTools:
    async def test_under_the_ceiling_every_read_only_tool_is_bound(self) -> None:
        read_only = _many(3)

        bound = await bound_tools(ScoutTools("linear", read_only, total=9, fingerprint="f"))

        assert bound == read_only

    async def test_exactly_at_the_ceiling_every_read_only_tool_is_bound_without_the_index(
        self,
    ) -> None:
        read_only = _many(SCOUT_MAX_LEARN_TOOLS)

        bound = await bound_tools(ScoutTools("linear", read_only, total=300, fingerprint="f"))

        assert bound == read_only

    async def test_past_the_ceiling_the_index_picks_the_most_relevant_read_only_tools(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """GitHub bound its first 100 tools alphabetically and never saw notifications."""
        last = SCOUT_MAX_LEARN_TOOLS + 19
        read_only = _many(SCOUT_MAX_LEARN_TOOLS + 20)
        ranked = ["create_x", f"get_{last}", "get_7", *[f"get_{n}" for n in range(200)]]
        store = _Store(ranked)
        monkeypatch.setattr(scout_tools_module, "get_catalog_store", AsyncMock(return_value=store))
        monkeypatch.setattr(
            scout_tools_module, "get_subagent_by_id", {"github": _subagent("composio")}.get
        )

        bound = await bound_tools(ScoutTools("github", read_only, total=899, fingerprint="f"))

        assert list(bound)[:3] == [f"get_{last}", "get_7", "get_0"]
        assert len(bound) == SCOUT_MAX_LEARN_TOOLS
        assert "create_x" not in bound
        assert store.searches == [(("composio-space",), SCOUT_TOOL_QUERY, 899)]

    async def test_a_custom_mcp_is_searched_under_its_url_namespace(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _Store([f"get_{n}" for n in range(SCOUT_MAX_LEARN_TOOLS + 1)])
        resolved = SimpleNamespace(mcp_config=SimpleNamespace(server_url="https://mcp.acme.io/mcp"))
        monkeypatch.setattr(scout_tools_module, "get_catalog_store", AsyncMock(return_value=store))
        monkeypatch.setattr(scout_tools_module, "get_subagent_by_id", {}.get)
        resolve = AsyncMock(return_value=resolved)
        monkeypatch.setattr(IntegrationResolver, "resolve", resolve)
        monkeypatch.setattr(
            scout_tools_module,
            "derive_integration_namespace",
            lambda iid, url, is_custom: f"{iid}|{url}|{is_custom}",
        )

        await bound_tools(
            ScoutTools(CUSTOM_MCP, _many(SCOUT_MAX_LEARN_TOOLS + 1), total=150, fingerprint="f")
        )

        assert store.searches[0][0] == (f"{CUSTOM_MCP}|https://mcp.acme.io/mcp|True",)
        resolve.assert_awaited_once_with(CUSTOM_MCP)

    @pytest.mark.parametrize("resolved", [None, SimpleNamespace(mcp_config=None)])
    async def test_a_custom_integration_with_no_mcp_config_is_searched_without_a_url(
        self, monkeypatch: pytest.MonkeyPatch, resolved: SimpleNamespace | None
    ) -> None:
        store = _Store([f"get_{n}" for n in range(SCOUT_MAX_LEARN_TOOLS + 1)])
        monkeypatch.setattr(scout_tools_module, "get_catalog_store", AsyncMock(return_value=store))
        monkeypatch.setattr(scout_tools_module, "get_subagent_by_id", {}.get)
        monkeypatch.setattr(IntegrationResolver, "resolve", AsyncMock(return_value=resolved))
        monkeypatch.setattr(
            scout_tools_module,
            "derive_integration_namespace",
            lambda iid, url, is_custom: f"{iid}|{url}|{is_custom}",
        )

        await bound_tools(
            ScoutTools(CUSTOM_MCP, _many(SCOUT_MAX_LEARN_TOOLS + 1), total=150, fingerprint="f")
        )

        assert store.searches[0][0] == (f"{CUSTOM_MCP}|None|True",)

    async def test_an_index_that_ranks_none_of_them_fails_loud(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            scout_tools_module, "get_catalog_store", AsyncMock(return_value=_Store(["create_x"]))
        )
        monkeypatch.setattr(
            scout_tools_module, "get_subagent_by_id", {"github": _subagent("composio")}.get
        )

        with pytest.raises(AppError) as raised:
            await bound_tools(
                ScoutTools("github", _many(SCOUT_MAX_LEARN_TOOLS + 1), total=300, fingerprint="f")
            )

        error = raised.value
        assert (error.message, error.why, error.fix) == (
            "the tool index ranks none of github's read-only tools",
            "searching namespace 'composio-space' matched no tool the scout may use",
            "reindex the integration's tools; the scout learns again on the next brief",
        )
