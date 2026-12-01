"""Read a secret stored before envelope encryption: an MCP credential (v2 ring value, unbound Fernet token, plaintext DCR registration), a provider config or a browser login (Fernet).

Read only: every write seals under the user's data key, and scripts/credential_backfill.py
re-seals what is left. Delete this module and its call sites once the backfill has run everywhere.
"""

from base64 import urlsafe_b64encode
import json

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken

from app.services.envelope.cipher import (
    PRIMARY_KEY_ID,
    BrowserStateCell,
    CredentialCell,
    CredentialColumn,
    CredentialKeyConfigError,
    CredentialUnreadableError,
    KeyRing,
    Opened,
    SealedCell,
    SealFormat,
    UnreadableReason,
    derived_key,
    is_sealed,
    open_blob,
    parse_token,
)
from app.services.runtime.secrets_store import fernet_key_from

_RING_INFO = b"gaia/mcp_credentials/aes-256-gcm"


def _ring_associated_data(cell: CredentialCell, key_id: int) -> bytes:
    return json.dumps(
        [SealFormat.RING.value, key_id, cell.user_id, cell.integration_id, cell.column.value],
        separators=(",", ":"),  # pragma: no mutate — a list has no key separator
    ).encode()


def is_plaintext_registration(stored: str) -> bool:
    """Whether a DCR registration predates sealing: the RFC 7591 response's JSON as it came."""
    return stored.startswith("{")


def stored_format(column: CredentialColumn, stored: str) -> SealFormat:
    """Return the format a stored value is in, sealed or one of the pre-envelope ones."""
    if is_sealed(stored):
        return SealFormat.SEALED
    if column is CredentialColumn.CLIENT_REGISTRATION and is_plaintext_registration(stored):
        return SealFormat.PLAINTEXT
    return SealFormat.RING if stored.startswith(f"{SealFormat.RING}.") else SealFormat.FERNET


def open_legacy(ring: KeyRing, cell: CredentialCell, stored: str) -> Opened:
    """Open a pre-envelope value under the settings ring, bound (v2) or unbound (Fernet)."""
    if not stored.startswith(f"{SealFormat.RING}."):
        return _open_fernet(ring, cell, stored)
    token = parse_token(stored)
    if token is None or token.prefix != SealFormat.RING:
        raise CredentialUnreadableError(cell, UnreadableReason.MALFORMED)
    if token.key_id not in ring.secrets:
        raise CredentialUnreadableError(cell, UnreadableReason.UNKNOWN_KEY)
    key = derived_key(ring.secrets[token.key_id], _RING_INFO)
    try:
        plaintext = open_blob(key, token.blob, _ring_associated_data(cell, token.key_id))
    except InvalidTag:
        raise CredentialUnreadableError(cell, UnreadableReason.REJECTED) from None
    return Opened(plaintext=plaintext.decode(), format=SealFormat.RING, key_id=token.key_id)


def _open_fernet(ring: KeyRing, cell: CredentialCell, stored: str) -> Opened:
    if PRIMARY_KEY_ID not in ring.secrets:
        raise CredentialUnreadableError(cell, UnreadableReason.UNKNOWN_KEY)
    return open_fernet(Fernet(urlsafe_b64encode(ring.secrets[PRIMARY_KEY_ID])), cell, stored)


def open_fernet(fernet: Fernet, cell: SealedCell, stored: str) -> Opened:
    """Open an unbound Fernet token: the cell only names the value in the error."""
    try:
        plaintext = fernet.decrypt(stored.encode())
    except InvalidToken:
        raise CredentialUnreadableError(cell, UnreadableReason.REJECTED) from None
    return Opened(plaintext=plaintext.decode(), format=SealFormat.FERNET, key_id=PRIMARY_KEY_ID)


def provider_fernet(instance_secret: str) -> Fernet:
    """Return the Fernet a provider row was written under: its key derives from the instance secret."""
    return Fernet(fernet_key_from(instance_secret))


def browser_fernet(cell: BrowserStateCell, key: str | None) -> Fernet:
    """Return the Fernet a saved browser login was written under, from BROWSER_STATE_ENCRYPTION_KEY."""
    if not key:
        raise CredentialUnreadableError(cell, UnreadableReason.UNKNOWN_KEY)
    try:
        return Fernet(key.encode())
    except ValueError:
        raise CredentialKeyConfigError(
            "BROWSER_STATE_ENCRYPTION_KEY is not a valid Fernet key "
            "(must be 32 url-safe base64-encoded bytes)"
        ) from None


def sealed_or_fernet(stored: str) -> SealFormat:
    """Return the format of a provider or browser value: sealed, else the Fernet it was."""
    return SealFormat.SEALED if is_sealed(stored) else SealFormat.FERNET
