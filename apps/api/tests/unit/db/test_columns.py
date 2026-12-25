"""The column factories and CHECK builders every table builds its shared columns from."""

from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from enum import Enum, StrEnum
from typing import Literal, TypeVar, cast

from pgvector.sqlalchemy import HALFVEC, Vector
from pydantic import BaseModel
import pytest
from sqlalchemy import (
    CheckConstraint,
    Column,
    Computed,
    DateTime,
    DefaultClause,
    MetaData,
    Table,
    Text,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import asyncpg
from sqlalchemy.orm import MappedColumn
from sqlalchemy.sql import ClauseElement

from app.db.tables.columns import (
    USERS_ID,
    AwareDateTime,
    EnumText,
    OnDelete,
    UsdAmount,
    array_of,
    canonical_email,
    created_at_column,
    each_one_of,
    half_vector,
    iso_currency,
    jsonb,
    literal_members,
    media_type,
    members,
    not_blank,
    object_id,
    one_of,
    only_of_kind,
    owned_reference,
    owner_key,
    system_owned_user_id_column,
    updated_at_column,
    user_id_column,
    vector,
)
from app.models.field_types import CURRENCY_SHAPE, EMAIL_SHAPE, MEDIA_TYPE_SHAPE
from shared.py.ids import OBJECT_ID_PATTERN

DIALECT = postgresql.dialect()


class Colour(StrEnum):
    RED = "red"
    BLUE = "blue"


class Painted(BaseModel):
    colour: Literal["red", "blue"]
    maybe: Literal[Colour.RED] | None = None
    plain: str = ""


def _sql(check: CheckConstraint) -> str:
    return str(check.sqltext)


T = TypeVar("T")


def _column(factory: MappedColumn[T]) -> Column[T]:
    return factory.column


def test_an_enums_members_are_its_values() -> None:
    assert members(Colour) == ["red", "blue"]


def test_a_literal_fields_values_are_read_through_an_optional_and_an_enum() -> None:
    assert literal_members(Painted, "colour") == ["red", "blue"]
    assert literal_members(Painted, "maybe") == ["red"]


def test_a_literal_of_plain_enum_members_reads_their_values() -> None:
    class Hue(Enum):
        GREEN = "green"

    class Tinted(BaseModel):
        hue: Literal[Hue.GREEN]

    assert literal_members(Tinted, "hue") == ["green"]


def test_a_field_that_is_not_a_literal_is_refused_by_name() -> None:
    with pytest.raises(TypeError, match=r"^Painted\.plain is not a Literal$"):
        literal_members(Painted, "plain")


def test_one_of_lists_each_value_once_sorted_and_quoted() -> None:
    check = one_of("status", ["b", "a", "b", "it's"])

    assert _sql(check) == "status IN ('a', 'b', 'it''s')"
    assert check.name == "status"


def test_one_of_quotes_a_reserved_column_and_opens_under_a_condition() -> None:
    check = one_of("end", ["x"], open_when="kind = 'other'")

    assert _sql(check) == "kind = 'other' OR \"end\" IN ('x')"


def test_each_one_of_holds_every_array_element_to_the_set() -> None:
    check = each_one_of("tags", ["b", "a"])

    assert _sql(check) == "tags <@ ARRAY['a', 'b']::text[]"
    assert check.name == "tags"


def test_the_shape_checks_name_their_column_and_rule() -> None:
    cases = [
        (canonical_email("email"), f"email = lower(email) AND email ~ '{EMAIL_SHAPE}'", "email"),
        (iso_currency(), f"currency ~ '{CURRENCY_SHAPE}'", "currency_iso_4217"),
        (media_type("mime"), f"mime ~ '{MEDIA_TYPE_SHAPE}'", "mime_media_type"),
        (not_blank("title"), "title <> ''", "title_nonblank"),
        (object_id(), f"id ~ '{OBJECT_ID_PATTERN.pattern}'", "id_object_id"),
    ]

    assert [(_sql(check), check.name) for check, _, _ in cases] == [
        (sql, name) for _, sql, name in cases
    ]


def test_owner_key_pairs_the_key_with_the_owner() -> None:
    key = owner_key()
    Table("t", MetaData(), Column("id", Text), Column("user_id", Text), key)

    assert [column.name for column in key.columns] == ["id", "user_id"]


@pytest.mark.parametrize(
    ("on_delete", "action"),
    [(OnDelete.SET_NULL, "SET NULL (todo_id)"), (OnDelete.CASCADE, "CASCADE")],
)
def test_an_owned_reference_points_at_the_parents_key_and_owner(
    on_delete: OnDelete, action: str
) -> None:
    key = owned_reference("todo_id", "todos", on_delete, parent_key="ref", use_alter=True)

    assert [element.target_fullname for element in key.elements] == ["todos.ref", "todos.user_id"]
    assert key.column_keys == ["todo_id", "user_id"]
    assert (key.ondelete, key.use_alter) == (action, True)


def test_an_owned_reference_defaults_to_the_parents_id_inline() -> None:
    key = owned_reference("todo_id", "todos", OnDelete.NO_ACTION)

    assert [element.target_fullname for element in key.elements] == ["todos.id", "todos.user_id"]
    assert (key.ondelete, key.use_alter) == ("NO ACTION", False)


def test_a_side_table_holds_only_rows_of_the_kind_it_is_for() -> None:
    kind, key = only_of_kind(Colour.RED, key="trigger_id", parent="triggers")
    column = _column(kind)

    assert isinstance(column.server_default, Computed)
    assert (str(column.server_default.sqltext), column.server_default.persisted) == ("'red'", True)
    assert (column.nullable, isinstance(column.type, Text)) == (False, True)
    assert key.column_keys == ["trigger_id", "kind"]
    assert [element.target_fullname for element in key.elements] == ["triggers.id", "triggers.kind"]
    assert key.ondelete == "CASCADE"


def test_a_users_row_owns_its_rows_and_takes_them_when_it_goes() -> None:
    column = _column(user_id_column())
    (key,) = column.foreign_keys

    assert column.nullable is False
    assert isinstance(column.type, Text)
    assert (key.target_fullname, key.ondelete) == (USERS_ID, "CASCADE")


def test_a_system_owned_owner_may_be_null_and_goes_with_its_user() -> None:
    column = _column(cast(MappedColumn[str | None], system_owned_user_id_column()))
    (key,) = column.foreign_keys

    assert column.nullable is True
    assert isinstance(column.type, Text)
    assert (key.target_fullname, key.ondelete) == (USERS_ID, "CASCADE")
    assert column.comment == "The owning user; NULL for a row GAIA itself owns"


@pytest.mark.parametrize("factory", [created_at_column, updated_at_column])
def test_a_timestamp_column_is_zoned_required_and_stamped_by_the_database(
    factory: Callable[[], MappedColumn[datetime]],
) -> None:
    column = _column(factory())

    assert column.nullable is False
    assert isinstance(column.type, AwareDateTime)
    assert isinstance(column.type.impl, DateTime) and column.type.impl.timezone is True
    assert isinstance(column.server_default, DefaultClause)
    assert isinstance(column.server_default.arg, ClauseElement)
    assert str(column.server_default.arg.compile(dialect=DIALECT)) == "now()"


def test_a_duration_added_to_a_timestamp_binds_as_an_interval() -> None:
    """Regression: the nightly memory sweep bound its TTL as a timestamp and crashed."""
    later = Column("created_at", AwareDateTime()) + timedelta(days=14)
    bound = later.compile(dialect=asyncpg.dialect())

    assert str(bound) == "created_at + $1::INTERVAL"
    assert isinstance(later.type, AwareDateTime)


def test_a_naive_datetime_compared_with_a_timestamp_is_still_refused() -> None:
    compared = Column("created_at", AwareDateTime()) < datetime(2026, 12, 24)
    bind = compared.right.type.dialect_impl(DIALECT).bind_processor(DIALECT)

    assert bind is not None
    with pytest.raises(ValueError, match="naive datetime"):
        bind(datetime(2026, 12, 24))


def test_an_enum_text_column_stores_the_value_and_loads_the_member() -> None:
    column = EnumText(Colour)

    assert column.process_bind_param("red", DIALECT) == "red"
    assert column.process_bind_param(Colour.BLUE, DIALECT) == "blue"
    assert column.process_result_value("blue", DIALECT) is Colour.BLUE
    assert column.process_bind_param(None, DIALECT) is None
    assert column.process_result_value(None, DIALECT) is None


def test_an_enum_text_column_refuses_a_value_outside_its_enum() -> None:
    with pytest.raises(ValueError, match="green"):
        EnumText(Colour).process_bind_param("green", DIALECT)


def test_the_column_type_factories_build_their_postgres_types() -> None:
    array = array_of(Text)

    assert isinstance(jsonb(), postgresql.JSONB)
    assert isinstance(array, postgresql.ARRAY) and isinstance(array.item_type, Text)
    assert isinstance(vector(), Vector)
    assert isinstance(half_vector(), HALFVEC)


@pytest.mark.regression
@pytest.mark.parametrize(
    ("amount", "stored"),
    [
        (0.0058717, "0.0058717"),
        (1.2642e-05, "0.000012642"),
        (0.0, "0.0"),
    ],
)
def test_a_cost_is_written_as_the_decimal_it_means(amount: float, stored: str) -> None:
    """Bound as a float, 0.0058717 was stored with its whole binary expansion, 0.0058716999999999996626."""
    bound = UsdAmount().process_bind_param(amount, postgresql.dialect())

    assert bound == Decimal(stored)


def test_a_cost_nobody_knows_stays_null() -> None:
    assert UsdAmount().process_bind_param(None, postgresql.dialect()) is None
