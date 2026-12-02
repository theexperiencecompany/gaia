"""The KEK wraps a user's data key for that user alone, and a refusal or outage fails loud."""

from base64 import b64encode
import re
from types import SimpleNamespace

from botocore.exceptions import ClientError, EndpointConnectionError
from botocore.stub import ANY, Stubber
from cryptography.fernet import Fernet
import pytest

from app.config.deployment import DeploymentKind
from app.config.settings import settings
from app.services.envelope import kek as kek_module
from app.services.envelope.cipher import KeyRing
from app.services.envelope.kek import (
    DATA_KEY_PURPOSE,
    AwsKmsKek,
    DataKeyOwner,
    EnvKek,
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


async def test_the_wrap_names_the_kek_that_opens_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", KEY_1)
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEYS", {})
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY_ID", 1)

    assert isinstance(kek_for_wrapped("env.1.abc"), EnvKek)
    with pytest.raises(KekError, match="names no known KEK"):
        kek_for_wrapped("v3.1.abc")


def _exact(message: str) -> str:
    return f"^{re.escape(message)}$"


async def test_an_env_kek_refusals_say_exactly_what_went_wrong() -> None:
    kek = _env()
    wrapped_by_ring_two = await _env(current=2, others={2: KEY_2}).wrap(ALICE, DATA_KEY)
    wrapped = await kek.wrap(ALICE, DATA_KEY)

    with pytest.raises(KekError, match=_exact("the wrapped data key is not an env-KEK wrap")):
        await kek.unwrap(ALICE, "aws.key.Y2lwaGVy")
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


ARN = "arn:aws:kms:eu-west-1:123456789012:key/1234abcd-12ab-34cd-56ef-1234567890ab"
CIPHERTEXT = b"kms-ciphertext-blob"
ALICE_CONTEXT = {"purpose": DATA_KEY_PURPOSE, "user": "alice", "version": "1"}


def _aws() -> tuple[AwsKmsKek, Stubber]:
    """Build a KMS KEK whose boto3 client answers from a Stubber that checks every request exactly."""
    kek = AwsKmsKek(ARN, "AKIATEST", "test-secret")
    stub = Stubber(kek._client)
    stub.activate()
    return kek, stub


async def test_a_kms_wrap_names_its_key_and_binds_the_purpose_user_and_version() -> None:
    kek, stub = _aws()
    stub.add_response(
        "encrypt",
        {"CiphertextBlob": CIPHERTEXT, "KeyId": ARN},
        {"KeyId": ARN, "Plaintext": DATA_KEY, "EncryptionContext": ALICE_CONTEXT},
    )
    stub.add_response(
        "decrypt",
        {"Plaintext": DATA_KEY, "KeyId": ARN},
        {"KeyId": ARN, "CiphertextBlob": CIPHERTEXT, "EncryptionContext": ALICE_CONTEXT},
    )

    wrapped = await kek.wrap(ALICE, DATA_KEY)

    assert wrapped == f"aws.{ARN}.{b64encode(CIPHERTEXT).decode()}"
    assert await kek.unwrap(ALICE, wrapped) == DATA_KEY
    assert kek.key_id == ARN
    stub.assert_no_pending_responses()


async def test_a_new_data_key_comes_from_kms_with_its_wrap() -> None:
    kek, stub = _aws()
    stub.add_response(
        "generate_data_key",
        {"Plaintext": DATA_KEY, "CiphertextBlob": CIPHERTEXT, "KeyId": ARN},
        {"KeyId": ARN, "KeySpec": "AES_256", "EncryptionContext": ALICE_CONTEXT},
    )

    made, wrapped = await kek.new_data_key(ALICE)

    assert (made, wrapped) == (DATA_KEY, f"aws.{ARN}.{b64encode(CIPHERTEXT).decode()}")


async def test_a_kms_wrap_opened_for_another_user_is_refused_by_kms() -> None:
    kek, stub = _aws()
    stub.add_client_error(
        "decrypt",
        service_error_code="InvalidCiphertextException",
        expected_params={
            "KeyId": ARN,
            "CiphertextBlob": CIPHERTEXT,
            "EncryptionContext": {"purpose": DATA_KEY_PURPOSE, "user": "bob", "version": "1"},
        },
    )

    with pytest.raises(
        KekError, match=_exact("AWS KMS refused decrypt (InvalidCiphertextException)")
    ):
        await kek.unwrap(BOB, f"aws.{ARN}.{b64encode(CIPHERTEXT).decode()}")


async def test_a_missing_grant_or_an_outage_fails_loud_without_retrying_elsewhere(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kek, stub = _aws()
    stub.add_client_error("encrypt", service_error_code="AccessDeniedException")

    with pytest.raises(KekError, match=_exact("AWS KMS refused encrypt (AccessDeniedException)")):
        await kek.wrap(ALICE, DATA_KEY)

    def unreachable(**_: object) -> object:
        raise EndpointConnectionError(endpoint_url="https://kms.eu-west-1.amazonaws.com")

    stub.deactivate()
    monkeypatch.setattr(kek._client, "encrypt", unreachable)
    with pytest.raises(KekError, match=_exact("AWS KMS is unreachable: EndpointConnectionError")):
        await kek.wrap(ALICE, DATA_KEY)


async def test_a_kms_answer_without_its_blob_is_refused() -> None:
    kek, stub = _aws()
    stub.add_response(
        "encrypt", {"KeyId": ARN}, {"KeyId": ARN, "Plaintext": ANY, "EncryptionContext": ANY}
    )

    with pytest.raises(KekError, match=_exact("AWS KMS answered without CiphertextBlob")):
        await kek.wrap(ALICE, DATA_KEY)


async def test_a_kms_kek_refuses_a_wrap_that_is_not_its_own() -> None:
    kek, _ = _aws()
    not_a_wrap = "the wrapped data key is not an AWS KMS wrap"

    for wrapped in ("env.1.abc", f"aws.{ARN}.", "aws.abc"):
        with pytest.raises(KekError, match=_exact(not_a_wrap)):
            await kek.unwrap(ALICE, wrapped)
    other = ARN.replace("1234abcd", "9999abcd")
    with pytest.raises(
        KekError,
        match=_exact(f"the data key was wrapped under KMS key {other}, not the current one"),
    ):
        await kek.unwrap(ALICE, f"aws.{other}.Y2lwaGVy")


@pytest.mark.parametrize(
    "arn",
    ["kms-key-1", "arn:aws:s3:::bucket", "arn:aws:kms:eu-west-1:123:key/x"],
    ids=["a bare id", "another service", "a short account"],
)
def test_only_a_kms_key_arn_is_accepted_and_its_region_is_the_clients(arn: str) -> None:
    with pytest.raises(
        KekError,
        match=_exact(
            "VAULT_KMS_KEY_ARN is not an AWS KMS key ARN (arn:aws:kms:<region>:<account>:key/<id>)"
        ),
    ):
        AwsKmsKek(arn, "AKIATEST", "test-secret")
    meta = AwsKmsKek(ARN, "AKIATEST", "test-secret")._client.meta
    assert meta.region_name == "eu-west-1"
    # A KMS that hangs fails the call within seconds instead of holding the request.
    assert (meta.config.connect_timeout, meta.config.read_timeout) == (5, 5)


def _kms_settings(monkeypatch: pytest.MonkeyPatch, **overrides: str | None) -> None:
    values: dict[str, str | None] = {
        "VAULT_KMS_KEY_ARN": ARN,
        "VAULT_KMS_ACCESS_KEY_ID": "AKIATEST",
        "VAULT_KMS_SECRET_ACCESS_KEY": "test-secret",
        "CREDENTIAL_ENCRYPTION_KEY": None,
    }
    for name, value in {**values, **overrides}.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(kek_module, "_aws_keks", {})


def test_the_current_kek_is_the_kms_key_when_set_and_one_client_serves_every_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _kms_settings(monkeypatch)

    first = current_kek()

    assert isinstance(first, AwsKmsKek)
    assert first.key_id == ARN
    assert current_kek() is first
    assert kek_for_wrapped(f"aws.{ARN}.abc") is first


def test_a_kms_key_without_its_iam_user_fails_naming_both_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _kms_settings(monkeypatch, VAULT_KMS_SECRET_ACCESS_KEY=None)

    with pytest.raises(
        KekError,
        match=_exact(
            "VAULT_KMS_KEY_ARN is set but VAULT_KMS_ACCESS_KEY_ID or "
            "VAULT_KMS_SECRET_ACCESS_KEY is not"
        ),
    ):
        current_kek()


def _production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        type(settings),
        "deployment",
        property(lambda _self: SimpleNamespace(kind=DeploymentKind.PRODUCTION)),
    )


async def test_gaia_cloud_never_falls_back_to_the_env_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _kms_settings(monkeypatch, VAULT_KMS_KEY_ARN=None, CREDENTIAL_ENCRYPTION_KEY=KEY_1)
    _production(monkeypatch)
    cloud_only = "GAIA Cloud wraps data keys only with AWS KMS: set VAULT_KMS_KEY_ARN"

    with pytest.raises(KekError, match=_exact(cloud_only)):
        current_kek()
    with pytest.raises(KekError, match=_exact(cloud_only)):
        await probe_kek()
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", None)
    with pytest.raises(KekError, match=_exact(cloud_only)):
        await probe_kek()


async def test_a_self_host_uses_its_env_ring_and_says_so_when_it_has_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _kms_settings(monkeypatch, VAULT_KMS_KEY_ARN=None, CREDENTIAL_ENCRYPTION_KEY=KEY_1)
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEYS", {})
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY_ID", 1)

    assert isinstance(current_kek(), EnvKek)
    await probe_kek()
    unused = _RecordingKek()
    monkeypatch.setattr(kek_module, "current_kek", lambda: unused)
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", None)
    await probe_kek()
    assert unused.owners == []


class _RecordingKek:
    """A KEK that records whose key it made, wrapped and unwrapped; the stored value is the key itself."""

    name = "recording"
    key_id = "recording"

    def __init__(self, unwraps_to: bytes | None = None) -> None:
        self.owners: list[DataKeyOwner] = []
        self.unwraps_to = unwraps_to
        self.stored = b""

    async def new_data_key(self, owner: DataKeyOwner) -> tuple[bytes, str]:
        self.owners.append(owner)
        self.stored = bytes(range(32, 64))
        return self.stored, "made"

    async def wrap(self, owner: DataKeyOwner, data_key: bytes) -> str:
        self.owners.append(owner)
        return "wrapped"

    async def unwrap(self, owner: DataKeyOwner, wrapped: str) -> bytes:
        self.owners.append(owner)
        return self.unwraps_to or self.stored


async def test_the_probe_makes_wraps_and_opens_a_throwaway_key_for_a_reserved_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe_kek_double = _RecordingKek()
    monkeypatch.setattr(kek_module, "current_kek", lambda: probe_kek_double)
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", KEY_1)

    await probe_kek()

    assert probe_kek_double.owners == [DataKeyOwner("kek-probe", 1)] * 4


async def test_the_probe_fails_when_the_kek_hands_back_another_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(kek_module, "current_kek", lambda: _RecordingKek(unwraps_to=b"other"))
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", KEY_1)

    with pytest.raises(
        KekError, match=_exact("the recording KEK returned another key than it wrapped")
    ):
        await probe_kek()


async def test_the_probe_runs_through_kms_when_its_key_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _kms_settings(monkeypatch)
    kek = current_kek()
    assert isinstance(kek, AwsKmsKek)
    stub = Stubber(kek._client)
    stub.add_response(
        "generate_data_key", {"Plaintext": DATA_KEY, "CiphertextBlob": CIPHERTEXT}, None
    )
    stub.add_response("encrypt", {"CiphertextBlob": b"second"}, None)
    stub.add_response("decrypt", {"Plaintext": DATA_KEY}, None)
    stub.add_response("decrypt", {"Plaintext": DATA_KEY}, None)
    stub.activate()

    await probe_kek()

    stub.assert_no_pending_responses()


async def test_a_kms_refusal_without_an_error_code_still_fails_loud(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kek, _ = _aws()

    def refused(**_: object) -> object:
        raise ClientError({}, "Encrypt")

    monkeypatch.setattr(kek._client, "encrypt", refused)

    with pytest.raises(KekError, match=_exact("AWS KMS refused encrypt (unknown)")):
        await kek.wrap(ALICE, DATA_KEY)
