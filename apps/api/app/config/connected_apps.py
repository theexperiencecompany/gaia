"""Whether this deployment runs the connected-apps authorization server, and at which URLs."""

from dataclasses import dataclass
from functools import cache

from mcp.server.auth.routes import build_resource_metadata_url, validate_issuer_url
from pydantic import AnyHttpUrl

from app.config.settings import settings
from app.constants.connected_apps import CONSENT_PAGE_PATH, MCP_RESOURCE_PATH
from app.constants.log_tags import LogTag
from shared.py.wide_events import log


@dataclass(frozen=True, slots=True)
class AuthorizationServerAddresses:
    """Every URL the authorization server and the /mcp resource advertise."""

    issuer: AnyHttpUrl
    resource: AnyHttpUrl
    resource_metadata: AnyHttpUrl
    consent_page: str


@cache
def authorization_server_addresses() -> AuthorizationServerAddresses | None:
    """Return the server's addresses, or None when HOST is not an issuer OAuth clients accept.

    The library's validate_issuer_url is the rule (https, or plain http on localhost). None is
    logged once with the fix, and every reader branches on it so a plain-http self-host boots.
    """
    issuer = AnyHttpUrl(settings.HOST)
    try:
        validate_issuer_url(issuer)
    except ValueError as refusal:
        log.warning(
            f"{LogTag.STARTUP} Connected apps are off: HOST is not an https origin, "
            "so no OAuth client would accept it as an issuer",
            reason=str(refusal),
        )
        return None
    resource = AnyHttpUrl(f"{settings.HOST}{MCP_RESOURCE_PATH}")
    return AuthorizationServerAddresses(
        issuer=issuer,
        resource=resource,
        resource_metadata=build_resource_metadata_url(resource),
        consent_page=f"{settings.FRONTEND_URL}{CONSENT_PAGE_PATH}",
    )
