"""The key-encryption key: what wraps each user's data key, and never lives in the database.

GAIA Cloud uses one AWS KMS key, which never leaves KMS; a self-host instance uses its
CREDENTIAL_ENCRYPTION_KEY ring from env. A wrapped key reads <kek>.<key id>.<payload>, bound to
the owner and the data key version, so a wrapped key moved to another user fails.
"""

import asyncio
from base64 import b64decode, b64encode
from dataclasses import dataclass
import json
import re
import secrets
from typing import Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from cryptography.exceptions import InvalidTag

from app.config.deployment import DeploymentKind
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
AWS_KEK = "aws"
_ENV_WRAP_INFO = b"gaia/envelope/kek-wrap"
#: The purpose every KEK call names, so this key's grants and CloudTrail entries read as data keys only.
DATA_KEY_PURPOSE = "gaia/data-key"
_AWS_DATA_KEY_SPEC = "AES_256"
_KMS_TIMEOUT_SECONDS = 5
_KMS_KEY_ARN = re.compile(r"arn:aws[a-z-]*:kms:([a-z0-9-]+):\d{12}:key/[A-Za-z0-9-]+")


class KekError(RuntimeError):
    """The KEK could not wrap or unwrap: unreachable, refused, or not the key that wrapped it."""


@dataclass(frozen=True)
class DataKeyOwner:
    """Whose data key a wrap holds, and which version: bound into every wrap."""

    user_id: str
    version: int

    def binding(self) -> bytes:
        return json.dumps(["data_key", self.user_id, self.version], separators=(",", ":")).encode()

    def context(self) -> dict[str, str]:
        """Return the KMS encryption context: the purpose, the user and the data key version."""
        return {"purpose": DATA_KEY_PURPOSE, "user": self.user_id, "version": str(self.version)}


class KeyEncryptionKey(Protocol):
    name: str

    @property
    def key_id(self) -> str:
        """The key new wraps use: a wrap that names another is stale and re-wrapped."""
        ...

    async def new_data_key(self, owner: DataKeyOwner) -> tuple[bytes, str]:
        """Return a fresh data key and its wrap."""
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

    async def new_data_key(self, owner: DataKeyOwner) -> tuple[bytes, str]:
        # token_bytes(None) is 32 bytes too, which SECRET_BYTES is.
        fresh = secrets.token_bytes(SECRET_BYTES)  # pragma: no mutate
        return fresh, await self.wrap(owner, fresh)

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


class AwsKmsKek:
    """One AWS KMS symmetric key as the KEK: the key never leaves KMS's HSMs.

    Every call carries the encryption context (purpose, user, version), which KMS binds into
    the ciphertext and logs in CloudTrail, so a wrap moved to another user does not decrypt.
    """

    name = AWS_KEK

    def __init__(self, key_arn: str, access_key_id: str, secret_access_key: str) -> None:
        self._key_arn = key_arn
        self._client = boto3.client(
            "kms",
            region_name=_kms_region(key_arn),
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            config=Config(connect_timeout=_KMS_TIMEOUT_SECONDS, read_timeout=_KMS_TIMEOUT_SECONDS),
        )

    @property
    def key_id(self) -> str:
        return self._key_arn

    def _call(self, operation: str, **kwargs: object) -> dict[str, object]:
        try:
            answer: dict[str, object] = getattr(self._client, operation)(**kwargs)
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "unknown")
            raise KekError(f"AWS KMS refused {operation} ({code})") from None
        except BotoCoreError as e:
            raise KekError(f"AWS KMS is unreachable: {type(e).__name__}") from None
        return answer

    def _blob(self, answer: dict[str, object], field: str) -> bytes:
        value = answer.get(field)
        if not isinstance(value, bytes):
            raise KekError(f"AWS KMS answered without {field}")
        return value

    def _wrapped(self, ciphertext: bytes) -> str:
        return f"{AWS_KEK}.{self._key_arn}.{b64encode(ciphertext).decode()}"

    async def new_data_key(self, owner: DataKeyOwner) -> tuple[bytes, str]:
        answer = await asyncio.to_thread(
            self._call,
            "generate_data_key",
            KeyId=self._key_arn,
            KeySpec=_AWS_DATA_KEY_SPEC,
            EncryptionContext=owner.context(),
        )
        return self._blob(answer, "Plaintext"), self._wrapped(self._blob(answer, "CiphertextBlob"))

    async def wrap(self, owner: DataKeyOwner, data_key: bytes) -> str:
        answer = await asyncio.to_thread(
            self._call,
            "encrypt",
            KeyId=self._key_arn,
            Plaintext=data_key,
            EncryptionContext=owner.context(),
        )
        return self._wrapped(self._blob(answer, "CiphertextBlob"))

    async def unwrap(self, owner: DataKeyOwner, wrapped: str) -> bytes:
        prefix, _, rest = wrapped.partition(".")
        # A key ARN holds no dot, so partition and rpartition split this alike.
        key_arn, _, ciphertext = rest.partition(".")  # pragma: no mutate
        if prefix != AWS_KEK or not key_arn or not ciphertext:
            raise KekError("the wrapped data key is not an AWS KMS wrap")
        if key_arn != self._key_arn:
            raise KekError(f"the data key was wrapped under KMS key {key_arn}, not the current one")
        answer = await asyncio.to_thread(
            self._call,
            "decrypt",
            KeyId=self._key_arn,
            CiphertextBlob=b64decode(ciphertext),
            EncryptionContext=owner.context(),
        )
        return self._blob(answer, "Plaintext")


def _kms_region(key_arn: str) -> str:
    """Return the region a KMS key ARN names; raise KekError for anything that is not a key ARN."""
    match = _KMS_KEY_ARN.fullmatch(key_arn)
    if match is None:
        raise KekError(
            "VAULT_KMS_KEY_ARN is not an AWS KMS key ARN (arn:aws:kms:<region>:<account>:key/<id>)"
        )
    return match.group(1)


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
    if prefix == AWS_KEK:
        # A key ARN holds no dot, so partition and rpartition split this alike.
        return _aws_kek(rest.partition(".")[0])  # pragma: no mutate
    if prefix == ENV_KEK:
        return _env_kek()
    raise KekError(f"a wrapped data key names no known KEK ({prefix!r})")


def current_kek() -> KeyEncryptionKey:
    """Return the KEK this deployment wraps with: the AWS KMS key when set, else the env ring.

    GAIA Cloud never falls back to the env ring: without its KMS key it refuses.
    """
    if settings.VAULT_KMS_KEY_ARN:
        return _aws_kek(settings.VAULT_KMS_KEY_ARN)
    if settings.deployment.kind is DeploymentKind.PRODUCTION:
        raise KekError("GAIA Cloud wraps data keys only with AWS KMS: set VAULT_KMS_KEY_ARN")
    return _env_kek()


_aws_keks: dict[str, AwsKmsKek] = {}


def _aws_kek(key_arn: str) -> AwsKmsKek:
    """One client per KMS key per process, so its connections are reused across calls."""
    if key_arn not in _aws_keks:
        access_key_id = settings.VAULT_KMS_ACCESS_KEY_ID
        secret_access_key = settings.VAULT_KMS_SECRET_ACCESS_KEY
        if not access_key_id or not secret_access_key:
            raise KekError(
                "VAULT_KMS_KEY_ARN is set but VAULT_KMS_ACCESS_KEY_ID or "
                "VAULT_KMS_SECRET_ACCESS_KEY is not"
            )
        _aws_keks[key_arn] = AwsKmsKek(key_arn, access_key_id, secret_access_key)
    return _aws_keks[key_arn]


async def probe_kek() -> None:
    """Make, wrap and unwrap a throwaway key through the configured KEK; raise KekError when it cannot.

    Runs at boot, so a missing KMS grant stops the deploy instead of a user's first connect.
    With no KEK configured at all (a dev box without CREDENTIAL_ENCRYPTION_KEY) it says so and returns.
    """
    if not settings.VAULT_KMS_KEY_ARN and not settings.CREDENTIAL_ENCRYPTION_KEY:
        if settings.deployment.kind is DeploymentKind.PRODUCTION:
            raise KekError("GAIA Cloud wraps data keys only with AWS KMS: set VAULT_KMS_KEY_ARN")
        log.warning(f"{LogTag.VAULT} No KEK is configured: no secret can be saved or opened")
        return
    kek = current_kek()
    owner = DataKeyOwner(user_id="kek-probe", version=1)
    made, made_wrap = await kek.new_data_key(owner)
    rewrapped = await kek.wrap(owner, made)
    for wrapped in (made_wrap, rewrapped):
        if await kek.unwrap(owner, wrapped) != made:
            raise KekError(f"the {kek.name} KEK returned another key than it wrapped")
