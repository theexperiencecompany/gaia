from datetime import UTC, date, datetime

from gaia_db_migration.build import plain
from gaia_db_migration.fidelity import UnfaithfulParseError, parse
from gaia_db_migration.references import KeyIndex, apply_references
from gaia_db_migration.spec import KeySet, OnMissing, Quarantined, Reference
from pydantic import BaseModel, Field, computed_field
import pytest

USERS = KeySet("users", ("id",))
PAIRS = KeySet("conversations", ("conversation_id", "user_id"))


class Inner(BaseModel):
    label: str


class Stored(BaseModel):
    name: str
    at: datetime | None = None
    count: float = 0
    inner: Inner | None = None
    tags: list[str] = Field(default_factory=list)
    alias_field: str | None = Field(default=None, alias="aliasField")


def findings(document: dict[str, object], dropped: frozenset[str] = frozenset()) -> set[str]:
    with pytest.raises(UnfaithfulParseError) as raised:
        parse(Stored, document, dropped)
    return {f"{f.path}: {f.reason}" for f in raised.value.findings}


def test_a_faithful_document_parses() -> None:
    parsed = parse(Stored, {"name": "a", "at": datetime(2026, 1, 1), "count": 3, "aliasField": "x"})
    assert parsed.count == 3
    assert parsed.alias_field == "x"


def test_a_field_the_model_drops_is_a_finding() -> None:
    assert findings({"name": "a", "legacy": 1}) == {"legacy: dropped by the model"}


def test_a_nested_field_the_model_drops_is_a_finding() -> None:
    assert findings({"name": "a", "inner": {"label": "l", "old": "x"}}) == {
        "inner.old: dropped by the model"
    }


def test_a_string_the_model_coerces_to_a_date_is_a_finding() -> None:
    assert findings({"name": "a", "at": "2026-01-01T00:00:00Z"}) == {
        "at: value changed by the model"
    }


def test_null_and_empty_unmodelled_values_carry_no_data() -> None:
    assert parse(Stored, {"name": "a", "gone": None, "empty": [], "blank": {}}).name == "a"


def test_a_declared_drop_is_not_a_finding() -> None:
    assert parse(Stored, {"name": "a", "inner": {"label": "l", "old": 1}}, frozenset({"inner.*"}))


def test_a_refused_document_names_the_field() -> None:
    assert findings({"name": 3}) == {"name: string_type"}


def test_naive_and_aware_utc_are_the_same_instant() -> None:
    aware = datetime(2026, 1, 1, tzinfo=UTC)
    assert parse(Stored, {"name": "a", "at": aware.replace(tzinfo=None)}).at is not None


def index(**keys: set[tuple[str, ...]]) -> KeyIndex:
    known = KeyIndex()
    for table, held in keys.items():
        known.add(USERS if table == "users" else PAIRS, held)
    return known


def test_a_dangling_cascade_reference_quarantines_the_document() -> None:
    with pytest.raises(Quarantined, match="orphan: drop user_id -> users"):
        apply_references(
            {"user_id": "gone"},
            [Reference(("user_id",), USERS, OnMissing.DROP)],
            index(users={("u1",)}),
        )


def test_a_dangling_set_null_reference_becomes_null_and_is_counted() -> None:
    known = index(users={("u1",)})
    reference = Reference(("owner.id",), USERS, OnMissing.NULL)
    resolved = apply_references({"owner": {"id": "gone"}}, [reference], known)
    assert resolved == {"owner": {"id": None}}
    assert known.resolved[reference.name] == 1


def test_a_live_or_absent_reference_is_kept() -> None:
    known = index(users={("u1",)})
    reference = Reference(("user_id",), USERS, OnMissing.DROP)
    assert apply_references({"user_id": "u1"}, [reference], known) == {"user_id": "u1"}
    assert apply_references({"user_id": None}, [reference], known) == {"user_id": None}


def test_prune_removes_only_the_dangling_ids() -> None:
    known = index(users={("u1",), ("u2",)})
    reference = Reference(("failed",), USERS, OnMissing.PRUNE)
    assert apply_references({"failed": ["u1", "gone", "u2"]}, [reference], known) == {
        "failed": ["u1", "u2"]
    }


def test_drop_item_removes_only_the_list_items_naming_a_missing_row() -> None:
    accounts = KeySet("user_integration_accounts", ("id",))
    known = KeyIndex(keys={accounts: {("a1",)}})
    reference = Reference(("watches.account_id",), accounts, OnMissing.DROP_ITEM)
    document = {
        "watches": [
            {"id": 1, "account_id": "a1"},
            {"id": 2, "account_id": "gone"},
            {"id": 3, "account_id": None},
        ]
    }

    assert apply_references(document, [reference], known) == {
        "watches": [{"id": 1, "account_id": "a1"}, {"id": 3, "account_id": None}]
    }
    assert known.resolved[reference.name] == 1


def test_a_composite_reference_must_match_every_column() -> None:
    known = index(conversations={("c1", "u1")})
    reference = Reference(("conversation_id", "user_id"), PAIRS, OnMissing.DROP)
    assert apply_references({"conversation_id": "c1", "user_id": "u1"}, [reference], known)
    with pytest.raises(Quarantined):
        apply_references({"conversation_id": "c1", "user_id": "u2"}, [reference], known)


def test_a_dangling_owned_set_null_reference_clears_the_id_and_keeps_the_owner() -> None:
    known = index(conversations={("c1", "u1")})
    reference = Reference(("conversation_id", "user_id"), PAIRS, OnMissing.NULL)
    assert apply_references({"conversation_id": "c1", "user_id": "u2"}, [reference], known) == {
        "conversation_id": None,
        "user_id": "u2",
    }


def test_a_deferred_reference_waits_for_the_link_pass_unless_asked() -> None:
    known = index(users=set())
    reference = Reference(("user_id",), USERS, OnMissing.NULL, deferred="user_id")
    assert apply_references({"user_id": "gone"}, [reference], known) == {"user_id": "gone"}
    assert apply_references({"user_id": "gone"}, [reference], known, include_deferred=True) == {
        "user_id": None
    }


def test_an_unloaded_target_fails_loud() -> None:
    with pytest.raises(KeyError):
        apply_references(
            {"user_id": "u1"}, [Reference(("user_id",), USERS, OnMissing.DROP)], KeyIndex()
        )


class _Members(BaseModel):
    member_ids: set[str]


def test_a_list_stored_in_any_order_parses_faithfully_into_a_set() -> None:
    assert parse(_Members, {"member_ids": ["b", "a", "c"]}).member_ids == {"a", "b", "c"}


def test_a_duplicate_a_set_collapses_is_named() -> None:
    with pytest.raises(UnfaithfulParseError, match="member_ids: duplicates dropped by the model"):
        parse(_Members, {"member_ids": ["a", "b", "a"]})


class _Call(BaseModel):
    error_family: str | None = None

    @computed_field  # type: ignore[prop-decorator]  # pydantic’s computed_field over @property trips mypy’s prop-decorator check
    @property
    def status(self) -> str:
        return "ok" if self.error_family is None else "error"


def test_a_stored_value_the_model_now_derives_moves_when_the_derivation_agrees() -> None:
    assert parse(_Call, {"error_family": "timeout", "status": "error"}).status == "error"


def test_a_stored_value_the_derivation_contradicts_is_named() -> None:
    with pytest.raises(UnfaithfulParseError, match="status: value changed by the model"):
        parse(_Call, {"error_family": None, "status": "error"})


class _Day(BaseModel):
    day: date


def test_a_day_stored_as_iso_text_parses_faithfully_into_a_date() -> None:
    assert parse(_Day, {"day": "2026-12-06"}).day == date(2026, 12, 6)


def test_a_day_is_written_back_to_mongo_as_its_iso_text() -> None:
    assert plain({"day": date(2026, 12, 6), "at": datetime(2026, 12, 6, tzinfo=UTC)}) == {
        "day": "2026-12-06",
        "at": datetime(2026, 12, 6, tzinfo=UTC),
    }
