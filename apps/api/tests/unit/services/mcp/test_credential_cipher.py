"""A sealed credential opens only in the cell it was sealed for, under a key the ring still holds."""

from base64 import b64encode

from cryptography.fernet import Fernet
import pytest

from app.services.mcp.credential_cipher import (
    CredentialCell,
    CredentialColumn,
    CredentialKeyConfigError,
    CredentialUnreadableError,
    KeyRing,
    SealFormat,
    UnreadableReason,
)

KEY_1 = Fernet.generate_key().decode()
KEY_2 = Fernet.generate_key().decode()
SECRET = "ghp_live-token-0123456789abcdef"
CELL = CredentialCell("user-a", "github", CredentialColumn.CREDENTIAL)
TOKEN_CELL = CredentialCell("user-a", "github", CredentialColumn.ACCESS_TOKEN)


def _ring(current_id: int = 1, others: dict[int, str] | None = None) -> KeyRing:
    return KeyRing.from_settings(KEY_1, others or {}, current_id)


def _unreadable(ring: KeyRing, cell: CredentialCell, stored: str) -> UnreadableReason:
    with pytest.raises(CredentialUnreadableError) as caught:
        ring.open(cell, stored)
    return caught.value.reason


def test_a_sealed_value_opens_in_its_own_cell_and_holds_no_plaintext() -> None:
    ring = _ring()
    sealed = ring.seal(CELL, SECRET)

    assert sealed.startswith("v2.1.")
    assert SECRET not in sealed
    opened = ring.open(CELL, sealed)
    assert (opened.plaintext, opened.format, opened.key_id) == (SECRET, SealFormat.SEALED, 1)


def test_a_key_in_standard_base64_as_coolify_and_render_generate_it_seals_and_opens() -> None:
    standard = b64encode(bytes([0xFB, 0xFF] * 16)).decode()
    assert {"+", "/"} <= set(standard)
    ring = KeyRing.from_settings(standard, {}, 1)

    assert ring.open(CELL, ring.seal(CELL, SECRET)).plaintext == SECRET


def test_a_value_sealed_by_an_earlier_release_still_opens() -> None:
    # Sealed once under this fixed key; a change to the key derivation strands every stored row.
    key = "q83vEjRWeJq83vEjRWeJq83vEjRWeJq83vEjRWeJq80="  # pragma: allowlist secret
    stored = "v2.1.AF50QJ39pma_9w68ALDUL9zwrHPa_t4v0D57ZBknkmL6OskdUJTkOSCgGvCkC4fahbo_r-X9XmwDW0E="

    assert KeyRing.from_settings(key, {}, 1).open(TOKEN_CELL, stored).plaintext == SECRET


@pytest.mark.parametrize("column", [CredentialColumn.ACCESS_TOKEN, CredentialColumn.REFRESH_TOKEN])
def test_a_token_is_written_as_the_previous_release_reads_it(column: CredentialColumn) -> None:
    # Its replicas serve beside this release during a deploy, and again after a rollback.
    ring = _ring()
    cell = CredentialCell("user-a", "github", column)
    stored = ring.seal(cell, SECRET)

    assert Fernet(KEY_1.encode()).decrypt(stored.encode()).decode() == SECRET
    assert ring.open(cell, stored).plaintext == SECRET


def test_a_registration_is_written_as_the_previous_release_reads_it() -> None:
    cell = CredentialCell("user-a", "github", CredentialColumn.CLIENT_REGISTRATION)

    assert _ring().seal(cell, '{"client_id": "cid"}') == '{"client_id": "cid"}'


def test_a_rotated_ring_seals_every_column_under_its_new_key() -> None:
    ring = _ring(2, {2: KEY_2})

    for column in CredentialColumn:
        assert ring.seal(CredentialCell("u", "i", column), SECRET).startswith("v2.2.")


def test_two_seals_of_one_value_differ() -> None:
    ring = _ring()

    assert ring.seal(CELL, SECRET) != ring.seal(CELL, SECRET)


@pytest.mark.parametrize(
    "elsewhere",
    [
        CredentialCell("user-b", "github", CredentialColumn.CREDENTIAL),
        CredentialCell("user-a", "gitlab", CredentialColumn.CREDENTIAL),
        TOKEN_CELL,
    ],
    ids=["another user", "another integration", "another column"],
)
def test_a_value_copied_to_another_cell_does_not_open(elsewhere: CredentialCell) -> None:
    ring = _ring()

    assert _unreadable(ring, elsewhere, ring.seal(CELL, SECRET)) is UnreadableReason.REJECTED


def test_a_tampered_value_does_not_open() -> None:
    ring = _ring()
    sealed = ring.seal(CELL, SECRET)
    flipped = sealed[:-6] + ("A" if sealed[-6] != "A" else "B") + sealed[-5:]

    assert _unreadable(ring, CELL, flipped) is UnreadableReason.REJECTED


def test_a_value_whose_key_id_was_rewritten_does_not_open() -> None:
    ring = _ring(current_id=2, others={2: KEY_2})
    sealed = ring.seal(CELL, SECRET)

    assert _unreadable(ring, CELL, sealed.replace("v2.2.", "v2.1.", 1)) is UnreadableReason.REJECTED


@pytest.mark.parametrize(
    "stored",
    ["v2.", "v2.1", "v2.1.", "v2.0.AAAA", "v2.x.AAAA", "v2.1.AAAA", "v2.1.not base64!", "v2.1.A"],
)
def test_a_malformed_value_does_not_open(stored: str) -> None:
    assert _unreadable(_ring(), CELL, stored) is UnreadableReason.MALFORMED


def test_after_rotation_new_values_seal_under_the_new_key_and_old_ones_still_open() -> None:
    old = _ring().seal(CELL, SECRET)
    rotated = _ring(current_id=2, others={2: KEY_2})

    assert rotated.open(CELL, old).key_id == 1
    fresh = rotated.seal(CELL, SECRET)
    assert fresh.startswith("v2.2.")
    assert rotated.open(CELL, fresh).plaintext == SECRET


def test_a_value_sealed_under_a_key_the_ring_dropped_does_not_open() -> None:
    sealed = _ring(current_id=2, others={2: KEY_2}).seal(CELL, SECRET)

    assert _unreadable(_ring(), CELL, sealed) is UnreadableReason.UNKNOWN_KEY


def test_a_legacy_fernet_value_opens_under_key_one_unbound() -> None:
    legacy = Fernet(KEY_1.encode()).encrypt(SECRET.encode()).decode()

    opened = _ring(current_id=2, others={2: KEY_2}).open(CELL, legacy)

    assert (opened.plaintext, opened.format, opened.key_id) == (SECRET, SealFormat.FERNET, 1)


def test_a_legacy_value_under_another_fernet_key_does_not_open() -> None:
    legacy = Fernet(KEY_2.encode()).encrypt(SECRET.encode()).decode()

    assert _unreadable(_ring(), CELL, legacy) is UnreadableReason.REJECTED


def test_a_legacy_value_does_not_open_without_key_one() -> None:
    legacy = Fernet(KEY_1.encode()).encrypt(SECRET.encode()).decode()
    ring = KeyRing.from_settings(None, {2: KEY_2}, 2)

    assert _unreadable(ring, CELL, legacy) is UnreadableReason.UNKNOWN_KEY


# Named by the message: ids built from the random keys would differ between xdist workers.
BAD_KEY_SETTINGS: list[tuple[str | None, dict[int, str], int, str]] = [
    (None, {}, 1, "MCP_ENCRYPTION_KEY_ID 1 names no key"),
    (KEY_1, {}, 2, "MCP_ENCRYPTION_KEY_ID 2 names no key"),
    ("not base64!", {}, 1, "MCP_ENCRYPTION_KEY is not url-safe base64"),
    ("c2hvcnQ=", {}, 1, "MCP_ENCRYPTION_KEY must decode to 32 bytes"),
    (KEY_1, {1: KEY_2}, 1, "MCP_ENCRYPTION_KEYS ids start at 2"),
    (KEY_1, {3: "c2hvcnQ="}, 1, "MCP_ENCRYPTION_KEYS[3] must decode to 32 bytes"),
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


def test_an_unreadable_error_names_the_cell_never_the_value() -> None:
    ring = _ring()
    sealed = ring.seal(CELL, SECRET)
    elsewhere = CredentialCell("user-b", "github", CredentialColumn.ACCESS_TOKEN)

    with pytest.raises(CredentialUnreadableError) as caught:
        ring.open(elsewhere, sealed)

    assert str(caught.value) == "the stored access_token of github did not open: rejected"
