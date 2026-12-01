"""A value stored before envelope encryption opens under the settings ring, bound (v2) or unbound (Fernet)."""

from base64 import b64encode
import json

from cryptography.fernet import Fernet
import pytest

from app.services.envelope.cipher import (
    CredentialCell,
    CredentialColumn,
    CredentialUnreadableError,
    KeyRing,
    SealFormat,
    UnreadableReason,
    derived_key,
    seal_token,
)
from app.services.envelope.legacy import open_legacy, stored_format

KEY_1 = Fernet.generate_key().decode()
KEY_2 = Fernet.generate_key().decode()
SECRET = "ghp_live-token-0123456789abcdef"
CELL = CredentialCell("user-a", "github", CredentialColumn.ACCESS_TOKEN)
RING_INFO = b"gaia/mcp_credentials/aes-256-gcm"


def _ring(current_id: int = 1, others: dict[int, str] | None = None) -> KeyRing:
    return KeyRing.from_settings(KEY_1, others or {}, current_id)


def _seal_v2(ring: KeyRing, cell: CredentialCell, key_id: int = 1) -> str:
    aad = json.dumps(
        ["v2", key_id, cell.user_id, cell.integration_id, cell.column.value],
        separators=(",", ":"),
    ).encode()
    key = derived_key(ring.secrets[key_id], RING_INFO)
    return seal_token("v2", key_id, key, aad, SECRET.encode())


def _unreadable(ring: KeyRing, cell: CredentialCell, stored: str) -> UnreadableReason:
    with pytest.raises(CredentialUnreadableError) as caught:
        open_legacy(ring, cell, stored)
    return caught.value.reason


def test_a_v2_value_opens_in_its_own_cell_and_holds_no_plaintext() -> None:
    ring = _ring()
    sealed = _seal_v2(ring, CELL)

    assert sealed.startswith("v2.1.")
    assert SECRET not in sealed
    opened = open_legacy(ring, CELL, sealed)
    assert (opened.plaintext, opened.format, opened.key_id) == (SECRET, SealFormat.RING, 1)


def test_a_key_in_standard_base64_as_coolify_and_render_generate_it_opens() -> None:
    standard = b64encode(bytes([0xFB, 0xFF] * 16)).decode()
    assert {"+", "/"} <= set(standard)
    ring = KeyRing.from_settings(standard, {}, 1)

    assert open_legacy(ring, CELL, _seal_v2(ring, CELL)).plaintext == SECRET


def test_a_value_sealed_by_an_earlier_release_still_opens() -> None:
    # Sealed once under this fixed key; a change to the key derivation strands every stored row.
    key = "q83vEjRWeJq83vEjRWeJq83vEjRWeJq83vEjRWeJq80="  # pragma: allowlist secret
    stored = "v2.1.AF50QJ39pma_9w68ALDUL9zwrHPa_t4v0D57ZBknkmL6OskdUJTkOSCgGvCkC4fahbo_r-X9XmwDW0E="

    assert open_legacy(KeyRing.from_settings(key, {}, 1), CELL, stored).plaintext == SECRET


@pytest.mark.parametrize(
    "elsewhere",
    [
        CredentialCell("user-b", "github", CredentialColumn.ACCESS_TOKEN),
        CredentialCell("user-a", "gitlab", CredentialColumn.ACCESS_TOKEN),
        CredentialCell("user-a", "github", CredentialColumn.REFRESH_TOKEN),
        CredentialCell("user-a", "github", CredentialColumn.CREDENTIAL),
    ],
    ids=["another user", "another integration", "another column", "the connector column"],
)
def test_a_v2_value_copied_to_another_cell_does_not_open(elsewhere: CredentialCell) -> None:
    ring = _ring()

    assert _unreadable(ring, elsewhere, _seal_v2(ring, CELL)) is UnreadableReason.REJECTED


def test_a_tampered_v2_value_does_not_open() -> None:
    sealed = _seal_v2(_ring(), CELL)
    flipped = sealed[:-6] + ("A" if sealed[-6] != "A" else "B") + sealed[-5:]

    assert _unreadable(_ring(), CELL, flipped) is UnreadableReason.REJECTED


def test_a_v2_value_whose_key_id_was_rewritten_does_not_open() -> None:
    ring = _ring(current_id=2, others={2: KEY_2})
    sealed = _seal_v2(ring, CELL, key_id=2)

    assert _unreadable(ring, CELL, sealed.replace("v2.2.", "v2.1.", 1)) is UnreadableReason.REJECTED


@pytest.mark.parametrize(
    "stored",
    ["v2.", "v2.1", "v2.1.", "v2.0.AAAA", "v2.x.AAAA", "v2.1.AAAA", "v2.1.not base64!", "v2.1.A"],
)
def test_a_malformed_v2_value_does_not_open(stored: str) -> None:
    assert _unreadable(_ring(), CELL, stored) is UnreadableReason.MALFORMED


def test_a_v2_value_under_a_key_the_ring_dropped_does_not_open() -> None:
    sealed = _seal_v2(_ring(current_id=2, others={2: KEY_2}), CELL, key_id=2)

    assert _unreadable(_ring(), CELL, sealed) is UnreadableReason.UNKNOWN_KEY


def test_a_legacy_fernet_value_opens_under_key_one_unbound() -> None:
    legacy = Fernet(KEY_1.encode()).encrypt(SECRET.encode()).decode()

    opened = open_legacy(_ring(current_id=2, others={2: KEY_2}), CELL, legacy)

    assert (opened.plaintext, opened.format, opened.key_id) == (SECRET, SealFormat.FERNET, 1)


def test_a_legacy_value_under_another_fernet_key_does_not_open() -> None:
    legacy = Fernet(KEY_2.encode()).encrypt(SECRET.encode()).decode()

    assert _unreadable(_ring(), CELL, legacy) is UnreadableReason.REJECTED


def test_a_legacy_value_does_not_open_without_key_one() -> None:
    legacy = Fernet(KEY_1.encode()).encrypt(SECRET.encode()).decode()
    ring = KeyRing.from_settings(None, {2: KEY_2}, 2)

    assert _unreadable(ring, CELL, legacy) is UnreadableReason.UNKNOWN_KEY


@pytest.mark.parametrize(
    ("column", "stored", "expected"),
    [
        (CredentialColumn.ACCESS_TOKEN, "v3.1.AAAA", SealFormat.SEALED),
        (CredentialColumn.CLIENT_REGISTRATION, '{"client_id": "x"}', SealFormat.PLAINTEXT),
        (CredentialColumn.ACCESS_TOKEN, '{"client_id": "x"}', SealFormat.FERNET),
        (CredentialColumn.ACCESS_TOKEN, "v2.1.AAAA", SealFormat.RING),
        (CredentialColumn.ACCESS_TOKEN, "gAAAAAB-token", SealFormat.FERNET),
    ],
)
def test_a_stored_value_is_classified_by_its_format_and_column(
    column: CredentialColumn, stored: str, expected: SealFormat
) -> None:
    assert stored_format(column, stored) == expected
