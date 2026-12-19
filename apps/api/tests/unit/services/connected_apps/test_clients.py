"""The client registry on an in-memory store: document fetches, DCR registrations, redirect rules and identities."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import timedelta
import hashlib
import json
import socket
from unittest.mock import patch

import httpx
from mcp.shared.auth import OAuthClientInformationFull
import pytest

from app.config.settings import settings
from app.constants.connected_apps import CIMD_DOCUMENT_TTL, UNUSED_CLIENT_RETENTION
from app.models.connected_app_models import ConnectedAppClientDocument
from app.services.connected_apps import clients
from app.services.connected_apps.clients import (
    ClientMetadataUnavailable,
    ClientNotRegistrable,
    RedirectUriRefused,
)
from app.utils import url_safety
from tests.connected_app_fakes import (
    NOON_UTC,
    InMemoryConnectedAppClients,
    InMemoryConnectedAppGrants,
    client_row,
)

pytestmark = pytest.mark.unit

DOCUMENT = "https://claude.ai/oauth/client.json"
DCR_CLIENT = "7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f"
REDIRECT = "https://claude.ai/api/mcp/auth_callback"
FIRST_ISSUED = NOON_UTC - timedelta(days=9)


def _host(handler: Callable[[httpx.Request], httpx.Response]) -> AbstractContextManager[object]:
    return patch.object(
        clients,
        "endpoint_http_client",
        lambda *, allow_private: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def _serving(name: str) -> AbstractContextManager[object]:
    document = {
        "client_id": DOCUMENT,
        "client_name": name,
        "redirect_uris": [REDIRECT],
        "token_endpoint_auth_method": "none",
    }
    return _host(lambda _: httpx.Response(200, content=json.dumps(document).encode()))


def _unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("unreachable", request=request)


def _stale(client_store: InMemoryConnectedAppClients) -> ConnectedAppClientDocument:
    stored = client_row(DOCUMENT, client_name="Old").model_copy(
        update={
            "client_id_issued_at": FIRST_ISSUED,
            "refreshed_at": NOON_UTC - CIMD_DOCUMENT_TTL - timedelta(minutes=1),
        }
    )
    client_store.add(stored)
    return stored


def _registration(**fields: object) -> OAuthClientInformationFull:
    return OAuthClientInformationFull.model_validate(
        {
            "client_id": DCR_CLIENT,
            "client_id_issued_at": int((NOON_UTC - timedelta(minutes=1)).timestamp()),
            "client_name": "Cursor",
            "redirect_uris": [REDIRECT],
            **fields,
        }
    )


class TestGetClient:
    async def test_a_document_app_seen_for_the_first_time_is_fetched_and_stored(
        self, client_store: InMemoryConnectedAppClients
    ) -> None:
        with _serving("Claude"):
            fetched = await clients.get_client(DOCUMENT)

        assert fetched is not None
        assert (fetched.client_metadata.client_name, fetched.client_secret_hash) == ("Claude", None)
        assert (fetched.client_id_issued_at, fetched.refreshed_at) == (NOON_UTC, NOON_UTC)
        assert client_store.rows[DOCUMENT] == fetched

    async def test_a_stale_document_is_fetched_again_and_keeps_its_first_issue_time(
        self, client_store: InMemoryConnectedAppClients
    ) -> None:
        _stale(client_store)

        with _serving("Claude v2"):
            fetched = await clients.get_client(DOCUMENT)

        assert fetched is not None
        assert (fetched.client_metadata.client_name, fetched.client_id_issued_at) == (
            "Claude v2",
            FIRST_ISSUED,
        )

    async def test_a_document_exactly_its_ttl_old_is_fetched_again(
        self, client_store: InMemoryConnectedAppClients
    ) -> None:
        client_store.add(
            client_row(DOCUMENT, client_name="Old").model_copy(
                update={"refreshed_at": NOON_UTC - CIMD_DOCUMENT_TTL}
            )
        )

        with _serving("Claude v2"):
            fetched = await clients.get_client(DOCUMENT)

        assert fetched is not None
        assert fetched.client_metadata.client_name == "Claude v2"

    async def test_an_unreachable_host_serves_the_stored_copy(
        self, client_store: InMemoryConnectedAppClients
    ) -> None:
        stored = _stale(client_store)

        with _host(_unreachable):
            assert await clients.get_client(DOCUMENT) == stored

    async def test_an_unreachable_host_with_no_stored_copy_is_unavailable(self) -> None:
        with _host(_unreachable), pytest.raises(ClientMetadataUnavailable):
            await clients.get_client(DOCUMENT)


class TestRegisterDcrClient:
    async def test_a_registration_is_stored_with_its_issue_time_and_only_its_secrets_hash(
        self, client_store: InMemoryConnectedAppClients
    ) -> None:
        await clients.register_dcr_client(_registration(client_secret="s3cret"))

        stored = client_store.rows[DCR_CLIENT]
        assert stored.client_metadata.client_name == "Cursor"
        assert stored.client_secret_hash == hashlib.sha256(b"s3cret").hexdigest()
        assert stored.client_id_issued_at == NOON_UTC - timedelta(minutes=1)

    async def test_a_public_registration_stores_no_secret(
        self, client_store: InMemoryConnectedAppClients
    ) -> None:
        await clients.register_dcr_client(_registration())

        assert client_store.rows[DCR_CLIENT].client_secret_hash is None

    async def test_a_registration_without_an_issue_time_is_not_registrable(self) -> None:
        with pytest.raises(ClientNotRegistrable):
            await clients.register_dcr_client(_registration(client_id_issued_at=None))

    @pytest.mark.parametrize(
        "redirect_uri",
        [
            "https://app.example/callback",
            "http://127.0.0.1/callback",
            "http://localhost:8080/callback",
            "cursor://oauth/callback",
        ],
    )
    async def test_https_loopback_http_and_an_apps_own_scheme_are_registrable(
        self, client_store: InMemoryConnectedAppClients, redirect_uri: str
    ) -> None:
        await clients.register_dcr_client(_registration(redirect_uris=[redirect_uri]))

        assert DCR_CLIENT in client_store.rows

    @pytest.mark.parametrize(
        "redirect_uri", ["http://app.example/callback", "javascript:alert(1)//"]
    )
    async def test_plain_web_http_and_a_script_scheme_are_refused(
        self, client_store: InMemoryConnectedAppClients, redirect_uri: str
    ) -> None:
        with pytest.raises(RedirectUriRefused):
            await clients.register_dcr_client(_registration(redirect_uris=[redirect_uri]))

        assert DCR_CLIENT not in client_store.rows


@pytest.mark.parametrize(
    ("asked", "registered", "matches"),
    [
        ("http://localhost:5000/callback", "http://localhost/callback", True),
        ("https://localhost:5000/callback", "https://localhost/callback", False),
        ("http://app.example:5000/callback", "http://app.example/callback", False),
        pytest.param(
            "http://127.0.0.1:5000/callback;tenant=other",
            "http://127.0.0.1:4000/callback;tenant=good",
            False,
            marks=pytest.mark.regression,
        ),
        (
            "http://127.0.0.1:5000/callback;tenant=good",
            "http://127.0.0.1/callback;tenant=good",
            True,
        ),
    ],
)
def test_only_a_loopback_http_redirect_matches_its_registration_at_any_port(
    asked: str, registered: str, matches: bool
) -> None:
    assert clients.loopback_redirect_registered(asked, [registered]) is matches


def test_an_app_is_named_by_the_redirect_the_request_uses_else_its_first_registered() -> None:
    row = client_row(
        DCR_CLIENT,
        client_name="Claude",
        redirect_uris=["https://first.example/callback", "https://second.example/callback"],
    )

    asked = clients.client_identity(row, "https://second.example/callback")

    assert (asked.redirect_host, asked.identity_host, asked.verified) == (
        "second.example",
        "second.example",
        False,
    )
    assert clients.client_identity(row).redirect_host == "first.example"


class _RefreshedMidRead(InMemoryConnectedAppClients):
    """A concurrent lookup stores a fresh copy between this read of the row and its freshness check."""

    async def get(self, client_id: str) -> ConnectedAppClientDocument | None:
        read = await super().get(client_id)
        if read is not None:
            self.rows[client_id] = read.model_copy(update={"refreshed_at": NOON_UTC})
        return read


@pytest.mark.regression
async def test_the_copy_returned_is_the_copy_whose_freshness_was_checked(
    client_store: InMemoryConnectedAppClients, monkeypatch: pytest.MonkeyPatch
) -> None:
    racing = _RefreshedMidRead(InMemoryConnectedAppGrants())
    _stale(racing)
    monkeypatch.setattr(clients, "connected_app_client_repository", racing)

    with _serving("Claude v2"):
        fetched = await clients.get_client(DOCUMENT)

    assert fetched is not None
    assert fetched.client_metadata.client_name == "Claude v2"


@pytest.mark.regression
async def test_a_document_on_a_private_address_is_refused_before_any_request_where_endpoints_may_be_private() -> (
    None
):
    assert settings.deployment.private_network_endpoints

    assert await clients.get_client("https://127.0.0.1:9/oauth/client.json") is None


@pytest.mark.regression
async def test_a_failed_dns_lookup_is_an_outage_that_serves_the_stored_copy(
    client_store: InMemoryConnectedAppClients,
) -> None:
    stored = _stale(client_store)

    with patch.object(url_safety, "_resolve", side_effect=socket.gaierror("temporary failure")):
        assert await clients.get_client(DOCUMENT) == stored


@pytest.mark.regression
async def test_a_document_fetch_forgets_apps_unused_past_the_retention(
    client_store: InMemoryConnectedAppClients,
) -> None:
    unused = "https://gone.example/oauth/client.json"
    client_store.add(
        client_row(unused).model_copy(
            update={"refreshed_at": NOON_UTC - UNUSED_CLIENT_RETENTION - timedelta(minutes=1)}
        )
    )

    with _serving("Claude"):
        await clients.get_client(DOCUMENT)

    assert set(client_store.rows) == {DOCUMENT}


@pytest.mark.regression
async def test_a_document_is_asked_for_uncompressed_and_a_compressed_one_is_refused_unread() -> (
    None
):
    asked: list[str | None] = []

    def compressed(request: httpx.Request) -> httpx.Response:
        asked.append(request.headers.get("accept-encoding"))
        return httpx.Response(
            200, headers={"content-encoding": "gzip"}, stream=httpx.ByteStream(b"not gzip")
        )

    with _host(compressed):
        assert await clients.get_client(DOCUMENT) is None

    assert asked == ["identity"]
