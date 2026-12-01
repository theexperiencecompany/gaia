"""The KEK wraps a user's data key for that user alone, and a refusal or outage fails loud."""

from base64 import b64decode, b64encode
import json
import re

from cryptography.fernet import Fernet
from infisical_sdk.infisical_requests import APIError, InfisicalError
import pytest

from app.config.settings import settings
from app.services.envelope import kek as kek_module
from app.services.envelope.cipher import KeyRing
from app.services.envelope.kek import (
    DataKeyOwner,
    EnvKek,
    InfisicalKek,
    KekError,
    current_kek,
    kek_for_wrapped,
    probe_kek,
)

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
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", KEY_1)
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEYS", {})
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY_ID", 1)

    assert isinstance(kek_for_wrapped("env.1.abc"), EnvKek)
    with pytest.raises(KekError, match="names no known KEK"):
        kek_for_wrapped("v3.1.abc")


async def test_the_boot_probe_passes_with_a_working_kek_and_raises_without_a_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "VAULT_KMS_KEY_ID", None)
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", KEY_1)
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEYS", {})
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY_ID", 1)
    await probe_kek()

    refused, _ = _infisical(monkeypatch, _FakeKms([APIError("no grant", 403, {})]))
    monkeypatch.setattr(settings, "VAULT_KMS_KEY_ID", "kms-key-1")
    monkeypatch.setattr(kek_module, "_infisical_kek", lambda _key_id: refused)
    with pytest.raises(KekError, match="403"):
        await probe_kek()


def _exact(message: str) -> str:
    return f"^{re.escape(message)}$"


async def test_an_env_kek_refusals_say_exactly_what_went_wrong() -> None:
    kek = _env()
    wrapped_by_ring_two = await _env(current=2, others={2: KEY_2}).wrap(ALICE, DATA_KEY)
    wrapped = await kek.wrap(ALICE, DATA_KEY)

    with pytest.raises(KekError, match=_exact("the wrapped data key is not an env-KEK wrap")):
        await kek.unwrap(ALICE, "infisical.key.Y2lwaGVy")
    with pytest.raises(
        KekError,
        match=_exact(
            "the data key was wrapped under CREDENTIAL_ENCRYPTION_KEYS id 2, "
            "which this instance no longer has"
        ),
    ):
        await kek.unwrap(ALICE, wrapped_by_ring_two)
    with pytest.raises(
        KekError, match=_exact("the wrapped data key did not open under the env KEK")
    ):
        await kek.unwrap(BOB, wrapped)


class _RecordingKms:
    """A KMS that records what it was asked to decrypt and answers with a fixed value."""

    def __init__(self, answer: object) -> None:
        self.answer = answer
        self.decrypted: list[str] = []

    def encrypt_data(self, key_id: str, plaintext: str) -> object:
        return self.answer

    def decrypt_data(self, key_id: str, ciphertext: str) -> object:
        self.decrypted.append(ciphertext)
        return self.answer


async def test_an_infisical_kek_refusals_say_exactly_what_went_wrong(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kek, _ = _infisical(monkeypatch, _FakeKms())
    wrapped = await kek.wrap(ALICE, DATA_KEY)
    not_a_wrap = "the wrapped data key is not an Infisical KMS wrap"

    with pytest.raises(KekError, match=_exact(not_a_wrap)):
        await kek.unwrap(ALICE, "env.kms-key-1.abc")
    with pytest.raises(KekError, match=_exact(not_a_wrap)):
        await kek.unwrap(ALICE, "infisical.kms-key-1.")
    with pytest.raises(
        KekError,
        match=_exact("the data key was wrapped under KMS key other, not the current one"),
    ):
        await kek.unwrap(ALICE, "infisical.other.abc")
    with pytest.raises(KekError, match=_exact("the wrapped data key belongs to another user")):
        await kek.unwrap(BOB, wrapped)


async def test_the_ciphertext_after_the_key_id_goes_to_the_kms_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kek, _ = _infisical(monkeypatch, _FakeKms())
    payload = json.dumps({"owner": ALICE.binding().decode(), "key": b64encode(DATA_KEY).decode()})
    kms = _RecordingKms(b64encode(payload.encode()).decode())
    monkeypatch.setattr(kek._client, "kms", kms)

    assert await kek.unwrap(ALICE, "infisical.kms-key-1.part-a.part-b") == DATA_KEY
    assert kms.decrypted == ["part-a.part-b"]


async def test_an_outage_names_the_error_class_and_a_valueless_answer_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kek, _ = _infisical(monkeypatch, _FakeKms([InfisicalError("down")]))
    with pytest.raises(KekError, match=_exact("Infisical KMS is unreachable: InfisicalError")):
        await kek.wrap(ALICE, DATA_KEY)

    monkeypatch.setattr(kek._client, "kms", _RecordingKms(None))
    with pytest.raises(KekError, match=_exact("Infisical KMS answered without a value")):
        await kek.wrap(ALICE, DATA_KEY)


async def test_one_login_serves_every_later_call(monkeypatch: pytest.MonkeyPatch) -> None:
    kek, auth = _infisical(monkeypatch, _FakeKms())

    await kek.wrap(ALICE, DATA_KEY)
    await kek.wrap(ALICE, DATA_KEY)

    assert auth.logins == 1


async def test_a_second_refused_session_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    kms = _FakeKms([APIError("expired", 401, {}), APIError("expired", 401, {})])
    kek, auth = _infisical(monkeypatch, kms)

    with pytest.raises(KekError, match=_exact("Infisical KMS refused the call (401)")):
        await kek.wrap(ALICE, DATA_KEY)

    assert (kms.calls, auth.logins) == (2, 2)


def test_the_kek_for_an_infisical_wrap_is_the_one_for_the_key_id_it_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []
    sentinel = object()

    def fake(key_id: str) -> object:
        asked.append(key_id)
        return sentinel

    monkeypatch.setattr(kek_module, "_infisical_kek", fake)

    assert kek_for_wrapped("infisical.kms-key-1.cipher.text") is sentinel
    assert asked == ["kms-key-1"]


def _kms_settings(monkeypatch: pytest.MonkeyPatch, **overrides: str | None) -> None:
    values: dict[str, str | None] = {
        "VAULT_KMS_KEY_ID": "kms-key-1",
        "INFISICAL_MACHINE_IDENTITY_CLIENT_ID": "id",
        "INFISICAL_MACHINE_IDENTITY_CLIENT_SECRET": "secret",
        "INFISICAL_HOST": "https://infisical.test",
        "CREDENTIAL_ENCRYPTION_KEY": None,
    }
    for name, value in {**values, **overrides}.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(kek_module, "_infisical_keks", {})


def test_the_current_kek_is_the_kms_key_when_set_and_one_client_serves_every_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _kms_settings(monkeypatch)

    first = current_kek()

    assert isinstance(first, InfisicalKek)
    assert first.key_id == "kms-key-1"
    assert current_kek() is first
    assert kek_for_wrapped("infisical.kms-key-1.abc") is first


def test_a_kms_key_without_its_machine_identity_fails_naming_both_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _kms_settings(monkeypatch, INFISICAL_MACHINE_IDENTITY_CLIENT_SECRET=None)

    with pytest.raises(
        KekError,
        match=_exact(
            "VAULT_KMS_KEY_ID is set but INFISICAL_MACHINE_IDENTITY_CLIENT_ID or "
            "INFISICAL_MACHINE_IDENTITY_CLIENT_SECRET is not"
        ),
    ):
        current_kek()


class _RecordingKek:
    """A KEK that records whose key it wrapped; the stored value is the key itself."""

    name = "recording"
    key_id = "recording"

    def __init__(self, unwraps_to: bytes | None = None) -> None:
        self.owners: list[DataKeyOwner] = []
        self.unwraps_to = unwraps_to

    async def wrap(self, owner: DataKeyOwner, data_key: bytes) -> str:
        self.owners.append(owner)
        self.stored = data_key
        return "wrapped"

    async def unwrap(self, owner: DataKeyOwner, wrapped: str) -> bytes:
        self.owners.append(owner)
        return self.unwraps_to or self.stored


async def test_the_probe_wraps_a_throwaway_key_for_a_reserved_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe_kek_double = _RecordingKek()
    monkeypatch.setattr(kek_module, "current_kek", lambda: probe_kek_double)
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", KEY_1)

    await probe_kek()

    assert probe_kek_double.owners == [DataKeyOwner("kek-probe", 1)] * 2
    assert len(probe_kek_double.stored) == 32


async def test_the_probe_fails_when_the_kek_hands_back_another_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(kek_module, "current_kek", lambda: _RecordingKek(unwraps_to=b"other"))
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", KEY_1)

    with pytest.raises(
        KekError, match=_exact("the recording KEK returned another key than it wrapped")
    ):
        await probe_kek()


async def test_the_probe_runs_with_a_kms_key_and_no_env_key_and_skips_with_neither(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kek, _ = _infisical(monkeypatch, _FakeKms())
    _kms_settings(monkeypatch)
    monkeypatch.setattr(kek_module, "_infisical_kek", lambda _key_id: kek)
    await probe_kek()
    assert kek._logged_in

    unused = _RecordingKek()
    monkeypatch.setattr(kek_module, "current_kek", lambda: unused)
    _kms_settings(monkeypatch, VAULT_KMS_KEY_ID=None)
    await probe_kek()
    assert unused.owners == []


async def test_the_cached_kms_kek_logs_in_with_the_machine_identity_from_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _kms_settings(monkeypatch)
    kek = current_kek()
    assert isinstance(kek, InfisicalKek)
    auth = _FakeAuth()
    monkeypatch.setattr(kek._client, "kms", _FakeKms())
    monkeypatch.setattr(kek._client, "auth", auth)

    await kek.wrap(ALICE, DATA_KEY)

    assert auth.logins == 1
