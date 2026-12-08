"""The connected-app client registry: DCR registrations and cached client metadata documents."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
from http import HTTPMethod
from urllib.parse import urlparse

import anyio
import httpx
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata
from pydantic import ValidationError
from sqlalchemy import delete, exists, select
from sqlalchemy.dialects.postgresql import insert

from app.constants.connected_apps import (
    CIMD_DOCUMENT_MAX_BYTES,
    CIMD_DOCUMENT_TTL,
    CIMD_FETCH_TIMEOUT_SECONDS,
    PUBLIC_CLIENT_AUTH_METHOD,
    REFUSED_REDIRECT_SCHEMES,
    UNUSED_CLIENT_RETENTION,
)
from app.db.postgresql import get_db_session
from app.models.connected_app import (
    ConnectedAppClient,
    ConnectedAppGrant,
    ConnectedAppGrantStatus,
    ConnectedAppRegistration,
    ConnectedAppScope,
)
from app.models.execute_models import ConnectedApp
from app.utils.mcp_oauth_utils import is_localhost_url, mcp_http_client
from shared.py.wide_events import log


class ClientMetadataUnavailable(Exception):
    """The app's document host did not answer; a server error the app retries, never "no such client"."""


class ClientNotRegistrable(Exception):
    """The registration carries no client_id the library minted."""


class RedirectUriRefused(Exception):
    """A redirect URI the browser would run as script, read locally, or send over plain web."""


_GRANTED_SCOPES = frozenset(scope.value for scope in ConnectedAppScope)


@dataclass(frozen=True, slots=True)
class ClientIdentity:
    """What every surface shows for an app: a CIMD app is vouched for by the host of its document."""

    name: str
    identity_host: str
    verified: bool
    logo_uri: str | None
    redirect_host: str


async def get_client(client_id: str) -> ConnectedAppClient | None:
    """Look an app up by its id, fetching an https id's document when absent or past its TTL.

    An invalid document is no client. An unreachable host raises ClientMetadataUnavailable,
    unless a stored copy exists: then the stored copy is served and the failure logged.
    """
    if ConnectedAppRegistration.of(client_id) is ConnectedAppRegistration.DCR:
        return await _stored(client_id)
    fresh_after = datetime.now(UTC) - CIMD_DOCUMENT_TTL
    stored = await _stored(client_id)
    if stored is not None and await _is_fresh(client_id, fresh_after):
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


async def register_dcr_client(client: OAuthClientInformationFull) -> None:
    """Store a registration the library validated and minted, then prune unused clients.

    Only the secret's hash is stored; the library returns the secret to the app once.
    Pruning on the one path that grows the table bounds it by registrations themselves.
    """
    if client.client_id is None or client.client_id_issued_at is None:
        raise ClientNotRegistrable("registration has no client_id or issue time")
    if ConnectedAppRegistration.of(client.client_id) is not ConnectedAppRegistration.DCR:
        raise ClientNotRegistrable("an https client_id is a metadata document, not a registration")
    if not _redirect_uris_allowed(client):
        raise RedirectUriRefused(
            "a redirect URI must be https, loopback http, or an app's own scheme"
        )
    await _store(
        client.client_id,
        _as_metadata(client),
        client_secret_hash=None
        if client.client_secret is None
        else hash_client_secret(client.client_secret),
        issued_at=datetime.fromtimestamp(client.client_id_issued_at, UTC),
    )
    await prune_unused_clients()


async def prune_unused_clients() -> list[str]:
    """Delete clients with no ACTIVE grant whose last registration or fetch is past the retention.

    A pruned DCR app re-registers (invalid_client); a pruned CIMD document is fetched again on
    its next use. Returns how many were deleted.
    """
    active_grant = exists().where(
        ConnectedAppGrant.client_id == ConnectedAppClient.client_id,
        ConnectedAppGrant.status == ConnectedAppGrantStatus.ACTIVE,
    )
    async with get_db_session() as session:
        pruned = (
            (
                await session.execute(
                    delete(ConnectedAppClient)
                    .where(
                        ConnectedAppClient.refreshed_at
                        < datetime.now(UTC) - UNUSED_CLIENT_RETENTION,
                        ~active_grant,
                    )
                    .returning(ConnectedAppClient.client_id)
                )
            )
            .scalars()
            .all()
        )
        await session.commit()
    if pruned:
        log.set(connected_app={"clients_pruned": len(pruned)})
    return list(pruned)


def hash_client_secret(secret: str) -> str:
    """SHA-256 of a registered app's client secret, which is what we persist and never the plaintext."""
    return hashlib.sha256(secret.encode()).hexdigest()


def client_identity(client: ConnectedAppClient, redirect_uri: str | None = None) -> ClientIdentity:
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


async def _stored(client_id: str) -> ConnectedAppClient | None:
    async with get_db_session() as session:
        return await session.get(ConnectedAppClient, client_id)


async def _is_fresh(client_id: str, fresh_after: datetime) -> bool:
    # Compared in SQL: SQLite hands back naive instants, so a Python comparison would not run there.
    async with get_db_session() as session:
        return (
            await session.execute(
                select(ConnectedAppClient.client_id).where(
                    ConnectedAppClient.client_id == client_id,
                    ConnectedAppClient.refreshed_at > fresh_after,
                )
            )
        ).scalar_one_or_none() is not None


async def _store(
    client_id: str,
    metadata: OAuthClientMetadata,
    *,
    client_secret_hash: str | None,
    issued_at: datetime,
) -> ConnectedAppClient:
    now = datetime.now(UTC)
    insertion = insert(ConnectedAppClient).values(
        client_id=client_id,
        client_metadata=metadata,
        client_secret_hash=client_secret_hash,
        client_id_issued_at=issued_at,
        refreshed_at=now,
    )
    # Two first fetches of one document race to the same row.
    upsert = insertion.on_conflict_do_update(
        index_elements=[ConnectedAppClient.client_id],
        set_={
            "client_metadata": insertion.excluded.client_metadata,
            "client_secret_hash": insertion.excluded.client_secret_hash,
            "refreshed_at": insertion.excluded.refreshed_at,
        },
    )
    async with get_db_session() as session:
        await session.execute(upsert)
        await session.commit()
        return await session.get_one(ConnectedAppClient, client_id)


def _as_metadata(client: OAuthClientInformationFull) -> OAuthClientMetadata:
    return OAuthClientMetadata.model_validate(client.model_dump())


async def _fetch_document(url: str) -> OAuthClientMetadata | None:
    """GET a client metadata document; None when it is not a valid public client for this id.

    No redirects (the document lives at its client_id or nowhere), CIMD_FETCH_TIMEOUT_SECONDS in all,
    at most CIMD_DOCUMENT_MAX_BYTES. The deployment's endpoint policy refuses private addresses.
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
            mcp_http_client() as http,
            http.stream(HTTPMethod.GET, url) as response,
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
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > CIMD_DOCUMENT_MAX_BYTES:
                    log.warning(
                        "[connected_apps] client metadata document too large",
                        document_host=urlparse(url).hostname,
                    )
                    return None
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
    asked = urlparse(redirect_uri)
    if asked.scheme != "http" or not is_localhost_url(redirect_uri):
        return False
    return any(
        (candidate.scheme, candidate.hostname, candidate.path, candidate.query)
        == (asked.scheme, asked.hostname, asked.path, asked.query)
        for candidate in map(urlparse, registered)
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
