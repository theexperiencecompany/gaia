"""Unit tests for the find_integrations tool.

The tool is presentation only: the search decisions live in
integration_search and are tested there. These tests pin what the tool layer
adds -- the card stream payload the web renders, the model's result, and
failing loud on a missing user.
"""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.tools.integration_tool import connect_integration, find_integrations
from app.constants.integrations import ConnectMode, IntegrationStatus
from app.models.integration_models import (
    ConnectKind,
    ConnectOutcome,
    FindIntegrationsResult,
    FoundIntegration,
    IntegrationFindSource,
    IntegrationFindStatus,
)
from tests.integration_account_factories import make_integration_account

pytestmark = pytest.mark.unit

_MODULE = "app.agents.tools.integration_tool"
_USER_ID = "u1"
_CONFIG: RunnableConfig = {"configurable": {"user_id": _USER_ID}}
_NO_USER_CONFIG: RunnableConfig = {"configurable": {}}


def _hit(
    integration_id: str = "gmail",
    *,
    source: IntegrationFindSource = "platform",
    status: IntegrationFindStatus = IntegrationStatus.CONNECTED,
    slug: str | None = None,
) -> FoundIntegration:
    return FoundIntegration(
        id=integration_id,
        name="Gmail",
        description="Email",
        category="communication",
        source=source,
        status=status,
        slug=slug,
        icon_url=None,
    )


def _public_hit() -> FoundIntegration:
    return FoundIntegration(
        id="datadog-id",
        name="Datadog",
        description="Observability",
        category="developer",
        source="public",
        status="not_added",
        slug="datadog-mcp-developer",
        icon_url="https://icons/datadog.png",
    )


def _found(*hits: FoundIntegration) -> FindIntegrationsResult:
    return FindIntegrationsResult(integrations=list(hits), truncated=False, query="q")


@pytest.fixture
def seams() -> Iterator[SimpleNamespace]:
    writer = MagicMock()
    with (
        patch(f"{_MODULE}.find_integrations_service", new=AsyncMock()) as find,
        patch(f"{_MODULE}.current_stream_writer", return_value=writer),
    ):
        yield SimpleNamespace(find=find, writer=writer)


class TestFindIntegrations:
    async def test_streams_only_public_hits_with_the_exact_web_payload(self, seams) -> None:
        seams.find.return_value = _found(_hit(), _public_hit())

        await find_integrations.ainvoke({"query": "observability"}, config=_CONFIG)

        seams.writer.assert_called_once_with(
            {
                "integration_list_data": {
                    "hasSuggestions": True,
                    "suggested": [
                        {
                            "id": "datadog-id",
                            "name": "Datadog",
                            "description": "Observability",
                            "category": "developer",
                            "iconUrl": "https://icons/datadog.png",
                            "authType": None,
                            "relevanceScore": 1.0,
                            "slug": "datadog-mcp-developer",
                        }
                    ],
                }
            }
        )

    async def test_streams_no_card_without_public_hits(self, seams) -> None:
        composio_hit = _hit("splitwise", source="composio", status="not_added")
        seams.find.return_value = _found(_hit(), composio_hit)

        await find_integrations.ainvoke({"query": "split"}, config=_CONFIG)

        seams.writer.assert_not_called()

    async def test_returns_the_service_result_for_the_model(self, seams) -> None:
        result = _found(_hit(), _public_hit())
        seams.find.return_value = result

        returned = await find_integrations.ainvoke({"query": "q"}, config=_CONFIG)

        assert returned == result
        seams.find.assert_awaited_once_with(_USER_ID, "q")

    async def test_an_omitted_query_lists_the_users_own_integrations(self, seams) -> None:
        seams.find.return_value = _found(_hit())

        await find_integrations.ainvoke({}, config=_CONFIG)

        seams.find.assert_awaited_once_with(_USER_ID, "")

    async def test_a_missing_user_fails_loud_without_searching(self, seams) -> None:
        with pytest.raises(ValueError, match=r"^User ID not found in configuration\.$"):
            await find_integrations.ainvoke({"query": "q"}, config=_NO_USER_CONFIG)

        seams.find.assert_not_awaited()

    async def test_a_public_hit_without_a_slug_fails_loud(self, seams) -> None:
        seams.find.return_value = _found(_hit("ghost", source="public", slug=None))

        with pytest.raises(ValueError, match=r"^public integration ghost has no slug$"):
            await find_integrations.ainvoke({"query": "q"}, config=_CONFIG)

        seams.writer.assert_not_called()

    async def test_a_search_failure_propagates(self, seams) -> None:
        seams.find.side_effect = RuntimeError("marketplace down")

        with pytest.raises(RuntimeError, match="marketplace down"):
            await find_integrations.ainvoke({"query": "q"}, config=_CONFIG)

        seams.writer.assert_not_called()


def _outcome(kind: ConnectKind, **overrides: object) -> ConnectOutcome:
    fields: dict[str, object] = {
        "kind": kind,
        "integration_name": "Sentry",
        "message": f"{kind.value} message",
        **overrides,
    }
    return ConnectOutcome.model_validate(fields)


@pytest.fixture
def connect_seams() -> Iterator[SimpleNamespace]:
    writer = MagicMock()
    with (
        patch(f"{_MODULE}.connect_by_name", new=AsyncMock()) as connect,
        patch(
            f"{_MODULE}.request_integration_connection",
            new=AsyncMock(return_value="card shown"),
        ) as card,
        patch(f"{_MODULE}.current_stream_writer", return_value=writer),
    ):
        yield SimpleNamespace(connect=connect, card=card, writer=writer)


class TestConnectIntegration:
    @pytest.mark.parametrize(
        "kind",
        [
            ConnectKind.ALREADY_CONNECTED,
            ConnectKind.NOT_STARTED,
            ConnectKind.NEEDS_SERVER_URL,
            ConnectKind.REJECTED,
            ConnectKind.CUSTOM_CONNECTED,
            ConnectKind.CUSTOM_FAILED,
        ],
    )
    async def test_every_outcome_without_a_sign_in_returns_its_message_and_shows_no_card(
        self, connect_seams: SimpleNamespace, kind: ConnectKind
    ) -> None:
        connect_seams.connect.return_value = _outcome(kind)

        result = await connect_integration.ainvoke({"integration_ids": ["sentry"]}, config=_CONFIG)

        assert result == f"{kind.value} message"
        connect_seams.card.assert_not_awaited()

    async def test_a_needed_sign_in_shows_the_card_with_the_mode_and_account(
        self, connect_seams: SimpleNamespace
    ) -> None:
        expired = make_integration_account("ca_1", IntegrationStatus.EXPIRED)
        connect_seams.connect.return_value = _outcome(
            ConnectKind.NEEDS_CONNECTION,
            integration_id="gmail",
            integration_name="Gmail",
            mode=ConnectMode.RECONNECT,
            account=expired,
        )

        result = await connect_integration.ainvoke(
            {"integration_ids": ["gmail"], "mode": "reconnect", "account": "ca_1"},
            config=_CONFIG,
        )

        assert result == "card shown"
        connect_seams.connect.assert_awaited_once_with(
            _USER_ID, "gmail", None, ConnectMode.RECONNECT, "ca_1"
        )
        connect_seams.card.assert_awaited_once_with(
            "gmail", "Gmail", _USER_ID, mode=ConnectMode.RECONNECT, account=expired
        )

    async def test_several_names_report_the_messages_first_then_one_card_each(
        self, connect_seams: SimpleNamespace
    ) -> None:
        connect_seams.connect.side_effect = [
            _outcome(
                ConnectKind.NEEDS_CONNECTION, integration_id="gmail", integration_name="Gmail"
            ),
            _outcome(ConnectKind.ALREADY_CONNECTED),
            _outcome(
                ConnectKind.NEEDS_CONNECTION, integration_id="notion", integration_name="Notion"
            ),
        ]

        result = await connect_integration.ainvoke(
            {"integration_ids": ["gmail", " Gmail ", "sentry", "notion"]}, config=_CONFIG
        )

        assert result.splitlines() == [
            "already_connected message",
            "card shown",
            "card shown",
        ]
        assert [call.args[1] for call in connect_seams.connect.await_args_list] == [
            "gmail",
            "sentry",
            "notion",
        ]
        assert [call.args[0] for call in connect_seams.card.await_args_list] == ["gmail", "notion"]

    async def test_a_server_url_reaches_the_service_with_the_display_name_as_given(
        self, connect_seams: SimpleNamespace
    ) -> None:
        connect_seams.connect.return_value = _outcome(ConnectKind.CUSTOM_CONNECTED)

        await connect_integration.ainvoke(
            {"integration_ids": ["Sentry"], "server_url": "https://mcp.sentry.dev/mcp"},
            config=_CONFIG,
        )

        connect_seams.connect.assert_awaited_once_with(
            _USER_ID, "Sentry", "https://mcp.sentry.dev/mcp", ConnectMode.CONNECT, None
        )

    @pytest.mark.parametrize("ids", [["Sentry", "Linear"], []])
    async def test_a_server_url_without_exactly_one_name_is_refused_before_any_lookup(
        self, connect_seams: SimpleNamespace, ids: list[str]
    ) -> None:
        result = await connect_integration.ainvoke(
            {"integration_ids": ids, "server_url": "https://mcp.sentry.dev/mcp"}, config=_CONFIG
        )

        assert result == (
            "server_url connects one custom MCP server: pass exactly one entry in "
            "integration_ids, the server's display name (e.g. ['Sentry'])."
        )
        connect_seams.connect.assert_not_awaited()
        connect_seams.card.assert_not_awaited()

    async def test_each_needed_sign_in_announces_itself_on_the_stream(
        self, connect_seams: SimpleNamespace
    ) -> None:
        connect_seams.connect.return_value = _outcome(
            ConnectKind.NEEDS_CONNECTION, integration_id="gmail", integration_name="Gmail"
        )

        await connect_integration.ainvoke({"integration_ids": ["gmail"]}, config=_CONFIG)

        connect_seams.writer.assert_called_once_with({"progress": "Initiating Gmail connection..."})

    async def test_a_needed_sign_in_without_an_id_fails_loud_before_any_card(
        self, connect_seams: SimpleNamespace
    ) -> None:
        connect_seams.connect.return_value = _outcome(ConnectKind.NEEDS_CONNECTION)

        with pytest.raises(RuntimeError) as raised:
            await connect_integration.ainvoke({"integration_ids": ["sentry"]}, config=_CONFIG)

        assert str(raised.value) == "Sentry needs a connection but has no id"
        connect_seams.card.assert_not_awaited()

    async def test_a_missing_user_fails_loud_without_connecting(
        self, connect_seams: SimpleNamespace
    ) -> None:
        with pytest.raises(ValueError, match=r"^User ID not found in configuration\.$"):
            await connect_integration.ainvoke(
                {"integration_ids": ["gmail"]}, config=_NO_USER_CONFIG
            )

        connect_seams.connect.assert_not_awaited()

    async def test_a_service_failure_propagates(self, connect_seams: SimpleNamespace) -> None:
        connect_seams.connect.side_effect = RuntimeError("database down")

        with pytest.raises(RuntimeError, match="database down"):
            await connect_integration.ainvoke({"integration_ids": ["gmail"]}, config=_CONFIG)
