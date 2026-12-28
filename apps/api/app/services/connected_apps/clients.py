"""The connected-app client registry: DCR registrations and cached client metadata documents."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
from http import HTTPMethod
from urllib.parse import urlparse, urlsplit

import anyio
import httpx
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata
from pydantic import ValidationError

from app.constants.connected_apps import (
    CIMD_DOCUMENT_TTL,
    CIMD_FETCH_TIMEOUT_SECONDS,
    CLIENT_METADATA_MAX_BYTES,
    PUBLIC_CLIENT_AUTH_METHOD,
    REFUSED_REDIRECT_SCHEMES,
    UNUSED_CLIENT_RETENTION,
)
from app.db.repositories.connected_app_clients import connected_app_client_repository
from app.db.unit_of_work import unit_of_work
from app.models.connected_app_models import (
    ConnectedAppClientDocument,
    ConnectedAppRegistration,
    ConnectedAppScope,
)
from app.models.execute_models import ConnectedApp
from app.utils.mcp_oauth_utils import is_localhost_url
from app.utils.url_safety import DnsResolutionFailed, endpoint_http_client
from shared.py.wide_events import log


class ClientMetadataUnavailable(Exception):
    """The app's document host did not answer; a server error the app retries, never "no such client"."""


class ClientNotRegistrable(Exception):
    """The registration carries no client_id the library minted."""


class RedirectUriRefused(Exception):
    """A redirect URI the browser would run as script, read locally, or send over plain web."""


_GRANTED_SCOPES = frozenset(scope.value for scope in ConnectedAppScope)
_IDENTITY = "identity"


@dataclass(frozen=True, slots=True)
class ClientIdentity:
    """What every surface shows for an app: a CIMD app is vouched for by the host of its document."""

    name: str
    identity_host: str
    verified: bool
    logo_uri: str | None
    redirect_host: str


async def get_client(client_id: str) -> ConnectedAppClientDocument | None:
    """Look an app up by its id, fetching an https id's document when absent or past its TTL.

    An invalid document is no client. An unreachable host raises ClientMetadataUnavailable,
    unless a stored copy exists: then the stored copy is served and the failure logged.
    """
    if ConnectedAppRegistration.of(client_id) is ConnectedAppRegistration.DCR:
        return await connected_app_client_repository.get(client_id)
    stored = await connected_app_client_repository.get(client_id)
    # Judged on the copy returned, so a concurrent store can never vouch for a stale read.
    if stored is not None and stored.refreshed_at > datetime.now(UTC) - CIMD_DOCUMENT_TTL:
        return stored
    try:
        metadata = await _fetch_document(client_id)
    except ClientMetadataUnavailable:
        if stored is None:
            raise
        log.warning(
            "[connected_apps] client metadata document unreachable, serving the stored copy",
            document_host=urlparse(client_id).hostname,
        )
        return stored
    if metadata is None:
        return None
    return await _store(
        client_id,
        metadata,
        client_secret_hash=None,
        issued_at=stored.client_id_issued_at if stored is not None else datetime.now(UTC),
    )


@unit_of_work
async def register_dcr_client(client: OAuthClientInformationFull) -> None:
    """Store a registration the library validated and minted.

    Only the secret's hash is stored; the library returns the secret to the app once.
    """
    if client.client_id is None or client.client_id_issued_at is None:
        raise ClientNotRegistrable("registration has no client_id or issue time")
    if ConnectedAppRegistration.of(client.client_id) is not ConnectedAppRegistration.DCR:
        raise ClientNotRegistrable("an https client_id is a metadata document, not a registration")
    if not _redirect_uris_allowed(client):
        raise RedirectUriRefused(
            "a redirect URI must be https, loopback http, or an app's own scheme"
        )
    metadata = _as_metadata(client)
    if len(metadata.model_dump_json().encode()) > CLIENT_METADATA_MAX_BYTES:
        raise ClientNotRegistrable("registration metadata is too large")
    await _store(
        client.client_id,
        metadata,
        client_secret_hash=None
        if client.client_secret is None
        else hash_client_secret(client.client_secret),
        issued_at=datetime.fromtimestamp(client.client_id_issued_at, UTC),
    )


async def prune_unused_clients() -> list[str]:
    """Delete clients with no ACTIVE grant whose last registration or fetch is past the retention.

    A pruned DCR app re-registers (invalid_client); a pruned CIMD document is fetched again on
    its next use. Returns the ids it deleted.
    """
    pruned = await connected_app_client_repository.prune_unused(
        datetime.now(UTC) - UNUSED_CLIENT_RETENTION
    )
    if pruned:
        log.set(connected_app={"clients_pruned": len(pruned)})
    return list(pruned)


def hash_client_secret(secret: str) -> str:
    """SHA-256 of a registered app's client secret, which is what we persist and never the plaintext."""
    return hashlib.sha256(secret.encode()).hexdigest()


def client_identity(
    client: ConnectedAppClientDocument, redirect_uri: str | None = None
) -> ClientIdentity:
    """Describe an app for the consent page and Settings.

    A CIMD app is verified and known by its document's host; a DCR app's name is self-asserted
    (anyone can register "Claude"), so it is known by where approving sends the user: the
    request's redirect_uri on the consent page, the first registered one in Settings.
    """
    metadata = client.client_metadata
    if redirect_uri is None and metadata.redirect_uris:
        redirect_uri = str(metadata.redirect_uris[0])
    redirect_host = _host_of(redirect_uri) if redirect_uri is not None else ""
    verified = client.registration is ConnectedAppRegistration.CIMD
    identity_host = _host_of(client.client_id) if verified else redirect_host
    logo = str(metadata.logo_uri) if metadata.logo_uri is not None else None
    return ClientIdentity(
        name=metadata.client_name or identity_host,
        identity_host=identity_host,
        verified=verified,
        logo_uri=logo if logo is not None and logo.startswith("https://") else None,
        redirect_host=redirect_host,
    )


async def connected_app(grant_id: str, client_id: str) -> ConnectedApp:
    """Return the app on a grant by the name the user knows it by, as consent and Settings show it."""
    client = await get_client(client_id)
    if client is None:
        raise RuntimeError(  # pragma: no mutate
            f"connected app {client_id} has an active grant but no client"  # pragma: no mutate
        )
    return ConnectedApp(grant_id=grant_id, name=client_identity(client).name)


def _host_of(url: str) -> str:
    parsed = urlparse(url)
    return parsed.hostname or parsed.scheme


@unit_of_work
async def _store(
    client_id: str,
    metadata: OAuthClientMetadata,
    *,
    client_secret_hash: str | None,
    issued_at: datetime,
) -> ConnectedAppClientDocument:
    """Store an app and prune unused ones: pruning on every write that grows the table bounds it."""
    await prune_unused_clients()
    now = datetime.now(UTC)
    # Two first fetches of one document race to the same row; the upsert keeps the first issue time.
    return await connected_app_client_repository.store(
        ConnectedAppClientDocument(
            client_id=client_id,
            client_metadata=metadata,
            client_secret_hash=client_secret_hash,
            client_id_issued_at=issued_at,
            refreshed_at=now,
        )
    )


def _as_metadata(client: OAuthClientInformationFull) -> OAuthClientMetadata:
    return OAuthClientMetadata.model_validate(client.model_dump())


async def _fetch_document(url: str) -> OAuthClientMetadata | None:
    """GET a client metadata document; None when it is not a valid public client for this id.

    No redirects (the document lives at its client_id or nowhere), CIMD_FETCH_TIMEOUT_SECONDS in all,
    at most CLIENT_METADATA_MAX_BYTES, public addresses only.
    """
    try:
        with anyio.fail_after(CIMD_FETCH_TIMEOUT_SECONDS):
            body = await _read_document(url)
    except TimeoutError as stalled:
        raise ClientMetadataUnavailable("document host did not finish in time") from stalled
    if body is None:
        return None
    return _validate_document(url, body)


async def _read_document(url: str) -> bytes | None:
    try:
        async with (
            # Any caller can name a document, so the fetch reaches public addresses only, on self-host too.
            endpoint_http_client(allow_private=False) as http,
            # Identity only: httpx decodes a compressed chunk before the size cap could see it.
            http.stream(HTTPMethod.GET, url, headers={"Accept-Encoding": _IDENTITY}) as response,
        ):
            if response.status_code >= 500:
                raise ClientMetadataUnavailable(f"document host answered {response.status_code}")
            if response.status_code != 200:
                log.warning(
                    "[connected_apps] client metadata document not served",
                    document_host=urlparse(url).hostname,
                    status=response.status_code,
                )
                return None
            if response.headers.get("Content-Encoding", _IDENTITY).lower() != _IDENTITY:
                log.warning(
                    "[connected_apps] client metadata document compressed",
                    document_host=urlparse(url).hostname,
                )
                return None
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > CLIENT_METADATA_MAX_BYTES:
                    log.warning(
                        "[connected_apps] client metadata document too large",
                        document_host=urlparse(url).hostname,
                    )
                    return None
    except DnsResolutionFailed as unresolved:
        raise ClientMetadataUnavailable(str(unresolved)) from unresolved
    except ValueError as refused:
        # The endpoint policy refused the address before dialing: a bad client, not an outage.
        log.warning(
            "[connected_apps] client metadata document address refused",
            document_host=urlparse(url).hostname,
            reason=str(refused),
        )
        return None
    except httpx.HTTPError as failure:
        raise ClientMetadataUnavailable(str(failure)) from failure
    return bytes(body)


def _validate_document(url: str, body: bytes) -> OAuthClientMetadata | None:
    try:
        document = OAuthClientInformationFull.model_validate_json(body)
    except ValidationError as invalid:
        log.warning(
            "[connected_apps] client metadata document malformed",
            document_host=urlparse(url).hostname,
            errors=invalid.error_count(),
        )
        return None
    public_client = (
        document.client_id == url
        and document.client_secret is None
        and document.token_endpoint_auth_method in (None, PUBLIC_CLIENT_AUTH_METHOD)
        and _redirect_uris_allowed(document)
    )
    if not public_client:
        log.warning(
            "[connected_apps] client metadata document is not a public client for its URL",
            document_host=urlparse(url).hostname,
        )
        return None
    metadata = _as_metadata(document)
    # The library's ClientAuthenticator refuses an unset method; a document app never holds a secret.
    metadata.token_endpoint_auth_method = PUBLIC_CLIENT_AUTH_METHOD
    if metadata.scope is not None:
        granted = [scope for scope in metadata.scope.split() if scope in _GRANTED_SCOPES]
        metadata.scope = " ".join(granted) or None
    return metadata


def loopback_redirect_registered(redirect_uri: str, registered: Iterable[str]) -> bool:
    """Whether a loopback http redirect matches a registration at any port (RFC 8252 section 7.3).

    Native apps bind a free port at runtime, so a registration names the host and path only.
    """
    # urlsplit keeps ;params in the path, so every part but the port must match.
    asked = urlsplit(redirect_uri)
    if asked.scheme != "http" or not is_localhost_url(redirect_uri):
        return False
    return any(
        (candidate.scheme, candidate.hostname, candidate.path, candidate.query)
        == (asked.scheme, asked.hostname, asked.path, asked.query)
        for candidate in map(urlsplit, registered)
    )


def _redirect_uris_allowed(metadata: OAuthClientMetadata) -> bool:
    """Require redirect URIs, each https, loopback http (RFC 8252), or an app scheme a browser does not run."""
    if not metadata.redirect_uris:
        return False
    for uri in metadata.redirect_uris:
        scheme = urlparse(str(uri)).scheme.lower()
        if scheme in REFUSED_REDIRECT_SCHEMES or (
            scheme == "http" and not is_localhost_url(str(uri))
        ):
            return False
    return True
