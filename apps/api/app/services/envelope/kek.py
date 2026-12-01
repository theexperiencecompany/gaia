"""The key-encryption key: what wraps each user's data key, and never lives in the database.

GAIA Cloud uses an Infisical KMS key, which never leaves Infisical; a self-host instance uses
its CREDENTIAL_ENCRYPTION_KEY ring from env. A wrapped key reads <kek>.<key id>.<payload>, and the
payload binds the owner and the data key version, so a wrapped key moved to another user fails.
"""

import asyncio
from base64 import b64decode, b64encode
from dataclasses import dataclass
import json
import secrets
from typing import Protocol

from cryptography.exceptions import InvalidTag
from infisical_sdk import InfisicalSDKClient
from infisical_sdk.infisical_requests import APIError, InfisicalError

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.services.envelope.cipher import (
    SECRET_BYTES,
    KeyRing,
    derived_key,
    open_blob,
    parse_token,
    seal_token,
)
from shared.py.wide_events import log

ENV_KEK = "env"
INFISICAL_KEK = "infisical"
_ENV_WRAP_INFO = b"gaia/envelope/kek-wrap"
_UNAUTHORIZED = 401


class KekError(RuntimeError):
    """The KEK could not wrap or unwrap: unreachable, refused, or not the key that wrapped it."""


@dataclass(frozen=True)
class DataKeyOwner:
    """Whose data key a wrap holds, and which version: bound into every wrap."""

    user_id: str
    version: int

    def binding(self) -> bytes:
        return json.dumps(["data_key", self.user_id, self.version], separators=(",", ":")).encode()


class KeyEncryptionKey(Protocol):
    name: str

    @property
    def key_id(self) -> str:
        """The key new wraps use: a wrap that names another is stale and re-wrapped."""
        ...

    async def wrap(self, owner: DataKeyOwner, data_key: bytes) -> str: ...

    async def unwrap(self, owner: DataKeyOwner, wrapped: str) -> bytes: ...


class EnvKek:
    """The settings key ring as the KEK: AES-256-GCM with the owner as associated data."""

    name = ENV_KEK

    def __init__(self, ring: KeyRing) -> None:
        self._ring = ring

    @property
    def key_id(self) -> str:
        return str(self._ring.current_id)

    async def wrap(self, owner: DataKeyOwner, data_key: bytes) -> str:
        key_id = self._ring.current_id
        key = derived_key(self._ring.secrets[key_id], _ENV_WRAP_INFO)
        return seal_token(ENV_KEK, key_id, key, owner.binding(), data_key)

    async def unwrap(self, owner: DataKeyOwner, wrapped: str) -> bytes:
        token = parse_token(wrapped)
        if token is None or token.prefix != ENV_KEK:
            raise KekError("the wrapped data key is not an env-KEK wrap")
        if token.key_id not in self._ring.secrets:
            raise KekError(
                f"the data key was wrapped under CREDENTIAL_ENCRYPTION_KEYS id {token.key_id}, "
                "which this instance no longer has"
            )
        key = derived_key(self._ring.secrets[token.key_id], _ENV_WRAP_INFO)
        try:
            return open_blob(key, token.blob, owner.binding())
        except InvalidTag:
            raise KekError("the wrapped data key did not open under the env KEK") from None


class InfisicalKek:
    """An Infisical KMS key as the KEK; the payload names its owner, checked on unwrap."""

    name = INFISICAL_KEK

    def __init__(self, key_id: str, client_id: str, client_secret: str, host: str) -> None:
        self._key_id = key_id
        self._client_id = client_id
        self._client_secret = client_secret
        self._client = InfisicalSDKClient(host=host)
        self._logged_in = False

    @property
    def key_id(self) -> str:
        return self._key_id

    def _login(self) -> None:
        self._client.auth.universal_auth.login(
            client_id=self._client_id, client_secret=self._client_secret
        )
        self._logged_in = True

    def _call(self, encrypt: bool, value: str) -> str:
        """One KMS call; an expired session logs in again once, any other refusal raises."""
        for attempt in range(2):
            if not self._logged_in:
                self._login()
            try:
                kms = self._client.kms
                answer: object = (
                    kms.encrypt_data(self._key_id, value)
                    if encrypt
                    else kms.decrypt_data(self._key_id, value)
                )
            except APIError as e:
                if e.status_code != _UNAUTHORIZED or attempt:
                    raise KekError(f"Infisical KMS refused the call ({e.status_code})") from None
                self._logged_in = False
                continue
            except InfisicalError as e:
                raise KekError(f"Infisical KMS is unreachable: {type(e).__name__}") from None
            if not isinstance(answer, str):
                raise KekError("Infisical KMS answered without a value")
            return answer
        raise KekError("Infisical KMS refused the session")  # pragma: no cover — the loop returns

    async def wrap(self, owner: DataKeyOwner, data_key: bytes) -> str:
        payload = json.dumps(
            {"owner": owner.binding().decode(), "key": b64encode(data_key).decode()}
        )
        ciphertext = await asyncio.to_thread(self._call, True, b64encode(payload.encode()).decode())
        return f"{INFISICAL_KEK}.{self._key_id}.{ciphertext}"

    async def unwrap(self, owner: DataKeyOwner, wrapped: str) -> bytes:
        prefix, _, rest = wrapped.partition(".")
        key_id, _, ciphertext = rest.partition(".")
        if prefix != INFISICAL_KEK or not ciphertext:
            raise KekError("the wrapped data key is not an Infisical KMS wrap")
        if key_id != self._key_id:
            raise KekError(f"the data key was wrapped under KMS key {key_id}, not the current one")
        plaintext = b64decode(await asyncio.to_thread(self._call, False, ciphertext))
        payload = json.loads(plaintext)
        if payload.get("owner") != owner.binding().decode():
            raise KekError("the wrapped data key belongs to another user")
        return b64decode(payload["key"])


def settings_key_ring() -> KeyRing:
    """Return the key ring the deployment's credential key settings name."""
    return KeyRing.from_settings(
        settings.CREDENTIAL_ENCRYPTION_KEY,
        settings.CREDENTIAL_ENCRYPTION_KEYS,
        settings.CREDENTIAL_ENCRYPTION_KEY_ID,
    )


def _env_kek() -> EnvKek:
    return EnvKek(settings_key_ring())


def kek_for_wrapped(wrapped: str) -> KeyEncryptionKey:
    """Return the KEK a stored wrap was made by, which may be an older one than the current."""
    prefix, _, rest = wrapped.partition(".")
    if prefix == INFISICAL_KEK:
        return _infisical_kek(rest.partition(".")[0])
    if prefix == ENV_KEK:
        return _env_kek()
    raise KekError(f"a wrapped data key names no known KEK ({prefix!r})")


def current_kek() -> KeyEncryptionKey:
    """Return the KEK this deployment wraps with: the Infisical KMS key when set, else the env ring."""
    if settings.VAULT_KMS_KEY_ID:
        return _infisical_kek(settings.VAULT_KMS_KEY_ID)
    return _env_kek()


_infisical_keks: dict[str, InfisicalKek] = {}


def _infisical_kek(key_id: str) -> InfisicalKek:
    """One client per KMS key per process, so its session is reused across calls."""
    if key_id not in _infisical_keks:
        client_id = settings.INFISICAL_MACHINE_IDENTITY_CLIENT_ID
        client_secret = settings.INFISICAL_MACHINE_IDENTITY_CLIENT_SECRET
        if not client_id or not client_secret:
            raise KekError(
                "VAULT_KMS_KEY_ID is set but INFISICAL_MACHINE_IDENTITY_CLIENT_ID or "
                "INFISICAL_MACHINE_IDENTITY_CLIENT_SECRET is not"
            )
        _infisical_keks[key_id] = InfisicalKek(
            key_id, client_id, client_secret, settings.INFISICAL_HOST
        )
    return _infisical_keks[key_id]


async def probe_kek() -> None:
    """Wrap and unwrap a throwaway key through the configured KEK; raise KekError when it cannot.

    Runs at boot, so a missing KMS grant stops the deploy instead of a user's first connect.
    With no KEK configured at all (a dev box without CREDENTIAL_ENCRYPTION_KEY) it says so and returns:
    every deployment that must hold secrets requires the key (capability_requirements).
    """
    if not settings.VAULT_KMS_KEY_ID and not settings.CREDENTIAL_ENCRYPTION_KEY:
        log.warning(f"{LogTag.VAULT} No KEK is configured: no secret can be saved or opened")
        return
    kek = current_kek()
    probe = secrets.token_bytes(SECRET_BYTES)
    owner = DataKeyOwner(user_id="kek-probe", version=1)
    if await kek.unwrap(owner, await kek.wrap(owner, probe)) != probe:
        raise KekError(f"the {kek.name} KEK returned another key than it wrapped")
