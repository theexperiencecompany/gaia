"""The mcp library's authorization-server provider, implemented on GAIA's connected-apps services."""

from collections.abc import Iterable
from typing import override

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl

from app.config.connected_apps import AuthorizationServerAddresses
from app.constants.connected_apps import CONSENT_REQUEST_PARAM
from app.models.connected_app_models import (
    ConnectedAppAccess,
    ConnectedAppClientDocument,
    ConnectedAppRegistration,
    ConnectedAppScope,
)
from app.services.connected_apps import access, clients, consent, grants
from app.services.connected_apps.consent import PendingAuthorization
from app.services.refresh_credential import (
    CredentialRevoked,
    InvalidRefreshToken,
    RetryRecordNotStored,
)
from shared.py.wide_events import log

#: What an app may ask for when its registration names no scope; one rule for both kinds.
_EVERY_SCOPE = " ".join(scope.value for scope in ConnectedAppScope)


class GrantRefreshToken(RefreshToken):
    """A refresh token the library carries from load to exchange or revoke, naming its grant and device."""

    grant_id: str
    credential_id: str


class GaiaAuthorizationServerProvider(
    OAuthAuthorizationServerProvider[AuthorizationCode, GrantRefreshToken, AccessToken]
):
    """Adapt the library's protocol onto the client registry, consent, grants and access tokens."""

    def __init__(self, addresses: AuthorizationServerAddresses) -> None:
        self._addresses = addresses

    @override
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        stored = await clients.get_client(client_id)
        return None if stored is None else client_information(stored)

    @override
    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        try:
            await clients.register_dcr_client(client_info)
        except clients.RedirectUriRefused as refused:
            raise RegistrationError("invalid_redirect_uri", str(refused)) from refused
        except clients.ClientNotRegistrable as refused:
            raise RegistrationError("invalid_client_metadata", str(refused)) from refused

    @override
    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        if params.resource not in (None, str(self._addresses.resource)):
            raise AuthorizeError("invalid_request", "resource must be this server's MCP endpoint")
        if client.client_id is None:
            raise AuthorizeError("unauthorized_client")
        # An omitted scope asks for what the app registered, never more (RFC 6749 section 3.3).
        requested = (
            (client.scope or _EVERY_SCOPE).split() if params.scopes is None else params.scopes
        )
        offered = ConnectedAppAccess.of(_scopes(requested))
        pending = PendingAuthorization(
            client_id=client.client_id,
            redirect_uri=str(params.redirect_uri),
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            code_challenge=params.code_challenge,
            state=params.state,
            offered=offered,
        )
        try:
            request_id = await consent.open_consent(pending)
        except Exception as failure:
            # The library's authorize handler answers server_error and logs through stdlib
            # logging, which never reaches the wide event; record the cause here first.
            log.error(
                "[connected_apps] could not park an authorize request",
                error_type=type(failure).__name__,
                error=str(failure),
            )
            raise
        return f"{self._addresses.consent_page}?{CONSENT_REQUEST_PARAM}={request_id}"

    @override
    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        # Consumed on load: a failed PKCE check burns the code, as RFC 6749 wants.
        issued = await consent.redeem_code(authorization_code)
        if issued is None:
            return None
        return AuthorizationCode(
            code=authorization_code,
            scopes=[scope.value for scope in issued.access.scopes],
            expires_at=issued.expires_at,
            client_id=issued.client_id,
            code_challenge=issued.code_challenge,
            redirect_uri=AnyUrl(issued.redirect_uri),
            redirect_uri_provided_explicitly=issued.redirect_uri_provided_explicitly,
            resource=str(self._addresses.resource),
            subject=issued.user_id,
        )

    @override
    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        if authorization_code.subject is None:
            raise TokenError("invalid_grant", "authorization code names no user")
        scopes = _scopes(authorization_code.scopes)
        issued = await grants.authorize_grant(
            authorization_code.subject,
            authorization_code.client_id,
            scopes,
            ConnectedAppRegistration.of(authorization_code.client_id).value,
        )
        minted = await access.mint_access_token(
            issued.grant_id,
            issued.credential_id,
            authorization_code.client_id,
            ConnectedAppAccess.of(scopes),
        )
        return OAuthToken(
            access_token=minted.token.get_secret_value(),
            expires_in=minted.expires_in,
            scope=" ".join(authorization_code.scopes),
            refresh_token=issued.refresh_token.get_secret_value(),
        )

    @override
    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> GrantRefreshToken | None:
        held = await grants.credential_for_refresh_token(refresh_token)
        if held is None or held.grant.client_id != client.client_id:
            return None
        return GrantRefreshToken(
            token=refresh_token,
            client_id=held.grant.client_id,
            scopes=[scope.value for scope in held.access.scopes],
            subject=held.grant.user_id,
            resource=str(self._addresses.resource),
            grant_id=held.grant.id,
            credential_id=held.credential.id,
        )

    @override
    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: GrantRefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        try:
            rotated = await grants.rotate(refresh_token.token)
        except (InvalidRefreshToken, CredentialRevoked) as refused:
            raise TokenError("invalid_grant", "refresh token is no longer valid") from refused
        except RetryRecordNotStored:
            # Not invalid_grant: the token still works, and that answer would make the app
            # throw it away. A server error is what the app retries.
            log.error(
                "[connected_apps] refresh rotation abandoned, retry record not stored",
                grant_id=refresh_token.grant_id,
                credential_id=refresh_token.credential_id,
            )
            raise
        minted = await access.mint_access_token(
            refresh_token.grant_id,
            rotated.credential_id,
            refresh_token.client_id,
            ConnectedAppAccess.of(_scopes(scopes)),
        )
        return OAuthToken(
            access_token=minted.token.get_secret_value(),
            expires_in=minted.expires_in,
            scope=" ".join(scopes),
            refresh_token=rotated.refresh_token,
        )

    @override
    async def load_access_token(self, token: str) -> AccessToken | None:
        # Only the revocation endpoint loads a token this way; /mcp resolves through access.resolve_access.
        record = await access.load_access_token(token)
        if record is None:
            return None
        return AccessToken(
            token=token,
            client_id=record.client_id,
            scopes=[scope.value for scope in record.ceiling.scopes],
            expires_at=record.expires_at,
            resource=str(self._addresses.resource),
        )

    @override
    async def revoke_token(self, token: AccessToken | GrantRefreshToken) -> None:
        # RFC 7009 leaves revoking the refresh token along with an access token optional, and an
        # app that revokes its old access token after each refresh must not disconnect itself.
        if isinstance(token, GrantRefreshToken):
            await grants.revoke_credential_by_app(token.credential_id)
        else:
            await access.forget_access_token(token.token)


class _ClientInformation(OAuthClientInformationFull):
    """An app's registration as the library reads it, matching a loopback redirect at any port."""

    @override
    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        if redirect_uri is not None and clients.loopback_redirect_registered(
            str(redirect_uri), (str(uri) for uri in self.redirect_uris or [])
        ):
            return redirect_uri
        return super().validate_redirect_uri(redirect_uri)


def client_information(stored: ConnectedAppClientDocument) -> OAuthClientInformationFull:
    """Describe a stored app as the library reads it, without the secret hash only GAIA's authenticator checks."""
    metadata = stored.client_metadata
    return _ClientInformation(
        **metadata.model_dump(exclude={"scope"}),
        scope=metadata.scope or _EVERY_SCOPE,
        client_id=stored.client_id,
        client_id_issued_at=int(stored.client_id_issued_at.timestamp()),
    )


def _scopes(names: Iterable[str]) -> list[ConnectedAppScope]:
    return [ConnectedAppScope(name) for name in names]
