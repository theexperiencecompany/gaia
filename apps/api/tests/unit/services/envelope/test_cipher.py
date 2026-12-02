"""A sealed value opens only in the cell it was sealed for, under its owner's data key."""

from base64 import urlsafe_b64decode, urlsafe_b64encode

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import pytest

from app.services.envelope.cipher import (
    INSTANCE_OWNER,
    BrowserStateCell,
    CredentialCell,
    CredentialColumn,
    CredentialKeyConfigError,
    CredentialUnreadableError,
    DataKey,
    KeyRing,
    ProviderCredentialCell,
    SealedCell,
    SealFormat,
    UnreadableReason,
    VaultCell,
    VaultField,
    is_sealed,
)

KEY_1 = Fernet.generate_key().decode()
KEY_2 = Fernet.generate_key().decode()
SECRET = "ghp_live-token-0123456789abcdef"
CELL = CredentialCell("user-a", "github", CredentialColumn.ACCESS_TOKEN)
DATA_KEY = DataKey("user-a", 1, bytes(range(32)))


def _unreadable(key: DataKey, cell: SealedCell, stored: str) -> UnreadableReason:
    with pytest.raises(CredentialUnreadableError) as caught:
        key.open(cell, stored)
    return caught.value.reason


def test_a_sealed_value_opens_in_its_own_cell_and_holds_no_plaintext() -> None:
    sealed = DATA_KEY.seal(CELL, SECRET)

    assert sealed.startswith("v3.1.")
    assert is_sealed(sealed)
    assert SECRET not in sealed
    opened = DATA_KEY.open(CELL, sealed)
    assert (opened.plaintext, opened.format, opened.key_id) == (SECRET, SealFormat.SEALED, 1)


def test_a_vault_field_seals_and_opens_in_its_own_cell() -> None:
    cell = VaultCell("user-a", "item-1", VaultField.SECRET)

    assert DATA_KEY.open(cell, DATA_KEY.seal(cell, SECRET)).plaintext == SECRET


def test_two_seals_of_one_value_differ() -> None:
    assert DATA_KEY.seal(CELL, SECRET) != DATA_KEY.seal(CELL, SECRET)


@pytest.mark.parametrize(
    "elsewhere",
    [
        CredentialCell("user-a", "gitlab", CredentialColumn.ACCESS_TOKEN),
        CredentialCell("user-a", "github", CredentialColumn.REFRESH_TOKEN),
        CredentialCell("user-a", "github", CredentialColumn.CREDENTIAL),
        VaultCell("user-a", "github", VaultField.SECRET),
    ],
    ids=["another integration", "another column", "the connector column", "a vault item"],
)
def test_a_value_copied_to_another_cell_does_not_open(
    elsewhere: CredentialCell | VaultCell,
) -> None:
    sealed = DATA_KEY.seal(CELL, SECRET)

    assert _unreadable(DATA_KEY, elsewhere, sealed) is UnreadableReason.REJECTED


def test_a_value_copied_to_another_user_does_not_open_with_their_key() -> None:
    other = DataKey("user-b", 1, bytes(range(1, 33)))
    elsewhere = CredentialCell("user-b", "github", CredentialColumn.ACCESS_TOKEN)

    assert _unreadable(other, elsewhere, DATA_KEY.seal(CELL, SECRET)) is UnreadableReason.REJECTED


def test_a_key_does_not_open_another_users_cell() -> None:
    elsewhere = CredentialCell("user-b", "github", CredentialColumn.ACCESS_TOKEN)

    sealed = DATA_KEY.seal(CELL, SECRET)

    assert _unreadable(DATA_KEY, elsewhere, sealed) is UnreadableReason.UNKNOWN_KEY


def test_a_value_sealed_under_another_data_key_version_does_not_open() -> None:
    sealed = DataKey("user-a", 2, bytes(range(32))).seal(CELL, SECRET)

    assert _unreadable(DATA_KEY, CELL, sealed) is UnreadableReason.UNKNOWN_KEY


def test_a_value_sealed_under_other_key_bytes_does_not_open() -> None:
    sealed = DataKey("user-a", 1, bytes(range(1, 33))).seal(CELL, SECRET)

    assert _unreadable(DATA_KEY, CELL, sealed) is UnreadableReason.REJECTED


def test_a_tampered_value_does_not_open() -> None:
    sealed = DATA_KEY.seal(CELL, SECRET)
    flipped = sealed[:-6] + ("A" if sealed[-6] != "A" else "B") + sealed[-5:]

    assert _unreadable(DATA_KEY, CELL, flipped) is UnreadableReason.REJECTED


@pytest.mark.parametrize(
    "stored",
    ["v3.", "v3.1", "v3.1.", "v3.0.AAAA", "v3.x.AAAA", "v3.1.AAAA", "v3.1.not base64!", "v3.1.A"],
)
def test_a_malformed_value_does_not_open(stored: str) -> None:
    assert _unreadable(DATA_KEY, CELL, stored) is UnreadableReason.MALFORMED


def test_a_pre_envelope_value_is_not_opened_by_a_data_key() -> None:
    assert not is_sealed("v2.1.AAAA")
    assert _unreadable(DATA_KEY, CELL, "v2.1.AAAA") is UnreadableReason.MALFORMED


# Named by the message: ids built from the random keys would differ between xdist workers.
BAD_KEY_SETTINGS: list[tuple[str | None, dict[int, str], int, str]] = [
    (None, {}, 1, "CREDENTIAL_ENCRYPTION_KEY_ID 1 names no key"),
    (KEY_1, {}, 2, "CREDENTIAL_ENCRYPTION_KEY_ID 2 names no key"),
    ("not base64!", {}, 1, "CREDENTIAL_ENCRYPTION_KEY is not url-safe base64"),
    ("c2hvcnQ=", {}, 1, "CREDENTIAL_ENCRYPTION_KEY must decode to 32 bytes"),
    (KEY_1, {1: KEY_2}, 1, "CREDENTIAL_ENCRYPTION_KEYS ids start at 2"),
    (KEY_1, {3: "c2hvcnQ="}, 1, "CREDENTIAL_ENCRYPTION_KEYS[3] must decode to 32 bytes"),
]


@pytest.mark.parametrize(
    ("primary", "others", "current_id", "names"),
    BAD_KEY_SETTINGS,
    ids=[case[-1] for case in BAD_KEY_SETTINGS],
)
def test_bad_key_settings_fail_naming_the_setting_never_its_value(
    primary: str | None, others: dict[int, str], current_id: int, names: str
) -> None:
    with pytest.raises(CredentialKeyConfigError) as caught:
        KeyRing.from_settings(primary, others, current_id)

    assert names in str(caught.value)
    for value in (primary, *others.values()):
        assert value is None or value not in str(caught.value)


def test_a_valid_ring_holds_every_key_by_id() -> None:
    ring = KeyRing.from_settings(KEY_1, {2: KEY_2}, 2)

    assert (ring.current_id, sorted(ring.secrets)) == (2, [1, 2])


def test_an_unreadable_error_names_the_cell_never_the_value() -> None:
    elsewhere = CredentialCell("user-a", "github", CredentialColumn.REFRESH_TOKEN)

    with pytest.raises(CredentialUnreadableError) as caught:
        DATA_KEY.open(elsewhere, DATA_KEY.seal(CELL, SECRET))

    assert str(caught.value) == "the stored refresh_token of github did not open: rejected"


def test_a_value_with_an_empty_plaintext_seals_and_opens() -> None:
    assert DATA_KEY.open(CELL, DATA_KEY.seal(CELL, "")).plaintext == ""


def test_a_sealed_value_is_bound_to_its_cell_by_a_fixed_compact_associated_data() -> None:
    aad = b'["v3",1,"user-a","mcp","github","access_token"]'
    nonce = bytes(12)
    token = (
        "v3.1."
        + urlsafe_b64encode(
            nonce + AESGCM(DATA_KEY.secret).encrypt(nonce, SECRET.encode(), aad)
        ).decode()
    )

    assert DATA_KEY.open(CELL, token).plaintext == SECRET

    sealed = DATA_KEY.seal(CELL, SECRET)
    blob = urlsafe_b64decode(sealed.rsplit(".", 1)[1])
    assert AESGCM(DATA_KEY.secret).decrypt(blob[:12], blob[12:], aad) == SECRET.encode()


@pytest.mark.parametrize(
    "elsewhere",
    [
        BrowserStateCell("user-a", "evil.example"),
        CredentialCell("user-a", "example.com", CredentialColumn.ACCESS_TOKEN),
        VaultCell("user-a", "example.com", VaultField.SECRET),
    ],
    ids=["another domain", "an mcp row", "a vault item"],
)
def test_a_browser_login_copied_to_another_cell_does_not_open(elsewhere: SealedCell) -> None:
    sealed = DATA_KEY.seal(BrowserStateCell("user-a", "example.com"), SECRET)

    assert _unreadable(DATA_KEY, elsewhere, sealed) is UnreadableReason.REJECTED


def test_a_browser_login_copied_to_another_user_does_not_open() -> None:
    sealed = DATA_KEY.seal(BrowserStateCell("user-a", "example.com"), SECRET)
    other = DataKey("user-b", 1, bytes(range(1, 33)))

    assert (
        _unreadable(other, BrowserStateCell("user-b", "example.com"), sealed)
        is UnreadableReason.REJECTED
    )


def test_a_provider_config_is_owned_by_the_instance_and_bound_to_its_provider() -> None:
    instance_key = DataKey(INSTANCE_OWNER, 1, bytes(range(2, 34)))
    sealed = instance_key.seal(ProviderCredentialCell("openai"), SECRET)

    assert instance_key.open(ProviderCredentialCell("openai"), sealed).plaintext == SECRET
    assert (
        _unreadable(instance_key, ProviderCredentialCell("tavily"), sealed)
        is UnreadableReason.REJECTED
    )
    assert (
        _unreadable(DATA_KEY, ProviderCredentialCell("openai"), sealed)
        is UnreadableReason.UNKNOWN_KEY
    )
