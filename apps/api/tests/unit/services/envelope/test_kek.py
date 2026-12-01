"""The KEK wraps a user's data key for that user alone, and a refusal or outage fails loud."""

from base64 import b64decode, b64encode
import json

from cryptography.fernet import Fernet
from infisical_sdk.infisical_requests import APIError, InfisicalError
import pytest

from app.config.settings import settings
from app.services.envelope import kek as kek_module
from app.services.envelope.kek import (
    DataKeyOwner,
    EnvKek,
    InfisicalKek,
    KekError,
    kek_for_wrapped,
    probe_kek,
)
from app.services.mcp.credential_cipher import KeyRing

KEY_1 = Fernet.generate_key().decode()
KEY_2 = Fernet.generate_key().decode()
DATA_KEY = bytes(range(32))
ALICE = DataKeyOwner(user_id="alice", version=1)
BOB = DataKeyOwner(user_id="bob", version=1)


def _env(current: int = 1, others: dict[int, str] | None = None) -> EnvKek:
    return EnvKek(KeyRing.from_settings(KEY_1, others or {}, current))


async def test_an_env_wrap_opens_for_its_owner_and_holds_no_key_bytes() -> None:
    kek = _env()
    wrapped = await kek.wrap(ALICE, DATA_KEY)

    assert wrapped.startswith("env.1.")
    assert b64encode(DATA_KEY).decode() not in wrapped
    assert await kek.unwrap(ALICE, wrapped) == DATA_KEY


@pytest.mark.parametrize(
    "other", [BOB, DataKeyOwner("alice", 2)], ids=["another user", "another version"]
)
async def test_an_env_wrap_moved_to_another_owner_does_not_open(other: DataKeyOwner) -> None:
    kek = _env()

    with pytest.raises(KekError, match="did not open"):
        await kek.unwrap(other, await kek.wrap(ALICE, DATA_KEY))


async def test_after_rotation_an_old_wrap_still_opens_and_new_wraps_use_the_new_key() -> None:
    old = await _env().wrap(ALICE, DATA_KEY)
    rotated = _env(current=2, others={2: KEY_2})

    assert await rotated.unwrap(ALICE, old) == DATA_KEY
    assert (await rotated.wrap(ALICE, DATA_KEY)).startswith("env.2.")
    assert rotated.key_id == "2"


async def test_a_wrap_under_a_key_the_ring_dropped_is_refused_by_name() -> None:
    wrapped = await _env(current=2, others={2: KEY_2}).wrap(ALICE, DATA_KEY)

    with pytest.raises(KekError, match="id 2"):
        await _env().unwrap(ALICE, wrapped)


async def test_a_wrap_from_another_kek_is_refused() -> None:
    with pytest.raises(KekError, match="not an env-KEK wrap"):
        await _env().unwrap(ALICE, "infisical.key.Y2lwaGVy")


class _FakeKms:
    """Infisical's KMS as the SDK calls it: base64 in and out, with a scripted failure first."""

    def __init__(self, failures: list[Exception] | None = None) -> None:
        self.failures = failures or []
        self.calls = 0

    def encrypt_data(self, key_id: str, plaintext: str) -> str:
        return self._answer(f"{key_id}|{plaintext}")

    def decrypt_data(self, key_id: str, ciphertext: str) -> str:
        stored_key, _, plaintext = self._answer(ciphertext).partition("|")
        assert stored_key == key_id
        return plaintext

    def _answer(self, value: str) -> str:
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        return value


class _FakeAuth:
    def __init__(self) -> None:
        self.logins = 0
        self.universal_auth = self

    def login(self, client_id: str, client_secret: str) -> None:
        assert (client_id, client_secret) == ("id", "secret")
        self.logins += 1


def _infisical(monkeypatch: pytest.MonkeyPatch, kms: _FakeKms) -> tuple[InfisicalKek, _FakeAuth]:
    """Build a KMS KEK whose SDK client talks to the fake KMS, faked at the SDK's own boundary."""
    kek = InfisicalKek("kms-key-1", "id", "secret", "https://infisical.test")
    auth = _FakeAuth()
    monkeypatch.setattr(kek._client, "kms", kms)
    monkeypatch.setattr(kek._client, "auth", auth)
    return kek, auth


async def test_an_infisical_wrap_names_its_key_and_opens_for_its_owner_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kek, _ = _infisical(monkeypatch, _FakeKms())
    wrapped = await kek.wrap(ALICE, DATA_KEY)

    assert wrapped.startswith("infisical.kms-key-1.")
    assert await kek.unwrap(ALICE, wrapped) == DATA_KEY
    with pytest.raises(KekError, match="belongs to another user"):
        await kek.unwrap(BOB, wrapped)


async def test_an_expired_session_logs_in_again_once_and_the_call_goes_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kek, auth = _infisical(monkeypatch, _FakeKms([APIError("expired", 401, {})]))

    wrapped = await kek.wrap(ALICE, DATA_KEY)

    assert auth.logins == 2
    assert await kek.unwrap(ALICE, wrapped) == DATA_KEY


@pytest.mark.parametrize(
    ("failure", "says"),
    [
        (APIError("no grant", 403, {}), "refused the call \\(403\\)"),
        (InfisicalError("down"), "unreachable"),
    ],
    ids=["missing grant", "outage"],
)
async def test_a_kms_refusal_or_outage_fails_loud(
    failure: Exception, says: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    kek, _ = _infisical(monkeypatch, _FakeKms([failure]))

    with pytest.raises(KekError, match=says):
        await kek.wrap(ALICE, DATA_KEY)


async def test_a_wrap_under_another_kms_key_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    kek, _ = _infisical(monkeypatch, _FakeKms())
    payload = b64encode(json.dumps({"owner": "x", "key": ""}).encode()).decode()

    with pytest.raises(KekError, match="KMS key old-key"):
        await kek.unwrap(ALICE, f"infisical.old-key.{payload}")
    assert b64decode(payload)


async def test_the_wrap_names_the_kek_that_opens_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "MCP_ENCRYPTION_KEY", KEY_1)
    monkeypatch.setattr(settings, "MCP_ENCRYPTION_KEYS", {})
    monkeypatch.setattr(settings, "MCP_ENCRYPTION_KEY_ID", 1)

    assert isinstance(kek_for_wrapped("env.1.abc"), EnvKek)
    with pytest.raises(KekError, match="names no known KEK"):
        kek_for_wrapped("v3.1.abc")


async def test_the_boot_probe_passes_with_a_working_kek_and_raises_without_a_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "VAULT_KMS_KEY_ID", None)
    monkeypatch.setattr(settings, "MCP_ENCRYPTION_KEY", KEY_1)
    monkeypatch.setattr(settings, "MCP_ENCRYPTION_KEYS", {})
    monkeypatch.setattr(settings, "MCP_ENCRYPTION_KEY_ID", 1)
    await probe_kek()

    refused, _ = _infisical(monkeypatch, _FakeKms([APIError("no grant", 403, {})]))
    monkeypatch.setattr(settings, "VAULT_KMS_KEY_ID", "kms-key-1")
    monkeypatch.setattr(kek_module, "_infisical_kek", lambda _key_id: refused)
    with pytest.raises(KekError, match="403"):
        await probe_kek()
