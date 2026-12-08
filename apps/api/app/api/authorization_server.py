"""The root routes of the connected-apps authorization server: the library's, plus GAIA's metadata and revocation."""

from collections.abc import Awaitable, Callable
from enum import StrEnum
from functools import partial
from http import HTTPMethod
from typing import Literal

from mcp.server.auth.errors import stringify_pydantic_error
from mcp.server.auth.handlers.metadata import MetadataHandler
from mcp.server.auth.json_response import PydanticJSONResponse
from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.routes import (
    REVOCATION_PATH,
    build_metadata,
    cors_middleware,
    create_auth_routes,
    create_protected_resource_routes,
)
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.server.transport_security import DEFAULT_MAX_REQUEST_BODY_SIZE, RequestBodyLimitMiddleware
from mcp.shared.auth import OAuthMetadata
from pydantic import BaseModel, ValidationError
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from app.config.connected_apps import AuthorizationServerAddresses
from app.constants.connected_apps import (
    AUTHORIZATION_SERVER_METADATA_PATH,
    AUTHORIZATION_SERVER_PATHS,
    PUBLIC_CLIENT_AUTH_METHOD,
)
from app.models.connected_app import ConnectedAppScope
from app.services.connected_apps.provider import (
    GaiaAuthorizationServerProvider,
    GrantRefreshToken,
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
    revoke = Route(
        REVOCATION_PATH,
        endpoint=RequestBodyLimitMiddleware(
            cors_middleware(_revocation(provider), [HTTPMethod.POST, HTTPMethod.OPTIONS]),
            DEFAULT_MAX_REQUEST_BODY_SIZE,
        ),
        methods=[HTTPMethod.POST, HTTPMethod.OPTIONS],
    )
    replaced = {AUTHORIZATION_SERVER_METADATA_PATH: metadata, REVOCATION_PATH: revoke}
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
    token_type_hint: TokenTypeHint | None = None
    client_id: str
    client_secret: str | None = None


def _revocation(
    provider: GaiaAuthorizationServerProvider,
) -> Callable[[Request], Awaitable[Response]]:
    """Build the library's revocation handler with a form model public clients can satisfy."""
    authenticator = ClientAuthenticator(provider)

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
        if form.token_type_hint is TokenTypeHint.REFRESH:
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
