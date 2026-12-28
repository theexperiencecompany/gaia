"""The client registry on an in-memory store: document fetches, DCR registrations, redirect rules and identities."""

from collections.abc import Callable, Coroutine
from contextlib import AbstractContextManager
from datetime import timedelta
import hashlib
import json
import socket
from unittest.mock import patch

import httpx
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata
import pytest

from app.config.settings import settings
from app.constants.connected_apps import (
    CIMD_DOCUMENT_TTL,
    CLIENT_METADATA_MAX_BYTES,
    UNUSED_CLIENT_RETENTION,
)
from app.models.connected_app_models import ConnectedAppClientDocument
from app.services.connected_apps import clients
from app.services.connected_apps.clients import (
    ClientMetadataUnavailable,
    ClientNotRegistrable,
    RedirectUriRefused,
)
from app.utils import url_safety
from tests._harness.waits import never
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


def _host(
    handler: Callable[[httpx.Request], httpx.Response]
    | Callable[[httpx.Request], Coroutine[None, None, httpx.Response]],
) -> AbstractContextManager[object]:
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
        "redirect_uri",
        ["http://app.example/callback", "http://0.0.0.0/callback", "javascript:alert(1)//"],
    )
    async def test_plain_web_http_and_a_script_scheme_are_refused(
        self, client_store: InMemoryConnectedAppClients, redirect_uri: str
    ) -> None:
        with pytest.raises(RedirectUriRefused):
            await clients.register_dcr_client(_registration(redirect_uris=[redirect_uri]))

        assert DCR_CLIENT not in client_store.rows

    @pytest.mark.regression
    async def test_a_registration_is_held_to_the_size_a_metadata_document_is(
        self, client_store: InMemoryConnectedAppClients
    ) -> None:
        unnamed = OAuthClientMetadata.model_validate(
            _registration(client_name="").model_dump()
        ).model_dump_json()
        room = CLIENT_METADATA_MAX_BYTES - len(unnamed)

        with pytest.raises(ClientNotRegistrable, match="^registration metadata is too large$"):
            # Two bytes a letter: the limit counts bytes, not characters.
            await clients.register_dcr_client(_registration(client_name="é" * (room // 2 + 1)))
        assert DCR_CLIENT not in client_store.rows

        await clients.register_dcr_client(_registration(client_name="a" * room))
        assert DCR_CLIENT in client_store.rows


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


async def test_a_document_on_a_private_address_is_refused_before_any_request_where_endpoints_may_be_private() -> (
    None
):
    assert settings.deployment.private_network_endpoints

    assert await clients.get_client("https://127.0.0.1:9/oauth/client.json") is None


async def test_a_failed_dns_lookup_is_an_outage_that_serves_the_stored_copy(
    client_store: InMemoryConnectedAppClients,
) -> None:
    stored = _stale(client_store)

    with patch.object(url_safety, "_resolve", side_effect=socket.gaierror("temporary failure")):
        assert await clients.get_client(DOCUMENT) == stored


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


async def test_a_document_is_asked_for_uncompressed_and_a_compressed_one_is_refused_unread() -> (
    None
):
    asked: list[tuple[bytes, bytes]] = []

    def compressed(request: httpx.Request) -> httpx.Response:
        asked.extend(
            (name, value)
            for name, value in request.headers.raw
            if name.lower() == b"accept-encoding"
        )
        return httpx.Response(
            200, headers={"content-encoding": "gzip"}, stream=httpx.ByteStream(b"not gzip")
        )

    with _host(compressed):
        assert await clients.get_client(DOCUMENT) is None

    assert asked == [(b"Accept-Encoding", b"identity")]


def _document_bytes(**fields: object) -> bytes:
    return json.dumps(
        {
            "client_id": DOCUMENT,
            "client_name": "Claude",
            "redirect_uris": [REDIRECT],
            **fields,
        }
    ).encode()


def _answering(status: int, body: bytes = b"") -> AbstractContextManager[object]:
    return _host(lambda _: httpx.Response(status, content=body))


class TestDocumentFetch:
    async def test_a_registration_without_a_client_id_names_what_is_missing(self) -> None:
        with pytest.raises(
            ClientNotRegistrable, match="^registration has no client_id or issue time$"
        ):
            await clients.register_dcr_client(_registration(client_id=None))

    async def test_an_app_used_inside_the_retention_survives_a_document_fetch(
        self, client_store: InMemoryConnectedAppClients
    ) -> None:
        recent = "https://recent.example/oauth/client.json"
        client_store.add(client_row(recent).model_copy(update={"refreshed_at": NOON_UTC}))

        with _serving("Claude"):
            await clients.get_client(DOCUMENT)

        assert set(client_store.rows) == {DOCUMENT, recent}

    async def test_a_host_that_stalls_past_the_timeout_is_unavailable(self) -> None:
        with (
            patch.object(clients, "CIMD_FETCH_TIMEOUT_SECONDS", 0.01),
            _host(never),
            pytest.raises(
                ClientMetadataUnavailable, match="^document host did not finish in time$"
            ),
        ):
            await clients.get_client(DOCUMENT)

    async def test_the_fetch_never_reaches_a_private_address(self) -> None:
        allowed: list[object] = []

        def recording(*, allow_private: object) -> httpx.AsyncClient:
            allowed.append(allow_private)
            return httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(200, content=_document_bytes())
                )
            )

        with patch.object(clients, "endpoint_http_client", recording):
            await clients.get_client(DOCUMENT)

        assert allowed == [False]
        assert allowed[0] is False

    @pytest.mark.parametrize("status", [500, 503])
    async def test_a_server_error_is_an_outage_that_names_the_status(self, status: int) -> None:
        with (
            _answering(status),
            pytest.raises(ClientMetadataUnavailable, match=f"^document host answered {status}$"),
        ):
            await clients.get_client(DOCUMENT)

    async def test_a_client_error_is_no_client_rather_than_an_outage(self) -> None:
        with _answering(499):
            assert await clients.get_client(DOCUMENT) is None

    async def test_a_document_of_exactly_the_size_limit_is_read(self) -> None:
        body = _document_bytes()
        body += b" " * (CLIENT_METADATA_MAX_BYTES - len(body))

        with _answering(200, body):
            fetched = await clients.get_client(DOCUMENT)

        assert fetched is not None

    async def test_a_document_one_byte_over_the_size_limit_is_refused(self) -> None:
        body = _document_bytes()
        body += b" " * (CLIENT_METADATA_MAX_BYTES + 1 - len(body))

        with _answering(200, body):
            assert await clients.get_client(DOCUMENT) is None

    async def test_an_unresolved_host_is_an_outage_carrying_the_lookup_failure(self) -> None:
        with (
            patch.object(url_safety, "_resolve", side_effect=socket.gaierror("temporary failure")),
            pytest.raises(ClientMetadataUnavailable) as raised,
        ):
            await clients.get_client(DOCUMENT)

        assert str(raised.value) == str(raised.value.__cause__)
        assert str(raised.value)

    async def test_an_unreachable_host_is_an_outage_carrying_the_transport_failure(self) -> None:
        with _host(_unreachable), pytest.raises(ClientMetadataUnavailable) as raised:
            await clients.get_client(DOCUMENT)

        assert str(raised.value) == "unreachable"

    @pytest.mark.parametrize(
        "fields",
        [
            {"client_id": "https://other.example/oauth/client.json"},
            {"client_secret": "s3cret"},
            {"token_endpoint_auth_method": "client_secret_basic"},
            {"redirect_uris": ["http://app.example/callback"]},
        ],
        ids=["another_id", "a_secret", "a_secret_method", "plain_web_redirect"],
    )
    async def test_a_document_that_is_not_a_public_client_for_its_url_is_no_client(
        self, fields: dict[str, object]
    ) -> None:
        with _answering(200, _document_bytes(**fields)):
            assert await clients.get_client(DOCUMENT) is None

    async def test_a_document_app_authenticates_as_a_public_client(self) -> None:
        with _answering(200, _document_bytes()):
            fetched = await clients.get_client(DOCUMENT)

        assert fetched is not None
        assert fetched.client_metadata.token_endpoint_auth_method == "none"

    @pytest.mark.parametrize(
        ("asked", "kept"),
        [
            ("gaia:read gaia:write", "gaia:read gaia:write"),
            ("gaia:read profile", "gaia:read"),
            ("profile email", None),
        ],
    )
    async def test_a_document_keeps_only_the_scopes_gaia_grants(
        self, asked: str, kept: str | None
    ) -> None:
        with _answering(200, _document_bytes(scope=asked)):
            fetched = await clients.get_client(DOCUMENT)

        assert fetched is not None
        assert fetched.client_metadata.scope == kept


def test_an_app_with_no_redirect_has_no_redirect_host() -> None:
    app = client_row(DCR_CLIENT, redirect_uris=None)

    assert clients.client_identity(app).redirect_host == ""
