"""Open an MCP credential stored before envelope encryption: a v2 ring value or an unbound Fernet token.

Read only: every write seals under the user's data key, and scripts/credential_backfill.py
re-seals what is left. Delete this module once the backfill has run in every deployment.
"""

from base64 import urlsafe_b64encode
import json

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken

from app.services.mcp.credential_cipher import (
    PRIMARY_KEY_ID,
    CredentialCell,
    CredentialUnreadableError,
    KeyRing,
    Opened,
    SealFormat,
    UnreadableReason,
    derived_key,
    open_blob,
    parse_token,
)

_RING_INFO = b"gaia/mcp_credentials/aes-256-gcm"


def _ring_associated_data(cell: CredentialCell, key_id: int) -> bytes:
    return json.dumps(
        [SealFormat.RING.value, key_id, cell.user_id, cell.integration_id, cell.column.value],
        separators=(",", ":"),
    ).encode()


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
    fernet = Fernet(urlsafe_b64encode(ring.secrets[PRIMARY_KEY_ID]))
    try:
        plaintext = fernet.decrypt(stored.encode())
    except InvalidToken:
        raise CredentialUnreadableError(cell, UnreadableReason.REJECTED) from None
    return Opened(plaintext=plaintext.decode(), format=SealFormat.FERNET, key_id=PRIMARY_KEY_ID)
