"""Legacy timezone values (abbreviations, ±HH offsets) convert by decisions.yaml's table, never quarantine."""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import cast

from bson import ObjectId
from gaia_db_migration.mapping import SPECS
from gaia_db_migration.pipeline import prepare
from gaia_db_migration.references import KeyIndex
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import Moved, Quarantined
from gaia_db_migration.verify import verify_spec
from pymongo.database import Database
import pytest

USERS_SPEC = next(spec for spec in SPECS if spec.collection == "users")
CREATED = datetime(2025, 9, 1, tzinfo=UTC)


def user(timezone: str) -> RawDocument:
    return {
        "_id": ObjectId("68b5000000000000000000a1"),
        "email": "someone@example.com",
        "name": "Someone",
        "created_at": CREATED,
        "updated_at": CREATED,
        "timezone": timezone,
    }


def moved_user(timezone: str) -> Moved:
    document = user(timezone)
    for normaliser in USERS_SPEC.normalisers:
        document = normaliser(document)
    return USERS_SPEC.move(document)


def test_a_user_stored_with_ist_moves_with_asia_kolkata() -> None:
    (row,) = moved_user("IST").rows["users"]

    assert row["timezone"] == "Asia/Kolkata"


@pytest.mark.parametrize(
    ("stored", "moved"),
    [("+0330", "+03:30"), ("+04", "+04:00"), ("-03", "-03:00"), ("-07:00:00", "-07:00")],
)
def test_a_legacy_offset_moves_as_the_same_offset_in_hh_mm(stored: str, moved: str) -> None:
    (row,) = moved_user(stored).rows["users"]

    assert row["timezone"] == moved


def test_a_valid_zone_moves_unchanged() -> None:
    (row,) = moved_user("Asia/Calcutta").rows["users"]

    assert row["timezone"] == "Asia/Calcutta"


def test_an_unknown_timezone_quarantines_naming_its_value() -> None:
    with pytest.raises(Quarantined, match="XYZ"):
        moved_user("XYZ")


def test_an_offset_with_seconds_quarantines_naming_its_value() -> None:
    with pytest.raises(Quarantined, match="-07:00:15"):
        moved_user("-07:00:15")


class _Collection:
    def __init__(self, documents: list[RawDocument]) -> None:
        self.documents = documents

    def find(self, _query: object, batch_size: int = 0) -> "_Collection":
        return self

    def __iter__(self) -> Iterator[RawDocument]:
        return iter(self.documents)

    def sort(self, _key: str, _direction: int) -> Iterator[RawDocument]:
        return iter(self.documents)


async def test_verify_finds_no_difference_for_a_converted_timezone() -> None:
    source = cast(
        Database[RawDocument],
        {"users": _Collection([user("IST")]), "auth_credentials": _Collection([])},
    )
    target: dict[str, object] = {}

    async def read_back(keys: Sequence[str]) -> Mapping[str, object]:
        return {key: target[key] for key in keys if key in target}

    prepared = prepare(replace(USERS_SPEC, read_back=read_back, references=()), source)
    # What the target reads back for a row written with the canonical zone.
    key, stored = USERS_SPEC.expect(
        prepared.normalise(user("Asia/Kolkata"), KeyIndex(), deferred=True)
    )
    target[key] = stored

    result = await verify_spec(source, prepared, KeyIndex(), left_behind=set())

    assert (result.moved, result.quarantined, result.differences) == (1, 0, [])
