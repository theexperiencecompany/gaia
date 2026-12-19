"""The root routes of the connected-apps authorization server: the library's, plus GAIA's metadata, token and revocation."""

import base64
from collections.abc import Awaitable, Callable
from enum import StrEnum
from functools import partial
import hmac
from http import HTTPMethod
from typing import Literal, override
from urllib.parse import unquote

from mcp.server.auth.errors import stringify_pydantic_error
from mcp.server.auth.handlers.metadata import MetadataHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.json_response import PydanticJSONResponse
from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.routes import (
    REVOCATION_PATH,
    TOKEN_PATH,
    build_metadata,
    cors_middleware,
    create_auth_routes,
    create_protected_resource_routes,
)
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.server.streamable_http import MCP_PROTOCOL_VERSION_HEADER
from mcp.server.transport_security import DEFAULT_MAX_REQUEST_BODY_SIZE, RequestBodyLimitMiddleware
from mcp.shared.auth import OAuthClientInformationFull, OAuthMetadata
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route, request_response
from starlette.types import ASGIApp

from app.config.connected_apps import AuthorizationServerAddresses
from app.constants.connected_apps import (
    AUTHORIZATION_SERVER_METADATA_PATH,
    AUTHORIZATION_SERVER_PATHS,
    CLIENT_SECRET_BASIC_AUTH_METHOD,
    CLIENT_SECRET_POST_AUTH_METHOD,
    PUBLIC_CLIENT_AUTH_METHOD,
)
from app.models.connected_app_models import ConnectedAppScope
from app.services.connected_apps import clients
from app.services.connected_apps.provider import (
    GaiaAuthorizationServerProvider,
    GrantRefreshToken,
    client_information,
)

_SCOPES = [scope.value for scope in ConnectedAppScope]
_RESOURCE_NAME = "GAIA"


def authorization_server_routes(addresses: AuthorizationServerAddresses) -> list[Route]:
    """Build the OAuth routes to mount at the root, with the metadata GAIA actually serves.

    Raises RuntimeError when the paths differ from AUTHORIZATION_SERVER_PATHS: a library
    upgrade that moves a path must fail the boot, not escape the auth and paywall exemptions.
    """
    registration = ClientRegistrationOptions(
        enabled=True, valid_scopes=_SCOPES, default_scopes=_SCOPES
    )
    revocation = RevocationOptions(enabled=True)
    provider = GaiaAuthorizationServerProvider(addresses)
    authenticator = GaiaClientAuthenticator()
    routes = create_auth_routes(
        provider,
        addresses.issuer,
        client_registration_options=registration,
        revocation_options=revocation,
    )
    metadata = Route(
        AUTHORIZATION_SERVER_METADATA_PATH,
        endpoint=cors_middleware(
            MetadataHandler(_metadata(addresses, registration, revocation)).handle,
            [HTTPMethod.GET, HTTPMethod.OPTIONS],
        ),
        methods=[HTTPMethod.GET, HTTPMethod.OPTIONS],
    )
    token = Route(
        TOKEN_PATH,
        endpoint=_client_endpoint(TokenHandler(provider, authenticator).handle),
        methods=[HTTPMethod.POST, HTTPMethod.OPTIONS],
    )
    revoke = Route(
        REVOCATION_PATH,
        endpoint=_client_endpoint(_revocation(provider, authenticator)),
        methods=[HTTPMethod.POST, HTTPMethod.OPTIONS],
    )
    replaced = {
        AUTHORIZATION_SERVER_METADATA_PATH: metadata,
        TOKEN_PATH: token,
        REVOCATION_PATH: revoke,
    }
    routes = [replaced.get(route.path, route) for route in routes]
    routes.extend(
        create_protected_resource_routes(
            addresses.resource,
            [addresses.issuer],
            scopes_supported=_SCOPES,
            resource_name=_RESOURCE_NAME,
        )
    )
    paths = {route.path for route in routes}
    if paths != AUTHORIZATION_SERVER_PATHS:
        raise RuntimeError(
            f"authorization server routes {sorted(paths)} differ from "
            f"AUTHORIZATION_SERVER_PATHS {sorted(AUTHORIZATION_SERVER_PATHS)}"
        )
    return routes


def _client_endpoint(handler: Callable[[Request], Awaitable[Response]]) -> ASGIApp:
    """Serve an endpoint an app's client posts to as the library serves its own: CORS outermost, so a 413 carries it."""
    return CORSMiddleware(
        app=RequestBodyLimitMiddleware(request_response(handler), DEFAULT_MAX_REQUEST_BODY_SIZE),
        allow_origins=["*"],
        allow_methods=[HTTPMethod.POST, HTTPMethod.OPTIONS],
        allow_headers=[MCP_PROTOCOL_VERSION_HEADER],
    )


class _ClientCredentials(BaseModel):
    """The client fields of a token or revocation form (RFC 6749 section 2.3.1)."""

    model_config = ConfigDict(extra="ignore")

    client_id: str = Field(min_length=1)
    client_secret: str | None = None


class GaiaClientAuthenticator(ClientAuthenticator):
    """The library's client authentication, checking a registered secret against its stored SHA-256."""

    def __init__(self) -> None:
        """Take no provider: the registry's row carries the secret hash the provider's client drops."""

    @override
    async def authenticate_request(self, request: Request) -> OAuthClientInformationFull:
        try:
            form = _ClientCredentials.model_validate(dict(await request.form()))
        except ValidationError as missing:
            raise AuthenticationError("Missing client_id") from missing
        stored = await clients.get_client(form.client_id)
        if stored is None:
            raise AuthenticationError("Invalid client_id")
        client = client_information(stored)
        presented = _presented_secret(request.headers.get("Authorization"), form, client)
        if stored.client_secret_hash is not None:
            if not presented:
                raise AuthenticationError("Client secret is required")
            if not hmac.compare_digest(
                stored.client_secret_hash, clients.hash_client_secret(presented)
            ):
                raise AuthenticationError("Invalid client_secret")
        return client


def _presented_secret(
    authorization: str | None, form: _ClientCredentials, client: OAuthClientInformationFull
) -> str | None:
    """Read the secret from where the app registered to send it; None for a public client."""
    method = client.token_endpoint_auth_method
    if method == CLIENT_SECRET_BASIC_AUTH_METHOD:
        return _basic_secret(authorization, form.client_id)
    if method == CLIENT_SECRET_POST_AUTH_METHOD:
        return form.client_secret
    if method == PUBLIC_CLIENT_AUTH_METHOD:
        return None
    raise AuthenticationError(f"Unsupported auth method: {method}")


def _basic_secret(header: str | None, client_id: str) -> str:
    """Read the secret of an RFC 6749 section 2.3.1 Basic header, whose id must be the form's client_id."""
    if header is None or not header.startswith("Basic "):
        raise AuthenticationError("Missing or invalid Basic authentication in Authorization header")
    try:
        decoded = base64.b64decode(header.removeprefix("Basic ")).decode()
    except ValueError as malformed:
        raise AuthenticationError("Invalid Basic authentication header") from malformed
    basic_id, separator, secret = decoded.partition(":")
    if not separator:
        raise AuthenticationError("Invalid Basic authentication header")
    if unquote(basic_id) != client_id:
        raise AuthenticationError("Client ID mismatch in Basic auth")
    return unquote(secret)


def _metadata(
    addresses: AuthorizationServerAddresses,
    registration: ClientRegistrationOptions,
    revocation: RevocationOptions,
) -> OAuthMetadata:
    """Correct the library's RFC 8414 document: GAIA takes public clients and metadata-document ids."""
    metadata = build_metadata(addresses.issuer, None, registration, revocation)
    metadata.client_id_metadata_document_supported = True
    for methods in (
        metadata.token_endpoint_auth_methods_supported,
        metadata.revocation_endpoint_auth_methods_supported,
    ):
        if methods is not None and PUBLIC_CLIENT_AUTH_METHOD not in methods:
            methods.append(PUBLIC_CLIENT_AUTH_METHOD)
    return metadata


class TokenTypeHint(StrEnum):
    """Which kind of token a revocation names first (RFC 7009 section 2.1)."""

    ACCESS = "access_token"
    REFRESH = "refresh_token"


class _RevocationRequest(BaseModel):
    """RFC 7009's form; a public client sends no client_secret, which mcp 1.30's model requires."""

    token: str
    # RFC 7009 section 2.2: a hint the server does not know is ignored, never refused.
    token_type_hint: str | None = None
    client_id: str
    client_secret: str | None = None


def _revocation(
    provider: GaiaAuthorizationServerProvider, authenticator: GaiaClientAuthenticator
) -> Callable[[Request], Awaitable[Response]]:
    """Build the library's revocation handler with a form model public clients can satisfy."""

    async def revoke(request: Request) -> Response:
        try:
            client = await authenticator.authenticate_request(request)
        except AuthenticationError as refused:
            return PydanticJSONResponse(
                status_code=401,
                content=_RevocationError(
                    error="unauthorized_client", error_description=refused.message
                ),
            )
        try:
            form = _RevocationRequest.model_validate(dict(await request.form()))
        except ValidationError as invalid:
            return PydanticJSONResponse(
                status_code=400,
                content=_RevocationError(
                    error="invalid_request", error_description=stringify_pydantic_error(invalid)
                ),
            )
        loaders: list[Callable[[str], Awaitable[AccessToken | GrantRefreshToken | None]]] = [
            provider.load_access_token,
            partial(provider.load_refresh_token, client),
        ]
        if form.token_type_hint == TokenTypeHint.REFRESH:
            loaders.reverse()
        found = await _first_loaded(loaders, form.token)
        # RFC 7009 answers 200 for an unknown token or another client's, without revoking anything.
        if found is not None and found.client_id == client.client_id:
            await provider.revoke_token(found)
        return Response(headers=_NO_STORE)

    return revoke


async def _first_loaded(
    loaders: list[Callable[[str], Awaitable[AccessToken | GrantRefreshToken | None]]], token: str
) -> AccessToken | GrantRefreshToken | None:
    for load in loaders:
        if (found := await load(token)) is not None:
            return found
    return None


class _RevocationError(BaseModel):
    error: Literal["invalid_request", "unauthorized_client"]
    error_description: str | None = None


_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
