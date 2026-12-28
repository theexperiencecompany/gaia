"""Seal a stored credential to its row and column: AES-256-GCM under a key ring that rotates by key id.

A sealed value reads v2.<key id>.<base64url(nonce + ciphertext)>, and its associated data names
the user, the integration and the column, so a value copied to another row or column never opens.
Each key is HKDF-derived from a 32-byte secret; MCP_ENCRYPTION_KEY is key id 1, and the Fernet
tokens written under it before the ring existed still open, unbound, until their next save.
"""

from base64 import urlsafe_b64decode, urlsafe_b64encode
import binascii
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
import json
import re
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

SEALED_FORMAT = "v2"
PRIMARY_KEY_ID = 1
PRIMARY_KEY_SETTING = "MCP_ENCRYPTION_KEY"
KEYS_SETTING = "MCP_ENCRYPTION_KEYS"
CURRENT_KEY_SETTING = "MCP_ENCRYPTION_KEY_ID"
_SECRET_BYTES = 32
_NONCE_BYTES = 12
_TAG_BYTES = 16
_HKDF_INFO = b"gaia/mcp_credentials/aes-256-gcm"
_SEALED_RE = re.compile(rf"{SEALED_FORMAT}\.([1-9][0-9]{{0,8}})\.([A-Za-z0-9_-]+={{0,2}})")


class CredentialColumn(StrEnum):
    """The mcp_credentials columns that hold a sealed secret."""

    # Column NAMES bound into the associated data, not credential values (B105).
    ACCESS_TOKEN = "access_token"  # nosec B105
    REFRESH_TOKEN = "refresh_token"  # nosec B105
    CREDENTIAL = "credential"
    # A DCR registration: it carries a confidential client's client_secret.
    CLIENT_REGISTRATION = "client_registration"


# Written as the release before v2 wrote them, for one release: during a deploy, or after a rollback,
# its replicas read these columns too, and a v2 value would sign the user's MCP servers out.
# A registration was plaintext then. Emptied in the release after this one.
READ_BY_PREVIOUS_RELEASE = frozenset(
    {
        CredentialColumn.ACCESS_TOKEN,
        CredentialColumn.REFRESH_TOKEN,
        CredentialColumn.CLIENT_REGISTRATION,
    }
)


class CredentialPurpose(StrEnum):
    """Why a stored secret is opened, as its audit record names it."""

    RUN = "run"
    VERIFY = "verify"
    # Building the authorization URL, or exchanging its code for tokens.
    AUTHORIZE = "authorize"
    REFRESH = "refresh"
    REVOKE = "revoke"


class SealFormat(StrEnum):
    SEALED = SEALED_FORMAT
    FERNET = "fernet"


class UnreadableReason(StrEnum):
    MALFORMED = "malformed"
    UNKNOWN_KEY = "unknown_key"
    # The tag failed: tampered, copied from another cell, or sealed under another key.
    REJECTED = "rejected"


@dataclass(frozen=True)
class CredentialCell:
    """Where one sealed value belongs: its row's user and integration, and its column."""

    user_id: str
    integration_id: str
    column: CredentialColumn

    def associated_data(self, key_id: int) -> bytes:
        return json.dumps(
            [SEALED_FORMAT, key_id, self.user_id, self.integration_id, self.column.value],
            separators=(",", ":"),
        ).encode()


@dataclass(frozen=True)
class Opened:
    plaintext: str
    format: SealFormat
    key_id: int


class CredentialKeyConfigError(RuntimeError):
    """The key settings can neither seal nor open; the message names the setting, never its value."""


class CredentialUnreadableError(RuntimeError):
    """A stored value did not open under this ring, so the credential it held is lost to GAIA."""

    def __init__(self, cell: CredentialCell, reason: UnreadableReason) -> None:
        super().__init__(
            f"the stored {cell.column} of {cell.integration_id} did not open: {reason}"
        )
        self.reason = reason


def is_sealed(stored: str) -> bool:
    """Whether a stored value is in the sealed format, rather than a legacy one."""
    return stored.startswith(f"{SEALED_FORMAT}.")


def _secret_bytes(setting: str, value: str) -> bytes:
    try:
        raw = urlsafe_b64decode(value.encode())
    except (binascii.Error, ValueError):
        raise CredentialKeyConfigError(f"{setting} is not url-safe base64") from None
    if len(raw) != _SECRET_BYTES:
        raise CredentialKeyConfigError(
            f"{setting} must decode to {_SECRET_BYTES} bytes, as Fernet.generate_key() makes"
        )
    return raw


def _derived(secret: bytes) -> AESGCM:
    key = HKDF(  # pragma: no mutate — salt=None is HKDF's runtime default; its stub requires it
        algorithm=hashes.SHA256(), length=_SECRET_BYTES, salt=None, info=_HKDF_INFO
    )
    return AESGCM(key.derive(secret))


@dataclass(frozen=True)
class KeyRing:
    """Every key that opens a stored value, by id, and the one new values are sealed under."""

    current_id: int
    secrets: Mapping[int, bytes]

    @classmethod
    def from_settings(
        cls, primary: str | None, others: Mapping[int, str], current_id: int
    ) -> "KeyRing":
        keys: dict[int, bytes] = {}
        if primary:
            keys[PRIMARY_KEY_ID] = _secret_bytes(PRIMARY_KEY_SETTING, primary)
        for key_id, value in others.items():
            if key_id <= PRIMARY_KEY_ID:
                raise CredentialKeyConfigError(
                    f"{KEYS_SETTING} ids start at 2: id {PRIMARY_KEY_ID} is {PRIMARY_KEY_SETTING}"
                )
            keys[key_id] = _secret_bytes(f"{KEYS_SETTING}[{key_id}]", value)
        if current_id not in keys:
            raise CredentialKeyConfigError(
                f"{CURRENT_KEY_SETTING} {current_id} names no key: set {PRIMARY_KEY_SETTING} "
                f"for id {PRIMARY_KEY_ID}, or add the id to {KEYS_SETTING}"
            )
        return cls(current_id=current_id, secrets=keys)

    def seal(self, cell: CredentialCell, plaintext: str) -> str:
        """Seal under the current key; a column the previous release reads keeps that release's format."""
        # The previous release knows only the primary key, so a rotated ring has left it behind.
        if cell.column in READ_BY_PREVIOUS_RELEASE and self.current_id == PRIMARY_KEY_ID:
            if cell.column is CredentialColumn.CLIENT_REGISTRATION:
                return plaintext
            return self._fernet().encrypt(plaintext.encode()).decode()
        nonce = secrets.token_bytes(_NONCE_BYTES)
        sealed = _derived(self.secrets[self.current_id]).encrypt(
            nonce, plaintext.encode(), cell.associated_data(self.current_id)
        )
        body = urlsafe_b64encode(nonce + sealed).decode()
        return f"{SEALED_FORMAT}.{self.current_id}.{body}"

    def open(self, cell: CredentialCell, stored: str) -> Opened:
        if not is_sealed(stored):
            return self._open_fernet(cell, stored)
        match = _SEALED_RE.fullmatch(stored)
        if match is None:
            raise CredentialUnreadableError(cell, UnreadableReason.MALFORMED)
        key_id = int(match.group(1))
        if key_id not in self.secrets:
            raise CredentialUnreadableError(cell, UnreadableReason.UNKNOWN_KEY)
        try:
            blob = urlsafe_b64decode(match.group(2))
        except binascii.Error:
            raise CredentialUnreadableError(cell, UnreadableReason.MALFORMED) from None
        if len(blob) < _NONCE_BYTES + _TAG_BYTES:
            raise CredentialUnreadableError(cell, UnreadableReason.MALFORMED)
        try:
            plaintext = _derived(self.secrets[key_id]).decrypt(
                blob[:_NONCE_BYTES], blob[_NONCE_BYTES:], cell.associated_data(key_id)
            )
        except InvalidTag:
            raise CredentialUnreadableError(cell, UnreadableReason.REJECTED) from None
        return Opened(plaintext=plaintext.decode(), format=SealFormat.SEALED, key_id=key_id)

    def _fernet(self) -> Fernet:
        return Fernet(urlsafe_b64encode(self.secrets[PRIMARY_KEY_ID]))

    def _open_fernet(self, cell: CredentialCell, stored: str) -> Opened:
        if PRIMARY_KEY_ID not in self.secrets:
            raise CredentialUnreadableError(cell, UnreadableReason.UNKNOWN_KEY)
        try:
            plaintext = self._fernet().decrypt(stored.encode())
        except InvalidToken:
            raise CredentialUnreadableError(cell, UnreadableReason.REJECTED) from None
        return Opened(plaintext=plaintext.decode(), format=SealFormat.FERNET, key_id=PRIMARY_KEY_ID)
