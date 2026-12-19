"""The library's provider contract on the real grants, consent and token modules."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import fakeredis.aioredis
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RegistrationError,
    TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyHttpUrl, AnyUrl
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.config.connected_apps import AuthorizationServerAddresses
from app.constants.connected_apps import CONSENT_REQUEST_PARAM
from app.db.repositories.users import user_repository
from app.models.connected_app_models import (
    ConnectedAppAccess,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)
from app.services.connected_apps import access, clients, consent, grants
from app.services.connected_apps.provider import GaiaAuthorizationServerProvider, GrantRefreshToken
from app.services.refresh_credential import RetryRecordNotStored
from tests.connected_app_fakes import (
    NOON_UTC,
    InMemoryConnectedAppClients,
    InMemoryConnectedAppGrants,
    client_row,
    forget_retry_records,
)
from tests.helpers import users_get

pytestmark = pytest.mark.unit

DCR_CLIENT = "7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f"
CIMD_CLIENT = "https://claude.ai/.well-known/oauth-client"
REDIRECT = "https://claude.ai/api/mcp/auth_callback"
CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
ADDRESSES = AuthorizationServerAddresses(
    issuer=AnyHttpUrl("https://api.example"),
    resource=AnyHttpUrl("https://api.example/mcp"),
    resource_metadata=AnyHttpUrl("https://api.example/.well-known/oauth-protected-resource/mcp"),
    consent_page="https://app.example/connected-apps/consent",
)


@pytest.fixture
def provider() -> GaiaAuthorizationServerProvider:
    return GaiaAuthorizationServerProvider(ADDRESSES)


@pytest.fixture(autouse=True)
def registered_apps(client_store: InMemoryConnectedAppClients) -> None:
    client_store.add(
        client_row(
            DCR_CLIENT,
            client_name="Cursor",
            token_endpoint_auth_method="client_secret_post",
            scope="gaia:read",
        ),
        client_row(CIMD_CLIENT, redirect_uris=[REDIRECT], token_endpoint_auth_method="none"),
    )


@pytest.fixture(autouse=True)
def users() -> Iterator[None]:
    with patch.object(user_repository, "get", AsyncMock(side_effect=users_get)):
        yield


@pytest.fixture
def captured() -> Iterator[MagicMock]:
    with patch.object(grants, "capture") as capture:
        yield capture


def _params(scopes: list[str] | None, resource: str | None = None) -> AuthorizationParams:
    return AuthorizationParams(
        state="s",
        scopes=scopes,
        code_challenge=CHALLENGE,
        redirect_uri=AnyUrl(REDIRECT),
        redirect_uri_provided_explicitly=True,
        resource=resource,
    )


async def _client(provider: GaiaAuthorizationServerProvider) -> OAuthClientInformationFull:
    client = await provider.get_client(CIMD_CLIENT)
    assert client is not None
    return client


async def _code(
    provider: GaiaAuthorizationServerProvider, user_id: str, access_level: ConnectedAppAccess
) -> str:
    location = await provider.authorize(await _client(provider), _params(None))
    request_id = parse_qs(urlsplit(location).query)[CONSENT_REQUEST_PARAM][0]
    redirect = await consent.approve(request_id, user_id, access_level)
    return parse_qs(urlsplit(redirect).query)["code"][0]


class TestClients:
    async def test_a_registered_app_is_handed_to_the_library_whole(
        self, provider: GaiaAuthorizationServerProvider
    ) -> None:
        client = await provider.get_client(DCR_CLIENT)

        assert client is not None
        assert client.client_id == DCR_CLIENT
        assert client.client_name == "Cursor"
        assert client.token_endpoint_auth_method == "client_secret_post"
        assert client.scope == "gaia:read"

    async def test_a_document_app_without_a_scope_may_ask_for_every_scope(
        self, provider: GaiaAuthorizationServerProvider
    ) -> None:
        client = await _client(provider)

        assert client.scope == "gaia:read gaia:write"
        assert client.client_secret is None

    async def test_an_unknown_id_is_no_client(
        self, provider: GaiaAuthorizationServerProvider
    ) -> None:
        assert await provider.get_client("7b4f2d3e-0000-4c5d-8e9f-0a1b2c3d4e5f") is None

    async def test_registering_an_https_id_is_invalid_metadata(
        self, provider: GaiaAuthorizationServerProvider
    ) -> None:
        with pytest.raises(RegistrationError) as refused:
            await provider.register_client(
                OAuthClientInformationFull(
                    client_id=CIMD_CLIENT, client_id_issued_at=1, redirect_uris=[AnyUrl(REDIRECT)]
                )
            )

        assert refused.value.error == "invalid_client_metadata"
        assert (
            refused.value.error_description
            == "an https client_id is a metadata document, not a registration"
        )
        assert isinstance(refused.value.__cause__, clients.ClientNotRegistrable)

    @pytest.mark.parametrize("redirect_uris", [["javascript:alert(1)//"], None])
    async def test_registering_a_redirect_a_browser_would_run_or_none_at_all_is_refused(
        self, provider: GaiaAuthorizationServerProvider, redirect_uris: list[str] | None
    ) -> None:
        with pytest.raises(RegistrationError) as refused:
            await provider.register_client(
                OAuthClientInformationFull.model_validate(
                    {
                        "client_id": DCR_CLIENT,
                        "client_id_issued_at": 1,
                        "redirect_uris": redirect_uris,
                    }
                )
            )

        assert refused.value.error == "invalid_redirect_uri"
        assert (
            refused.value.error_description
            == "a redirect URI must be https, loopback http, or an app's own scheme"
        )
        assert isinstance(refused.value.__cause__, clients.RedirectUriRefused)

    async def test_a_registered_app_reaches_the_library_with_its_issue_time_and_never_its_secret_hash(
        self, provider: GaiaAuthorizationServerProvider
    ) -> None:
        row = client_row(DCR_CLIENT, token_endpoint_auth_method="client_secret_post").model_copy(
            update={
                "client_secret_hash": clients.hash_client_secret("s3cret"),
                "client_id_issued_at": NOON_UTC,
            }
        )
        with patch.object(clients, "get_client", AsyncMock(return_value=row)):
            client = await provider.get_client(DCR_CLIENT)

        assert client is not None
        assert client.client_secret is None
        assert client.client_id_issued_at == int(NOON_UTC.timestamp())


class TestAuthorize:
    async def test_it_parks_the_request_and_sends_the_browser_to_the_consent_page(
        self, provider: GaiaAuthorizationServerProvider, user_id: str
    ) -> None:
        location = await provider.authorize(await _client(provider), _params(["gaia:read"]))

        assert location.startswith(f"{ADDRESSES.consent_page}?{CONSENT_REQUEST_PARAM}=")
        request_id = parse_qs(urlsplit(location).query)[CONSENT_REQUEST_PARAM][0]
        prompt = await consent.consent_prompt(request_id, user_id)
        assert prompt.offered is ConnectedAppAccess.READ

    async def test_an_app_that_names_no_scope_is_offered_read_and_write(
        self, provider: GaiaAuthorizationServerProvider, user_id: str
    ) -> None:
        location = await provider.authorize(await _client(provider), _params(None))

        request_id = parse_qs(urlsplit(location).query)[CONSENT_REQUEST_PARAM][0]
        assert (
            await consent.consent_prompt(request_id, user_id)
        ).offered is ConnectedAppAccess.READ_WRITE

    @pytest.mark.regression
    async def test_an_app_registered_read_only_that_names_no_scope_is_offered_read(
        self, provider: GaiaAuthorizationServerProvider, user_id: str
    ) -> None:
        read_only = await provider.get_client(DCR_CLIENT)
        assert read_only is not None

        location = await provider.authorize(read_only, _params(None))

        request_id = parse_qs(urlsplit(location).query)[CONSENT_REQUEST_PARAM][0]
        assert (
            await consent.consent_prompt(request_id, user_id)
        ).offered is ConnectedAppAccess.READ

    async def test_a_token_for_another_resource_is_refused(
        self, provider: GaiaAuthorizationServerProvider
    ) -> None:
        with pytest.raises(AuthorizeError) as refused:
            await provider.authorize(
                await _client(provider), _params(None, "https://other.example/mcp")
            )

        assert refused.value.error == "invalid_request"
        assert refused.value.error_description == "resource must be this server's MCP endpoint"

    async def test_a_client_the_library_could_not_identify_is_unauthorized(
        self, provider: GaiaAuthorizationServerProvider
    ) -> None:
        nameless = OAuthClientInformationFull(redirect_uris=[AnyUrl(REDIRECT)])

        with pytest.raises(AuthorizeError) as refused:
            await provider.authorize(nameless, _params(None))

        assert refused.value.error == "unauthorized_client"

    async def test_the_apps_state_comes_back_with_the_code(
        self, provider: GaiaAuthorizationServerProvider, user_id: str
    ) -> None:
        location = await provider.authorize(await _client(provider), _params(None))
        request_id = parse_qs(urlsplit(location).query)[CONSENT_REQUEST_PARAM][0]

        redirect = await consent.approve(request_id, user_id, ConnectedAppAccess.READ)

        assert parse_qs(urlsplit(redirect).query)["state"] == ["s"]

    async def test_naming_this_resource_is_fine(
        self, provider: GaiaAuthorizationServerProvider
    ) -> None:
        location = await provider.authorize(
            await _client(provider), _params(None, str(ADDRESSES.resource))
        )

        assert CONSENT_REQUEST_PARAM in location


@pytest.mark.usefixtures("captured")
class TestCodeExchange:
    async def test_a_code_loads_once_as_the_users_authorization(
        self, provider: GaiaAuthorizationServerProvider, user_id: str
    ) -> None:
        client = await _client(provider)
        code = await _code(provider, user_id, ConnectedAppAccess.READ)

        loaded = await provider.load_authorization_code(client, code)

        assert loaded is not None
        assert loaded.subject == user_id
        assert loaded.client_id == CIMD_CLIENT
        assert loaded.scopes == ["gaia:read"]
        assert loaded.code_challenge == CHALLENGE
        assert str(loaded.redirect_uri) == REDIRECT
        assert loaded.resource == str(ADDRESSES.resource)
        assert await provider.load_authorization_code(client, code) is None

    async def test_exchanging_the_code_is_when_the_grant_is_born(
        self, provider: GaiaAuthorizationServerProvider, user_id: str
    ) -> None:
        client = await _client(provider)
        code = await _code(provider, user_id, ConnectedAppAccess.READ_WRITE)
        assert await grants.live_grant_for_app(user_id, CIMD_CLIENT) is None
        loaded = await provider.load_authorization_code(client, code)
        assert loaded is not None

        tokens = await provider.exchange_authorization_code(client, loaded)

        grant = await grants.live_grant_for_app(user_id, CIMD_CLIENT)
        assert grant is not None and grant.scopes == [
            ConnectedAppScope.READ,
            ConnectedAppScope.WRITE,
        ]
        assert tokens.token_type == "Bearer"
        assert tokens.scope == "gaia:read gaia:write"
        assert tokens.expires_in == 3600
        assert tokens.refresh_token is not None
        caller = await access.resolve_access(tokens.access_token)
        assert caller is not None and caller.principal.grant_id == grant.id
        assert (await grants.rotate(tokens.refresh_token)).user_id == user_id

    async def test_a_code_that_names_no_user_is_an_invalid_grant(
        self, provider: GaiaAuthorizationServerProvider
    ) -> None:
        orphan = AuthorizationCode(
            code="c",
            scopes=["gaia:read"],
            expires_at=NOON_UTC.timestamp(),
            client_id=CIMD_CLIENT,
            code_challenge=CHALLENGE,
            redirect_uri=AnyUrl(REDIRECT),
            redirect_uri_provided_explicitly=True,
        )

        with pytest.raises(TokenError) as refused:
            await provider.exchange_authorization_code(await _client(provider), orphan)

        assert refused.value.error == "invalid_grant"
        assert refused.value.error_description == "authorization code names no user"


@pytest.fixture
async def connected(
    provider: GaiaAuthorizationServerProvider, user_id: str, captured: MagicMock
) -> tuple[OAuthClientInformationFull, str, str]:
    """Connect an app through the code exchange; yields (client, grant_id, refresh_token)."""
    client = await _client(provider)
    code = await _code(provider, user_id, ConnectedAppAccess.READ_WRITE)
    loaded = await provider.load_authorization_code(client, code)
    assert loaded is not None
    tokens = await provider.exchange_authorization_code(client, loaded)
    grant = await grants.live_grant_for_app(user_id, CIMD_CLIENT)
    assert grant is not None and tokens.refresh_token is not None
    return client, grant.id, tokens.refresh_token


class TestRefresh:
    async def test_a_refresh_token_loads_as_its_grant(
        self,
        provider: GaiaAuthorizationServerProvider,
        connected: tuple[OAuthClientInformationFull, str, str],
        user_id: str,
    ) -> None:
        client, grant_id, refresh_token = connected
        held = await grants.credential_for_refresh_token(refresh_token)
        assert held is not None

        loaded = await provider.load_refresh_token(client, refresh_token)

        assert loaded == GrantRefreshToken(
            token=refresh_token,
            client_id=CIMD_CLIENT,
            scopes=["gaia:read", "gaia:write"],
            subject=user_id,
            resource=str(ADDRESSES.resource),
            grant_id=grant_id,
            credential_id=held.credential.id,
        )
        assert await provider.load_refresh_token(client, "made-up") is None

    async def test_exchanging_rotates_the_refresh_token_and_mints_a_token_within_the_asked_scopes(
        self,
        provider: GaiaAuthorizationServerProvider,
        connected: tuple[OAuthClientInformationFull, str, str],
    ) -> None:
        client, grant_id, refresh_token = connected
        loaded = await provider.load_refresh_token(client, refresh_token)
        assert loaded is not None

        tokens = await provider.exchange_refresh_token(client, loaded, ["gaia:read"])

        assert tokens.refresh_token not in (None, refresh_token)
        assert tokens.scope == "gaia:read"
        caller = await access.resolve_access(tokens.access_token)
        assert caller is not None and caller.principal.scopes == frozenset({ConnectedAppScope.READ})

    async def test_a_refresh_within_every_scope_names_them_all_for_an_hour(
        self,
        provider: GaiaAuthorizationServerProvider,
        connected: tuple[OAuthClientInformationFull, str, str],
    ) -> None:
        client, _, refresh_token = connected
        loaded = await provider.load_refresh_token(client, refresh_token)
        assert loaded is not None

        tokens = await provider.exchange_refresh_token(client, loaded, loaded.scopes)

        assert tokens.scope == "gaia:read gaia:write"
        assert tokens.expires_in == 3600

    async def test_a_replayed_refresh_token_still_loads_so_its_exchange_revokes_the_grant(
        self,
        provider: GaiaAuthorizationServerProvider,
        connected: tuple[OAuthClientInformationFull, str, str],
        fake_redis: fakeredis.aioredis.FakeRedis,
    ) -> None:
        client, grant_id, old_token = connected
        loaded_old = await provider.load_refresh_token(client, old_token)
        assert loaded_old is not None
        await provider.exchange_refresh_token(client, loaded_old, loaded_old.scopes)
        await forget_retry_records(fake_redis)

        replayed = await provider.load_refresh_token(client, old_token)
        assert replayed is not None, "a load that drops the old token never reaches rotate()"
        with pytest.raises(TokenError) as refused:
            await provider.exchange_refresh_token(client, replayed, replayed.scopes)

        assert refused.value.error == "invalid_grant"
        assert await grants.live_credential(grant_id, replayed.credential_id) is None

    async def test_a_revoked_grants_token_is_an_invalid_grant(
        self,
        provider: GaiaAuthorizationServerProvider,
        connected: tuple[OAuthClientInformationFull, str, str],
        user_id: str,
    ) -> None:
        client, grant_id, refresh_token = connected
        loaded = await provider.load_refresh_token(client, refresh_token)
        assert loaded is not None
        await grants.revoke_grant(user_id, grant_id)

        with pytest.raises(TokenError) as refused:
            await provider.exchange_refresh_token(client, loaded, loaded.scopes)

        assert refused.value.error == "invalid_grant"
        assert refused.value.error_description == "refresh token is no longer valid"

    async def test_a_rotation_whose_retry_record_was_not_stored_is_a_server_error_and_keeps_the_grant(
        self,
        provider: GaiaAuthorizationServerProvider,
        connected: tuple[OAuthClientInformationFull, str, str],
        fake_redis: fakeredis.aioredis.FakeRedis,
    ) -> None:
        client, grant_id, refresh_token = connected
        loaded = await provider.load_refresh_token(client, refresh_token)
        assert loaded is not None

        with (
            patch.object(fake_redis, "set", AsyncMock(side_effect=RedisConnectionError("down"))),
            pytest.raises(RetryRecordNotStored),
        ):
            await provider.exchange_refresh_token(client, loaded, loaded.scopes)

        held = await grants.live_credential(grant_id, loaded.credential_id)
        assert held is not None and held.grant.status == ConnectedAppGrantStatus.ACTIVE
        assert (await grants.rotate(refresh_token)).credential_id == loaded.credential_id


class TestRevocation:
    async def test_revoking_the_only_devices_refresh_token_ends_the_connection_as_the_apps_doing(
        self,
        provider: GaiaAuthorizationServerProvider,
        connected: tuple[OAuthClientInformationFull, str, str],
        grant_store: InMemoryConnectedAppGrants,
    ) -> None:
        client, grant_id, refresh_token = connected
        loaded = await provider.load_refresh_token(client, refresh_token)
        assert loaded is not None

        await provider.revoke_token(loaded)

        assert await grants.live_credential(grant_id, loaded.credential_id) is None
        assert grant_store.rows[grant_id].revoke_reason == ConnectedAppRevokeReason.CLIENT

    async def test_revoking_an_access_token_forgets_that_token_alone(
        self,
        provider: GaiaAuthorizationServerProvider,
        connected: tuple[OAuthClientInformationFull, str, str],
    ) -> None:
        client, grant_id, refresh_token = connected
        device = await provider.load_refresh_token(client, refresh_token)
        assert device is not None
        minted = await access.mint_access_token(
            grant_id, device.credential_id, CIMD_CLIENT, ConnectedAppAccess.READ_WRITE
        )
        token = minted.token.get_secret_value()
        loaded = await provider.load_access_token(token)
        assert isinstance(loaded, AccessToken)
        assert loaded.scopes == ["gaia:read", "gaia:write"]
        assert loaded.resource == str(ADDRESSES.resource)
        record = await access.load_access_token(token)
        assert record is not None and loaded.expires_at == record.expires_at

        await provider.revoke_token(loaded)

        assert await provider.load_access_token(token) is None
        assert await grants.live_credential(grant_id, device.credential_id) is not None


async def _connect_device(
    provider: GaiaAuthorizationServerProvider, user_id: str, access_level: ConnectedAppAccess
) -> OAuthToken:
    """Run one device's consent and code exchange; returns the tokens that device holds."""
    client = await _client(provider)
    loaded = await provider.load_authorization_code(
        client, await _code(provider, user_id, access_level)
    )
    assert loaded is not None
    return await provider.exchange_authorization_code(client, loaded)


async def _refresh(provider: GaiaAuthorizationServerProvider, refresh_token: str) -> OAuthToken:
    """Refresh as the app does, asking for everything the refresh token holds."""
    client = await _client(provider)
    loaded = await provider.load_refresh_token(client, refresh_token)
    if loaded is None:
        raise TokenError("invalid_grant", "refresh token does not exist")
    return await provider.exchange_refresh_token(client, loaded, loaded.scopes)


async def _scopes(tokens: OAuthToken) -> frozenset[ConnectedAppScope] | None:
    caller = await access.resolve_access(tokens.access_token)
    return None if caller is None else caller.principal.scopes


def _refresh_token(tokens: OAuthToken) -> str:
    assert tokens.refresh_token is not None
    return tokens.refresh_token


READ_ONLY = frozenset({ConnectedAppScope.READ})
READ_WRITE = frozenset({ConnectedAppScope.READ, ConnectedAppScope.WRITE})


@pytest.mark.usefixtures("captured")
class TestTwoDevices:
    """One app installed on two devices: one grant, one credential per device."""

    async def test_a_second_devices_consent_leaves_the_first_signed_in_with_its_own_access(
        self, provider: GaiaAuthorizationServerProvider, user_id: str
    ) -> None:
        laptop = await _connect_device(provider, user_id, ConnectedAppAccess.READ_WRITE)
        phone = await _connect_device(provider, user_id, ConnectedAppAccess.READ)

        laptop_again = await _refresh(provider, _refresh_token(laptop))
        phone_again = await _refresh(provider, _refresh_token(phone))

        assert laptop_again.scope == "gaia:read gaia:write"
        assert await _scopes(laptop_again) == READ_WRITE
        assert phone_again.scope == "gaia:read"
        assert await _scopes(phone_again) == READ_ONLY
        assert await _scopes(laptop) == READ_WRITE
        assert await _scopes(phone) == READ_ONLY

    async def test_narrowing_makes_every_device_read_only_and_a_later_write_consent_on_one_spares_the_other(
        self, provider: GaiaAuthorizationServerProvider, user_id: str
    ) -> None:
        laptop = await _connect_device(provider, user_id, ConnectedAppAccess.READ_WRITE)
        phone = await _connect_device(provider, user_id, ConnectedAppAccess.READ_WRITE)
        grant = await grants.live_grant_for_app(user_id, CIMD_CLIENT)
        assert grant is not None

        await grants.narrow_to_read(user_id, grant.id)

        assert await _scopes(laptop) == READ_ONLY
        assert await _scopes(phone) == READ_ONLY
        laptop = await _refresh(provider, _refresh_token(laptop))
        assert laptop.scope == "gaia:read"

        phone = await _connect_device(provider, user_id, ConnectedAppAccess.READ_WRITE)

        assert await _scopes(phone) == READ_WRITE
        assert await _scopes(laptop) == READ_ONLY
        assert (await _refresh(provider, _refresh_token(laptop))).scope == "gaia:read"

    async def test_disconnecting_in_settings_signs_out_every_device(
        self, provider: GaiaAuthorizationServerProvider, user_id: str
    ) -> None:
        devices = [
            await _connect_device(provider, user_id, ConnectedAppAccess.READ_WRITE),
            await _connect_device(provider, user_id, ConnectedAppAccess.READ),
        ]
        grant = await grants.live_grant_for_app(user_id, CIMD_CLIENT)
        assert grant is not None

        assert await grants.revoke_grant(user_id, grant.id) is True

        for tokens in devices:
            assert await _scopes(tokens) is None
            with pytest.raises(TokenError) as refused:
                await _refresh(provider, _refresh_token(tokens))
            assert refused.value.error == "invalid_grant"

    async def test_an_app_revoking_one_devices_refresh_token_leaves_the_other_and_the_last_ends_the_grant(
        self,
        provider: GaiaAuthorizationServerProvider,
        user_id: str,
        grant_store: InMemoryConnectedAppGrants,
    ) -> None:
        laptop = await _connect_device(provider, user_id, ConnectedAppAccess.READ_WRITE)
        phone = await _connect_device(provider, user_id, ConnectedAppAccess.READ)
        grant = await grants.live_grant_for_app(user_id, CIMD_CLIENT)
        assert grant is not None
        client = await _client(provider)

        phone_token = await provider.load_refresh_token(client, _refresh_token(phone))
        assert phone_token is not None
        await provider.revoke_token(phone_token)

        assert await _scopes(phone) is None
        with pytest.raises(TokenError):
            await _refresh(provider, _refresh_token(phone))
        laptop = await _refresh(provider, _refresh_token(laptop))
        assert await _scopes(laptop) == READ_WRITE

        laptop_token = await provider.load_refresh_token(client, _refresh_token(laptop))
        assert laptop_token is not None
        await provider.revoke_token(laptop_token)

        assert await grants.live_grant_for_app(user_id, CIMD_CLIENT) is None
        assert grant_store.rows[grant.id].revoke_reason == ConnectedAppRevokeReason.CLIENT

    @pytest.mark.parametrize("replaying", [0, 1])
    async def test_a_replay_on_either_device_signs_out_both(
        self,
        provider: GaiaAuthorizationServerProvider,
        user_id: str,
        fake_redis: fakeredis.aioredis.FakeRedis,
        grant_store: InMemoryConnectedAppGrants,
        replaying: int,
    ) -> None:
        devices = [
            await _connect_device(provider, user_id, ConnectedAppAccess.READ_WRITE),
            await _connect_device(provider, user_id, ConnectedAppAccess.READ),
        ]
        grant = await grants.live_grant_for_app(user_id, CIMD_CLIENT)
        assert grant is not None
        stolen = _refresh_token(devices[replaying])
        devices[replaying] = await _refresh(provider, stolen)
        await forget_retry_records(fake_redis)

        with pytest.raises(TokenError):
            await _refresh(provider, stolen)

        for tokens in devices:
            assert await _scopes(tokens) is None
            with pytest.raises(TokenError):
                await _refresh(provider, _refresh_token(tokens))
        assert grant_store.rows[grant.id].revoke_reason == ConnectedAppRevokeReason.REFRESH_REUSE
