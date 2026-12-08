"""The client registry on a real SQLite session; the document host is an httpx mock transport."""

from collections.abc import AsyncIterator, Callable, Iterator
from datetime import timedelta
import json
from unittest.mock import patch

import anyio
import httpx
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.constants.connected_apps import (
    CIMD_DOCUMENT_MAX_BYTES,
    CIMD_DOCUMENT_TTL,
    UNUSED_CLIENT_RETENTION,
)
from app.models.connected_app import (
    ConnectedAppClient,
    ConnectedAppRegistration,
    ConnectedAppScope,
)
from app.services.connected_apps import clients, grants
from app.services.connected_apps.clients import (
    ClientIdentity,
    ClientMetadataUnavailable,
    ClientNotRegistrable,
)
from app.utils.url_safety import endpoint_http_client
from tests.refresh_credential_fakes import NOON_UTC
from tests.unit.services.connected_apps.conftest import client_row

pytestmark = pytest.mark.unit

DOCUMENT_URL = "https://claude.ai/.well-known/oauth-client"
NOON = NOON_UTC.replace(tzinfo=None)
Handler = Callable[[httpx.Request], httpx.Response]


def _document(**overrides: object) -> dict[str, object]:
    return {
        "client_id": DOCUMENT_URL,
        "client_name": "Claude",
        "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
        "logo_uri": "https://claude.ai/logo.png",
        **overrides,
    }


class DocumentHost:
    """The app's web host: answers every fetch with respond and remembers each request."""

    def __init__(self) -> None:
        self.received: list[httpx.Request] = []
        self.respond: Handler = lambda _: httpx.Response(200, json=_document())

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.received.append(request)
        return self.respond(request)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle))


@pytest.fixture
def document_host() -> Iterator[DocumentHost]:
    host = DocumentHost()
    with patch.object(clients, "mcp_http_client", host.client):
        yield host


def _dcr(client_id: str = "7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f") -> OAuthClientInformationFull:
    return OAuthClientInformationFull(
        client_id=client_id,
        client_secret="s3cret",
        client_id_issued_at=int(NOON_UTC.timestamp()),
        redirect_uris=[AnyUrl("http://127.0.0.1:33418/callback")],
        token_endpoint_auth_method="client_secret_post",
        client_name="Cursor",
    )


async def _rows(sessions: async_sessionmaker[AsyncSession]) -> list[ConnectedAppClient]:
    async with sessions() as session:
        return list((await session.execute(select(ConnectedAppClient))).scalars())


async def _age(sessions: async_sessionmaker[AsyncSession], client_id: str, by: timedelta) -> None:
    async with sessions() as session:
        await session.execute(
            update(ConnectedAppClient)
            .where(ConnectedAppClient.client_id == client_id)
            .values(refreshed_at=NOON - by)
        )
        await session.commit()


class TestDynamicRegistration:
    async def test_a_registration_is_stored_whole_and_read_back_by_id(
        self, sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        await clients.register_dcr_client(_dcr())

        stored = await clients.get_client("7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f")

        assert stored is not None
        assert stored.registration is ConnectedAppRegistration.DCR
        assert stored.client_secret == "s3cret"
        assert stored.client_metadata.client_name == "Cursor"
        assert stored.client_metadata.token_endpoint_auth_method == "client_secret_post"
        assert stored.client_id_issued_at == NOON
        assert stored.refreshed_at == NOON

    async def test_an_https_id_cannot_be_registered_dynamically(self) -> None:
        with pytest.raises(ClientNotRegistrable) as refused:
            await clients.register_dcr_client(_dcr(client_id=DOCUMENT_URL))

        assert str(refused.value) == "an https client_id is a metadata document, not a registration"

    @pytest.mark.parametrize("missing", ["client_id", "client_id_issued_at"])
    async def test_a_registration_without_an_id_or_issue_time_is_not_registrable(
        self, sessions: async_sessionmaker[AsyncSession], missing: str
    ) -> None:
        with pytest.raises(ClientNotRegistrable) as refused:
            await clients.register_dcr_client(_dcr().model_copy(update={missing: None}))

        assert str(refused.value) == "registration has no client_id or issue time"
        assert await _rows(sessions) == []

    async def test_an_unknown_id_is_no_client(self, document_host: DocumentHost) -> None:
        assert await clients.get_client("7b4f2d3e-0000-4c5d-8e9f-0a1b2c3d4e5f") is None
        assert document_host.received == []


class TestMetadataDocuments:
    async def test_a_valid_document_is_fetched_once_and_cached_as_a_public_client(
        self, sessions: async_sessionmaker[AsyncSession], document_host: DocumentHost
    ) -> None:
        first = await clients.get_client(DOCUMENT_URL)
        again = await clients.get_client(DOCUMENT_URL)

        assert first is not None and again is not None
        assert first.registration is ConnectedAppRegistration.CIMD
        assert first.client_secret is None
        assert first.client_metadata.token_endpoint_auth_method == "none"
        assert first.client_metadata.client_name == "Claude"
        assert first.client_id_issued_at == NOON
        assert first.refreshed_at == NOON
        assert len(document_host.received) == 1
        assert document_host.received[0].method == "GET"
        assert str(document_host.received[0].url) == DOCUMENT_URL

    async def test_a_document_past_its_ttl_is_fetched_again(
        self, sessions: async_sessionmaker[AsyncSession], document_host: DocumentHost
    ) -> None:
        await clients.get_client(DOCUMENT_URL)
        await _age(sessions, DOCUMENT_URL, CIMD_DOCUMENT_TTL)
        document_host.respond = lambda _: httpx.Response(
            200, json=_document(client_name="Claude 2")
        )

        refreshed = await clients.get_client(DOCUMENT_URL)

        assert refreshed is not None and refreshed.client_metadata.client_name == "Claude 2"
        assert refreshed.refreshed_at == NOON
        assert len(document_host.received) == 2

    async def test_a_document_within_its_ttl_is_not_fetched_again(
        self, sessions: async_sessionmaker[AsyncSession], document_host: DocumentHost
    ) -> None:
        await clients.get_client(DOCUMENT_URL)
        await _age(sessions, DOCUMENT_URL, CIMD_DOCUMENT_TTL - timedelta(seconds=1))

        await clients.get_client(DOCUMENT_URL)

        assert len(document_host.received) == 1

    async def test_a_fresh_document_of_another_app_does_not_keep_a_stale_one(
        self, sessions: async_sessionmaker[AsyncSession], document_host: DocumentHost
    ) -> None:
        other = "https://cursor.com/.well-known/oauth-client"
        document_host.respond = lambda request: httpx.Response(
            200, json=_document(client_id=str(request.url))
        )
        await clients.get_client(DOCUMENT_URL)
        await clients.get_client(other)
        await _age(sessions, DOCUMENT_URL, CIMD_DOCUMENT_TTL)

        await clients.get_client(DOCUMENT_URL)

        assert [str(request.url) for request in document_host.received] == [
            DOCUMENT_URL,
            other,
            DOCUMENT_URL,
        ]

    async def test_a_document_that_says_it_takes_no_client_authentication_is_a_client(
        self, document_host: DocumentHost
    ) -> None:
        document_host.respond = lambda _: httpx.Response(
            200, json=_document(token_endpoint_auth_method="none")
        )

        client = await clients.get_client(DOCUMENT_URL)

        assert client is not None and client.client_metadata.token_endpoint_auth_method == "none"

    @pytest.mark.parametrize(
        "broken",
        [
            pytest.param(_document(client_id="https://claude.ai/other"), id="client_id_mismatch"),
            pytest.param(_document(client_secret="leaked"), id="client_secret"),
            pytest.param(
                _document(token_endpoint_auth_method="client_secret_post"), id="secret_auth"
            ),
            pytest.param(_document(redirect_uris=[]), id="no_redirects"),
            pytest.param({"client_id": DOCUMENT_URL}, id="not_metadata"),
        ],
    )
    async def test_an_invalid_document_is_no_client_and_leaves_no_row(
        self,
        sessions: async_sessionmaker[AsyncSession],
        document_host: DocumentHost,
        broken: dict[str, object],
    ) -> None:
        document_host.respond = lambda _: httpx.Response(200, json=broken)

        assert await clients.get_client(DOCUMENT_URL) is None
        assert await _rows(sessions) == []

    async def test_a_redirect_is_not_followed_and_is_no_client(
        self, document_host: DocumentHost
    ) -> None:
        document_host.respond = lambda _: httpx.Response(
            302, headers={"Location": "https://claude.ai/moved"}
        )

        assert await clients.get_client(DOCUMENT_URL) is None
        assert len(document_host.received) == 1

    async def test_a_document_of_exactly_the_size_limit_is_read_whole(
        self, document_host: DocumentHost
    ) -> None:
        unpadded = len(json.dumps(_document(client_name="")).encode())
        exact = _document(client_name="x" * (CIMD_DOCUMENT_MAX_BYTES - unpadded))
        body = json.dumps(exact).encode()
        assert len(body) == CIMD_DOCUMENT_MAX_BYTES
        document_host.respond = lambda _: httpx.Response(200, content=body)

        client = await clients.get_client(DOCUMENT_URL)

        assert client is not None and client.client_metadata.client_name == exact["client_name"]

    async def test_an_oversize_document_is_cut_off_and_is_no_client(
        self, document_host: DocumentHost
    ) -> None:
        padded = _document(client_name="x" * CIMD_DOCUMENT_MAX_BYTES)
        document_host.respond = lambda _: httpx.Response(200, content=json.dumps(padded).encode())

        assert await clients.get_client(DOCUMENT_URL) is None

    @pytest.mark.parametrize("status", [500, 503])
    async def test_a_host_that_cannot_answer_is_unavailable_not_unknown(
        self, document_host: DocumentHost, status: int
    ) -> None:
        document_host.respond = lambda _: httpx.Response(status)

        with pytest.raises(ClientMetadataUnavailable) as unavailable:
            await clients.get_client(DOCUMENT_URL)

        assert str(unavailable.value) == f"document host answered {status}"

    async def test_a_network_failure_is_unavailable_not_unknown(
        self, document_host: DocumentHost
    ) -> None:
        def _drop(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("no route", request=request)

        document_host.respond = _drop

        with pytest.raises(ClientMetadataUnavailable) as unavailable:
            await clients.get_client(DOCUMENT_URL)

        assert str(unavailable.value) == "no route"
        assert isinstance(unavailable.value.__cause__, httpx.ConnectTimeout)

    async def test_a_failed_refetch_serves_the_stored_document(
        self, sessions: async_sessionmaker[AsyncSession], document_host: DocumentHost
    ) -> None:
        await clients.get_client(DOCUMENT_URL)
        await _age(sessions, DOCUMENT_URL, CIMD_DOCUMENT_TTL * 2)
        document_host.respond = lambda _: httpx.Response(503)

        stale = await clients.get_client(DOCUMENT_URL)

        assert stale is not None and stale.client_metadata.client_name == "Claude"
        assert stale.refreshed_at == NOON - CIMD_DOCUMENT_TTL * 2

    async def test_a_private_address_is_refused_before_it_is_dialed_on_gaia_cloud(self) -> None:
        with patch.object(
            clients, "mcp_http_client", lambda: endpoint_http_client(allow_private=False)
        ):
            assert await clients.get_client("https://127.0.0.1/.well-known/oauth-client") is None


class TestPrune:
    async def test_an_unused_client_is_forgotten_after_the_retention_and_a_granted_one_kept(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        async with sessions() as session:
            session.add_all(
                [client_row("stale-unused"), client_row("stale-granted"), client_row("recent")]
            )
            await session.commit()
        for client_id in ("stale-unused", "stale-granted"):
            await _age(sessions, client_id, UNUSED_CLIENT_RETENTION + timedelta(seconds=1))
        await grants.authorize_grant(user_id, "stale-granted", [ConnectedAppScope.READ], "dcr")

        assert await clients.prune_unused_clients() == ["stale-unused"]

        assert {row.client_id for row in await _rows(sessions)} == {"stale-granted", "recent"}

    async def test_a_client_unused_for_exactly_the_retention_is_kept(
        self, sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        async with sessions() as session:
            session.add(client_row("on-the-edge"))
            await session.commit()
        await _age(sessions, "on-the-edge", UNUSED_CLIENT_RETENTION)

        assert await clients.prune_unused_clients() == []

    async def test_a_client_whose_grant_was_revoked_counts_as_unused(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        async with sessions() as session:
            session.add(client_row("abandoned"))
            await session.commit()
        issued = await grants.authorize_grant(user_id, "abandoned", [ConnectedAppScope.READ], "dcr")
        await grants.revoke_grant(user_id, issued.grant_id)
        await _age(sessions, "abandoned", UNUSED_CLIENT_RETENTION * 2)

        assert await clients.prune_unused_clients() == ["abandoned"]

    async def test_a_registration_prunes_on_the_way_in(
        self, sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        async with sessions() as session:
            session.add(client_row("stale-unused"))
            await session.commit()
        await _age(sessions, "stale-unused", UNUSED_CLIENT_RETENTION * 2)

        await clients.register_dcr_client(_dcr())

        assert {row.client_id for row in await _rows(sessions)} == {
            "7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f"
        }


class TestIdentity:
    def test_a_metadata_document_app_is_verified_by_its_host(self) -> None:
        row = client_row(
            DOCUMENT_URL,
            client_name="Claude",
            logo_uri="https://claude.ai/logo.png",
            redirect_uris=["https://claude.ai/api/mcp/auth_callback"],
        )

        assert clients.client_identity(row) == ClientIdentity(
            name="Claude",
            identity_host="claude.ai",
            verified=True,
            logo_uri="https://claude.ai/logo.png",
            redirect_host="claude.ai",
        )

    def test_a_dynamically_registered_app_is_unverified_and_known_by_where_it_sends_the_user(
        self,
    ) -> None:
        row = client_row(
            "7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f",
            client_name="Cursor",
            logo_uri="https://cursor.com/logo.png",
            redirect_uris=["cursor://anysphere.cursor-retrieval/oauth/callback"],
        )

        assert clients.client_identity(row) == ClientIdentity(
            name="Cursor",
            identity_host="anysphere.cursor-retrieval",
            verified=False,
            logo_uri="https://cursor.com/logo.png",
            redirect_host="anysphere.cursor-retrieval",
        )

    def test_a_nameless_app_is_called_by_its_host_and_an_http_logo_is_not_shown(self) -> None:
        row = client_row(
            "7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f",
            logo_uri="http://localhost:3000/logo.png",
            redirect_uris=["http://localhost:3000/callback"],
        )

        identity = clients.client_identity(row)

        assert identity.name == "localhost"
        assert identity.logo_uri is None

    def test_an_app_with_no_redirect_has_no_redirect_host(self) -> None:
        row = client_row(DOCUMENT_URL, client_name="Claude", redirect_uris=None)

        assert clients.client_identity(row).redirect_host == ""


class TestRedirectUris:
    @pytest.mark.regression
    @pytest.mark.parametrize(
        "uri",
        [
            "javascript:alert(document.domain)//",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
            "file:///etc/passwd",
            "http://evil.example/callback",
        ],
    )
    async def test_a_registration_that_sends_the_browser_to_script_or_plain_web_is_refused(
        self, uri: str
    ) -> None:
        with pytest.raises(clients.RedirectUriRefused) as refused:
            await clients.register_dcr_client(_dcr().model_copy(update={"redirect_uris": [uri]}))

        assert (
            str(refused.value)
            == "a redirect URI must be https, loopback http, or an app's own scheme"
        )

    @pytest.mark.regression
    async def test_a_registration_with_no_redirect_uri_is_refused(
        self, sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        with pytest.raises(clients.RedirectUriRefused):
            await clients.register_dcr_client(_dcr().model_copy(update={"redirect_uris": None}))

        assert await _rows(sessions) == []

    @pytest.mark.parametrize(
        "uri",
        [
            "https://claude.ai/api/mcp/auth_callback",
            "http://127.0.0.1:33418/callback",
            "http://localhost:6274/oauth/callback",
            "http://[::1]:5000/callback",
            "cursor://anysphere.cursor-retrieval/oauth/user-gaia/callback",
        ],
    )
    async def test_https_loopback_http_and_app_schemes_are_registered(
        self, sessions: async_sessionmaker[AsyncSession], uri: str
    ) -> None:
        await clients.register_dcr_client(_dcr().model_copy(update={"redirect_uris": [uri]}))

        assert [str(u) for u in (await _rows(sessions))[0].client_metadata.redirect_uris or []] == [
            uri
        ]

    @pytest.mark.regression
    async def test_a_document_whose_redirect_runs_script_is_no_client(
        self, document_host: DocumentHost
    ) -> None:
        document_host.respond = lambda _: httpx.Response(
            200, json=_document(redirect_uris=["javascript:alert(document.domain)//"])
        )

        assert await clients.get_client(DOCUMENT_URL) is None

    def test_plain_http_off_loopback_never_matches_at_another_port(self) -> None:
        assert not clients.loopback_redirect_registered(
            "http://evil.example:52644/callback", ["http://evil.example/callback"]
        )


class TestDocumentLimits:
    @pytest.mark.regression
    async def test_a_document_that_never_finishes_is_unavailable_within_the_fetch_limit(
        self, document_host: DocumentHost
    ) -> None:
        class Stalled(httpx.AsyncByteStream):
            async def __aiter__(self) -> AsyncIterator[bytes]:
                yield b"{"
                await anyio.sleep_forever()

        document_host.respond = lambda _: httpx.Response(200, stream=Stalled())

        with (
            patch.object(clients, "CIMD_FETCH_TIMEOUT_SECONDS", 0.05),
            pytest.raises(ClientMetadataUnavailable) as unavailable,
        ):
            await clients.get_client(DOCUMENT_URL)

        assert str(unavailable.value) == "document host did not finish in time"

    @pytest.mark.regression
    async def test_a_document_keeps_only_the_scopes_gaia_grants(
        self, document_host: DocumentHost
    ) -> None:
        document_host.respond = lambda _: httpx.Response(
            200, json=_document(scope="openid gaia:read offline_access")
        )

        client = await clients.get_client(DOCUMENT_URL)

        assert client is not None
        assert client.client_metadata.scope == ConnectedAppScope.READ.value

    async def test_a_document_keeps_every_scope_gaia_grants_in_its_order(
        self, document_host: DocumentHost
    ) -> None:
        document_host.respond = lambda _: httpx.Response(
            200, json=_document(scope="gaia:read openid gaia:write")
        )

        client = await clients.get_client(DOCUMENT_URL)

        assert client is not None and client.client_metadata.scope == "gaia:read gaia:write"
