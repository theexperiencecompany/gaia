"""purge_retired_integrations' dead-host and moved-server parts: which servers match, what is reset, what is reported."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from app.constants.catalog import CATALOG_STORE_PROVIDER
from app.constants.integrations import IntegrationStatus
from app.db.vector.catalog_store import CatalogStore
from app.models.oauth_models import MCPAuthType
from app.scripts import purge_retired_integrations as script

pytestmark = pytest.mark.unit

_MODULE = "app.scripts.purge_retired_integrations"


@pytest.mark.parametrize(
    ("server_url", "expected"),
    [
        ("https://smithery.ai/server/@a/b", True),
        ("https://server.smithery.ai/@a/b", True),
        ("https://SERVER.Smithery.AI/@a/b", True),
        ("https://notsmithery.ai/mcp", False),
        ("https://smithery.ai.evil.com/mcp", False),
        ("not a url", False),
    ],
)
def test_is_on_host(server_url: str, expected: bool) -> None:
    assert script.is_on_host(server_url, "smithery.ai") is expected
    assert script.is_on_host(server_url, "Smithery.AI") is expected


def _doc(integration_id: str, server_url: str | None) -> MagicMock:
    doc = MagicMock(integration_id=integration_id)
    doc.name = integration_id.title()
    doc.mcp_config = MagicMock(server_url=server_url) if server_url else None
    return doc


async def test_opening_the_catalog_registers_a_plain_store_under_its_provider_name() -> None:
    with (
        patch(f"{_MODULE}.providers.register") as register,
        patch(f"{_MODULE}.get_catalog_store", AsyncMock()) as opened,
    ):
        await script.open_catalog_store()

    register.assert_called_once_with(name=CATALOG_STORE_PROVIDER, loader_func=CatalogStore)
    opened.assert_awaited_once()


async def test_find_on_dead_hosts_keeps_only_custom_rows_served_from_them() -> None:
    rows = [
        _doc("dead", "https://server.smithery.ai/@a/b"),
        _doc("alive", "https://mcp.granola.ai/mcp"),
        _doc("no-server", None),
    ]
    with patch(f"{_MODULE}.integration_repository.list_custom", AsyncMock(return_value=rows)):
        found = await script.find_on_dead_hosts(["smithery.ai"])

    assert [doc.integration_id for doc in found] == ["dead"]


@pytest.fixture
def seams() -> Iterator[MagicMock]:
    """Patch the repositories, token store and caches the script writes through, as one namespace."""
    namespace = MagicMock()
    namespace.users = AsyncMock(return_value=["u1", "u2"])
    namespace.set_status = AsyncMock()
    namespace.invalidate = AsyncMock()
    namespace.remove = AsyncMock(return_value=True)
    namespace.credential = MagicMock(auth_type=MCPAuthType.OAUTH)
    namespace.store = MagicMock(
        return_value=MagicMock(
            delete_credentials=AsyncMock(),
            get_credential=AsyncMock(side_effect=lambda _id: namespace.credential),
        )
    )
    namespace.open_catalog = AsyncMock()
    with (
        patch(f"{_MODULE}.user_integration_repository.user_ids_with_integration", namespace.users),
        patch(f"{_MODULE}.user_integration_repository.set_status", namespace.set_status),
        patch(f"{_MODULE}.invalidate_user_integration_caches", namespace.invalidate),
        patch(f"{_MODULE}.remove_custom_integration", namespace.remove),
        patch(f"{_MODULE}.MCPTokenStore", namespace.store),
        patch(f"{_MODULE}.open_catalog_store", namespace.open_catalog),
    ):
        yield namespace


async def test_a_moved_server_that_needs_a_key_drops_each_users_credentials_and_expires_them(
    seams: MagicMock,
) -> None:
    reset = await script.reset_moved_server("perplexity")

    assert reset == ["u1", "u2"]
    seams.users.assert_awaited_once_with("perplexity")
    assert seams.store.call_args_list == [call("u1"), call("u2")]
    seams.store.return_value.delete_credentials.assert_awaited_with("perplexity")
    assert seams.set_status.await_args_list == [
        call("u1", "perplexity", status=IntegrationStatus.EXPIRED),
        call("u2", "perplexity", status=IntegrationStatus.EXPIRED),
    ]
    assert seams.invalidate.await_args_list == [call("u1"), call("u2")]


async def test_a_user_is_expired_before_their_credential_goes(seams: MagicMock) -> None:
    order = MagicMock()
    order.attach_mock(seams.set_status, "expire")
    order.attach_mock(seams.store.return_value.delete_credentials, "delete")

    await script.reset_moved_server("perplexity")

    assert [name for name, *_ in order.mock_calls][:2] == ["expire", "delete"]


async def test_a_moved_server_with_no_sign_in_keeps_users_connected(seams: MagicMock) -> None:
    await script.reset_moved_server("context7")

    assert seams.store.return_value.delete_credentials.await_count == 2
    seams.set_status.assert_not_awaited()


@pytest.mark.parametrize("credential", [None, MagicMock(auth_type=MCPAuthType.BEARER)])
async def test_a_key_for_the_new_server_or_no_sign_in_is_left_alone(
    seams: MagicMock, credential: MagicMock | None
) -> None:
    seams.credential = credential

    assert await script.reset_moved_server("perplexity") == []
    seams.store.return_value.delete_credentials.assert_not_awaited()
    seams.set_status.assert_not_awaited()
    seams.invalidate.assert_not_awaited()


async def test_a_user_with_a_new_key_is_skipped_and_the_next_still_reset(
    seams: MagicMock,
) -> None:
    credentials = iter([MagicMock(auth_type=MCPAuthType.BEARER), seams.credential])
    seams.store.return_value.get_credential = AsyncMock(side_effect=lambda _id: next(credentials))

    assert await script.reset_moved_server("perplexity") == ["u2"]
    seams.set_status.assert_awaited_once_with("u2", "perplexity", status=IntegrationStatus.EXPIRED)


async def test_the_dead_host_report_names_each_row_and_whether_it_went(
    seams: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    seams.remove.side_effect = [True, False]
    rows = [_doc("one", "https://server.smithery.ai/a"), _doc("two", "https://smithery.ai/b")]
    with patch(f"{_MODULE}.find_on_dead_hosts", AsyncMock(return_value=rows)):
        await script._retire_dead_hosts(["smithery.ai", "mcp.run"], apply=True)

    assert capsys.readouterr().out == (
        "\ncustom integrations on smithery.ai, mcp.run: 2\n"
        "  One (one): 2 user row(s)\n"
        "    removed: yes\n"
        "  Two (two): 2 user row(s)\n"
        "    removed: no\n"
    )
    assert seams.remove.await_args_list == [call(rows[0], owner=None), call(rows[1], owner=None)]
    seams.open_catalog.assert_awaited_once()


@pytest.mark.parametrize(
    ("apply", "rows"), [(False, [_doc("one", "https://smithery.ai/a")]), (True, [])]
)
async def test_the_catalog_opens_only_when_something_will_be_removed(
    seams: MagicMock, apply: bool, rows: list[MagicMock]
) -> None:
    with patch(f"{_MODULE}.find_on_dead_hosts", AsyncMock(return_value=rows)):
        await script._retire_dead_hosts(["smithery.ai"], apply=apply)

    seams.open_catalog.assert_not_awaited()
    seams.remove.assert_not_awaited()


async def test_the_moved_server_report_counts_users_and_only_resets_on_apply(
    seams: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    await script._reset_moved(["context7", "perplexity"], apply=False)
    dry = capsys.readouterr().out
    await script._reset_moved(["context7"], apply=True)

    assert dry == (
        "\nmoved built-ins: context7, perplexity\n"
        "  context7: 2 user(s); those with an old sign-in lose it\n"
        "  perplexity: 2 user(s); those with an old sign-in lose it\n"
    )
    assert seams.users.await_args_list[:2] == [call("context7"), call("perplexity")]
    assert capsys.readouterr().out == (
        "\nmoved built-ins: context7\n  context7: old sign-in dropped for 2 user(s)\n"
    )
