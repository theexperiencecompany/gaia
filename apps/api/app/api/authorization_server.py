"""The root routes of the connected-apps authorization server: the library's, plus GAIA's metadata."""

from mcp.server.auth.handlers.metadata import MetadataHandler
from mcp.server.auth.routes import (
    build_metadata,
    cors_middleware,
    create_auth_routes,
    create_protected_resource_routes,
)
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthMetadata
from starlette.routing import Route

from app.config.connected_apps import AuthorizationServerAddresses
from app.constants.connected_apps import (
    AUTHORIZATION_SERVER_METADATA_PATH,
    AUTHORIZATION_SERVER_PATHS,
)
from app.models.connected_app import ConnectedAppScope
from app.services.connected_apps.provider import GaiaAuthorizationServerProvider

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
    routes = create_auth_routes(
        GaiaAuthorizationServerProvider(addresses),
        addresses.issuer,
        client_registration_options=registration,
        revocation_options=revocation,
    )
    metadata = Route(
        AUTHORIZATION_SERVER_METADATA_PATH,
        endpoint=cors_middleware(
            MetadataHandler(_metadata(addresses, registration, revocation)).handle,
            ["GET", "OPTIONS"],
        ),
        methods=["GET", "OPTIONS"],
    )
    routes = [
        metadata if route.path == AUTHORIZATION_SERVER_METADATA_PATH else route for route in routes
    ]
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
        if methods is not None and "none" not in methods:
            methods.append("none")
    return metadata
