"""Seal a stored secret to its cell: AES-256-GCM under the owner's data key, or under a settings key ring.

A value reads v3.<data key version>.<base64url(nonce + ciphertext)>, and its associated data
names the owner and the cell (an MCP row's integration and column, a vault item's field, a
site's saved browser login, or an instance provider's config), so a value copied to another
user, row, item, field, domain or provider never opens. The data key is the user's own
(app/services/envelope/data_keys.py); the settings ring only wraps data keys, as the env KEK.
"""

from base64 import urlsafe_b64decode, urlsafe_b64encode
import binascii
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
import json
import re
import secrets
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

SEALED_FORMAT = "v3"
PRIMARY_KEY_ID = 1
PRIMARY_KEY_SETTING = "CREDENTIAL_ENCRYPTION_KEY"
KEYS_SETTING = "CREDENTIAL_ENCRYPTION_KEYS"
CURRENT_KEY_SETTING = "CREDENTIAL_ENCRYPTION_KEY_ID"
SECRET_BYTES = 32
# Owner of what belongs to the deployment, not a person: never a valid Mongo ObjectId, so no user id equals it.
INSTANCE_OWNER = "instance:gaia"
INSTANCE_ACTOR = "instance"
_NONCE_BYTES = 12
_TAG_BYTES = 16
_TOKEN_RE = re.compile(r"([a-z0-9]+)\.([1-9][0-9]{0,8})\.([A-Za-z0-9_-]+={0,2})")


class CredentialColumn(StrEnum):
    """The mcp_credentials columns that hold a sealed secret."""

    # Column NAMES bound into the associated data, not credential values (B105).
    ACCESS_TOKEN = "access_token"  # nosec B105
    REFRESH_TOKEN = "refresh_token"  # nosec B105
    CREDENTIAL = "credential"
    # A DCR registration: it carries a confidential client's client_secret.
    CLIENT_REGISTRATION = "client_registration"


class VaultField(StrEnum):
    """The sealed fields of a vault item."""

    USERNAME = "username"
    SECRET = "secret"  # nosec B105 -- a field name, not a value
    TOTP_SEED = "totp_seed"


class CredentialPurpose(StrEnum):
    """Why a stored secret is opened, as its audit record names it."""

    RUN = "run"
    VERIFY = "verify"
    # Building the authorization URL, or exchanging its code for tokens.
    AUTHORIZE = "authorize"
    REFRESH = "refresh"
    REVOKE = "revoke"
    # Re-sealing a pre-envelope value under the user's data key.
    BACKFILL = "backfill"


class SealFormat(StrEnum):
    SEALED = SEALED_FORMAT
    # Pre-envelope formats, read only by legacy until the backfill re-seals them.
    RING = "v2"
    FERNET = "fernet"
    PLAINTEXT = "plaintext"


class UnreadableReason(StrEnum):
    MALFORMED = "malformed"
    UNKNOWN_KEY = "unknown_key"
    # The tag failed: tampered, copied from another cell, or sealed under another key.
    REJECTED = "rejected"


class SealedCell(Protocol):
    """Where one sealed value belongs: its owner, and the ids its associated data binds."""

    @property
    def user_id(self) -> str: ...

    def binding(self) -> tuple[str, ...]: ...

    def describe(self) -> str: ...

    def audit_fields(self) -> dict[str, str]: ...


@dataclass(frozen=True)
class CredentialCell:
    """One sealed column of an MCP credential row."""

    user_id: str
    integration_id: str
    column: CredentialColumn

    def binding(self) -> tuple[str, ...]:
        return ("mcp", self.integration_id, self.column.value)

    def describe(self) -> str:
        return f"the stored {self.column} of {self.integration_id}"

    def audit_fields(self) -> dict[str, str]:
        return {"integration_id": self.integration_id, "column": self.column.value}


@dataclass(frozen=True)
class VaultCell:
    """One sealed field of a vault item."""

    user_id: str
    item_id: str
    field: VaultField

    def binding(self) -> tuple[str, ...]:
        return ("vault", self.item_id, self.field.value)

    def describe(self) -> str:
        return f"the {self.field} of vault item {self.item_id}"

    def audit_fields(self) -> dict[str, str]:
        return {"vault_item_id": self.item_id, "field": self.field.value}


@dataclass(frozen=True)
class BrowserStateCell:
    """The saved browser login (cookies and localStorage) of one user on one domain."""

    user_id: str
    domain: str

    def binding(self) -> tuple[str, ...]:
        return ("browser", self.domain)

    def describe(self) -> str:
        return f"the saved browser login for {self.domain}"

    def audit_fields(self) -> dict[str, str]:
        return {"domain": self.domain}


@dataclass(frozen=True)
class ProviderCredentialCell:
    """The config of one model or tool provider, held for the whole instance."""

    provider: str

    @property
    def user_id(self) -> str:
        return INSTANCE_OWNER

    def binding(self) -> tuple[str, ...]:
        return ("provider", self.provider)

    def describe(self) -> str:
        return f"the stored {self.provider} provider credential"

    def audit_fields(self) -> dict[str, str]:
        return {"provider": self.provider}


@dataclass(frozen=True)
class Opened:
    plaintext: str
    format: SealFormat
    key_id: int


class CredentialKeyConfigError(RuntimeError):
    """The key settings can neither seal nor open; the message names the setting, never its value."""


class CredentialUnreadableError(RuntimeError):
    """A stored value did not open, so the secret it held is lost to GAIA."""

    def __init__(self, cell: SealedCell, reason: UnreadableReason) -> None:
        super().__init__(f"{cell.describe()} did not open: {reason}")
        self.reason = reason


def is_sealed(stored: str) -> bool:
    """Whether a stored value is sealed under a data key, rather than in a pre-envelope format."""
    return stored.startswith(f"{SEALED_FORMAT}.")


def seal_token(prefix: str, key_id: int, key: AESGCM, aad: bytes, plaintext: bytes) -> str:
    """Seal plaintext as <prefix>.<key id>.<base64url(nonce + ciphertext)>."""
    nonce = secrets.token_bytes(_NONCE_BYTES)
    body = urlsafe_b64encode(nonce + key.encrypt(nonce, plaintext, aad)).decode()
    return f"{prefix}.{key_id}.{body}"


@dataclass(frozen=True)
class SealedToken:
    prefix: str
    key_id: int
    blob: bytes


def parse_token(stored: str) -> SealedToken | None:
    """Split a sealed token into its parts; None when it is not one."""
    match = _TOKEN_RE.fullmatch(stored)
    if match is None:
        return None
    try:
        blob = urlsafe_b64decode(match.group(3))
    except binascii.Error:
        return None
    if len(blob) < _NONCE_BYTES + _TAG_BYTES:
        return None
    return SealedToken(prefix=match.group(1), key_id=int(match.group(2)), blob=blob)


def open_blob(key: AESGCM, blob: bytes, aad: bytes) -> bytes:
    """Open a parsed token's nonce and ciphertext; raises InvalidTag when it was not sealed so."""
    return key.decrypt(blob[:_NONCE_BYTES], blob[_NONCE_BYTES:], aad)


def derived_key(secret: bytes, info: bytes) -> AESGCM:
    """Derive one purpose's AES-256-GCM key from a 32-byte settings secret."""
    key = HKDF(  # pragma: no mutate — salt=None is HKDF's runtime default; its stub requires it
        algorithm=hashes.SHA256(), length=SECRET_BYTES, salt=None, info=info
    )
    return AESGCM(key.derive(secret))


def _associated_data(cell: SealedCell, version: int) -> bytes:
    return json.dumps(
        [SEALED_FORMAT, version, cell.user_id, *cell.binding()],
        separators=(",", ":"),  # pragma: no mutate — a list has no key separator
    ).encode()


@dataclass(frozen=True)
class DataKey:
    """One user's data key: what seals and opens every secret they own."""

    user_id: str
    version: int
    secret: bytes = field(repr=False)

    def seal(self, cell: SealedCell, plaintext: str) -> str:
        return seal_token(
            SEALED_FORMAT,
            self.version,
            AESGCM(self.secret),
            _associated_data(cell, self.version),
            plaintext.encode(),
        )

    def open(self, cell: SealedCell, stored: str) -> Opened:
        token = parse_token(stored)
        if token is None or token.prefix != SEALED_FORMAT:
            raise CredentialUnreadableError(cell, UnreadableReason.MALFORMED)
        if token.key_id != self.version or cell.user_id != self.user_id:
            raise CredentialUnreadableError(cell, UnreadableReason.UNKNOWN_KEY)
        try:
            plaintext = open_blob(
                AESGCM(self.secret), token.blob, _associated_data(cell, self.version)
            )
        except InvalidTag:
            raise CredentialUnreadableError(cell, UnreadableReason.REJECTED) from None
        return Opened(plaintext=plaintext.decode(), format=SealFormat.SEALED, key_id=self.version)


def _secret_bytes(setting: str, value: str) -> bytes:
    try:
        raw = urlsafe_b64decode(value.encode())
    except (binascii.Error, ValueError):
        raise CredentialKeyConfigError(f"{setting} is not url-safe base64") from None
    if len(raw) != SECRET_BYTES:
        raise CredentialKeyConfigError(
            f"{setting} must decode to {SECRET_BYTES} bytes, as Fernet.generate_key() makes"
        )
    return raw


@dataclass(frozen=True)
class KeyRing:
    """The settings keys, by id, and the one new wraps use: the env KEK."""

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
