"""Columns and constraints every table shares.

A closed value set is a text column plus a CHECK listing the Python enum's (or Literal's)
members, so the enum stays the one owner of the set and no native Postgres type has to be
altered when it grows.
"""

from collections.abc import Iterable
from datetime import datetime, time, timedelta
from decimal import Decimal
from enum import Enum, StrEnum
import types
from typing import Literal, TypedDict, TypeVar, Union, Unpack, cast, get_args, get_origin, override

from pgvector.sqlalchemy import HALFVEC, Vector
from pydantic import BaseModel
from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Interval,
    Numeric,
    Text,
    Time,
    TypeDecorator,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, MappedColumn, mapped_column as untyped_mapped_column
from sqlalchemy.schema import FetchedValue, SchemaItem
from sqlalchemy.sql.elements import ColumnElement, TextClause
from sqlalchemy.sql.operators import OperatorType
from sqlalchemy.types import TypeEngine

from app.db.typed_sql import typed_sql
from app.models.field_types import CURRENCY_SHAPE, EMAIL_SHAPE, MEDIA_TYPE_SHAPE
from shared.py.ids import OBJECT_ID_PATTERN

#: The conversation key every table naming a conversation references.
CONVERSATION_ID = "conversations.conversation_id"
TODOS_ID = "todos.id"
FILES_FILE_ID = "files.file_id"

#: The users table's key, which every user-owned row references.
USERS_ID = "users.id"
INTEGRATIONS_ID = "integrations.integration_id"
OWNER = "user_id"


E = TypeVar("E", bound=StrEnum)
T = TypeVar("T")


class EnumText(TypeDecorator[E]):
    """A text column that loads as its enum, so a row's attribute is the type its Mapped claims."""

    impl = Text
    cache_ok = True

    def __init__(self, enum: type[E]) -> None:
        super().__init__()
        self.enum = enum

    @override
    def process_bind_param(self, value: E | str | None, dialect: Dialect) -> str | None:
        return None if value is None else self.enum(value).value

    @override
    def process_result_value(self, value: str | None, dialect: Dialect) -> E | None:
        return None if value is None else self.enum(value)


class AwareDateTime(TypeDecorator[datetime]):
    """A timestamptz column whose bind refuses a naive datetime, which Postgres would read in the session's zone."""

    impl = DateTime(timezone=True)
    cache_ok = True

    @override
    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and value.utcoffset() is None:
            raise ValueError(f"naive datetime {value.isoformat()} bound to a timestamptz column")
        return value

    @override
    def coerce_compared_value(
        self, op: OperatorType | None, value: object
    ) -> TypeEngine[datetime] | TypeEngine[timedelta]:
        """Bind a timedelta added to the column as an interval; anything else is a time like the column."""
        return Interval() if isinstance(value, timedelta) else self


class WallClock(TypeDecorator[time]):
    """A clock time as a person reads it; its zone is another column, so a time that brings its own is refused."""

    impl = Time
    cache_ok = True

    @override
    def process_bind_param(self, value: time | None, dialect: Dialect) -> time | None:
        if value is not None and value.tzinfo is not None:
            raise ValueError(f"zoned time {value.isoformat()} bound to a wall clock column")
        return value


def exact_usd(amount: float) -> Decimal:
    """Return amount as the short decimal it means: a float bound as it is stores its whole binary expansion."""
    return Decimal(str(amount))


class UsdAmount(TypeDecorator[float]):
    """A numeric column of dollars, written exactly and read back as a float."""

    impl = Numeric(asdecimal=False)
    cache_ok = True

    @override
    def process_bind_param(self, value: float | None, dialect: Dialect) -> Decimal | None:
        return None if value is None else exact_usd(value)


class ColumnOptions(TypedDict, total=False):
    """The keyword arguments a table passes to mapped_column."""

    name: str
    nullable: bool
    primary_key: bool
    unique: bool
    index: bool
    default: object
    server_default: str | TextClause | ColumnElement[object] | FetchedValue
    comment: str
    info: dict[str, object]


def mapped_column(
    kind: type[TypeEngine[T]] | TypeEngine[T],
    *args: SchemaItem,
    **options: Unpack[ColumnOptions],
) -> MappedColumn[T]:
    """Declare a column whose Python type is its SQL type's; SQLAlchemy's own returns Any."""
    return cast(MappedColumn[T], untyped_mapped_column(kind, *args, **options))


def jsonb() -> TypeEngine[T]:
    """Return a jsonb type that loads as the shape its column's Mapped declares."""
    return cast(TypeEngine[T], postgresql.JSONB())


def array_of(element: type[TypeEngine[T]] | TypeEngine[T]) -> TypeEngine[list[T]]:
    """Return an array type; the driver loads one as a list."""
    return cast(TypeEngine[list[T]], postgresql.ARRAY(element))  # ty: ignore[disjoint-cast]  # SQLAlchemy types it a Sequence; the driver returns a list


def vector() -> TypeEngine[list[float]]:
    """Return a pgvector type of any dimension."""
    return cast(TypeEngine[list[float]], Vector())


def half_vector() -> TypeEngine[list[float]]:
    """Return a half-precision pgvector type of any dimension."""
    return cast(TypeEngine[list[float]], HALFVEC())


class OnDelete(StrEnum):
    """What deleting a parent does to a row that references it."""

    CASCADE = "CASCADE"
    SET_NULL = "SET NULL"
    NO_ACTION = "NO ACTION"


def members(enum: type[Enum]) -> list[str]:
    """Return a str-valued enum's values: the members a CHECK admits."""
    return [str(member.value) for member in enum]


def literal_members(model: type[BaseModel], field: str) -> list[str]:
    """Return the values of a model field annotated with a Literal (optionally | None)."""
    annotation = model.model_fields[field].annotation
    if get_origin(annotation) in (Union, types.UnionType):
        annotation = next(arg for arg in get_args(annotation) if arg is not type(None))
    if get_origin(annotation) is not Literal:
        raise TypeError(f"{model.__name__}.{field} is not a Literal")
    return [str(getattr(value, "value", value)) for value in get_args(annotation)]


_PREPARER = postgresql.dialect().identifier_preparer


def _identifier(column: str) -> str:
    """Quote a column name only where Postgres needs it, as a reserved word like end does."""
    return _PREPARER.quote(column)


def _sql_list(values: Iterable[str]) -> str:
    return ", ".join("'" + value.replace("'", "''") + "'" for value in sorted(set(values)))


def one_of(column: str, values: Iterable[str], *, open_when: str | None = None) -> CheckConstraint:
    """CHECK that column holds one of values; NULL passes, so nullability stays the column's rule.

    open_when is the SQL condition under which the row holds another system's vocabulary instead.
    """
    closed = f"{_identifier(column)} IN ({_sql_list(values)})"
    return CheckConstraint(closed if open_when is None else f"{open_when} OR {closed}", name=column)


def each_one_of(column: str, values: Iterable[str]) -> CheckConstraint:
    """CHECK that every element of a text[] column is one of values."""
    return CheckConstraint(
        f"{_identifier(column)} <@ ARRAY[{_sql_list(values)}]::text[]", name=column
    )


def canonical_email(column: str) -> CheckConstraint:
    """CHECK that column holds an address in the one form the app stores and compares."""
    name = _identifier(column)
    return CheckConstraint(f"{name} = lower({name}) AND {name} ~ '{EMAIL_SHAPE}'", name=column)


def iso_currency(column: str = "currency") -> CheckConstraint:
    """CHECK that column holds an ISO 4217 currency code."""
    return CheckConstraint(f"{_identifier(column)} ~ '{CURRENCY_SHAPE}'", name=f"{column}_iso_4217")


def media_type(column: str) -> CheckConstraint:
    """CHECK that column holds a media type in the one form uploads store (validate_content_type)."""
    return CheckConstraint(
        f"{_identifier(column)} ~ '{MEDIA_TYPE_SHAPE}'", name=f"{column}_media_type"
    )


def not_blank(column: str) -> CheckConstraint:
    """CHECK that a nullable text column never holds "": absent is NULL, never both."""
    return CheckConstraint(f"{_identifier(column)} <> ''", name=f"{column}_nonblank")


def object_id(column: str = "id") -> CheckConstraint:
    """CHECK that column holds an ObjectId-format id."""
    return CheckConstraint(
        f"{_identifier(column)} ~ '{OBJECT_ID_PATTERN.pattern}'", name=f"{column}_object_id"
    )


def owner_key(key: str = "id") -> UniqueConstraint:
    """Declare the (key, user_id) pair an owned reference points at."""
    return UniqueConstraint(key, OWNER)


def owned_reference(
    column: str,
    parent: str,
    on_delete: OnDelete,
    *,
    parent_key: str = "id",
    use_alter: bool = False,
) -> ForeignKeyConstraint:
    """Point at parent through (column, user_id), so a row only names a parent of its own user.

    SET NULL clears only column, so the row keeps its user_id.
    """
    action = (
        f"{OnDelete.SET_NULL} ({column})" if on_delete is OnDelete.SET_NULL else on_delete.value
    )
    return ForeignKeyConstraint(
        [column, OWNER],
        [f"{parent}.{parent_key}", f"{parent}.{OWNER}"],
        ondelete=action,
        use_alter=use_alter,
    )


def only_of_kind(
    kind: StrEnum, *, key: str, parent: str
) -> tuple[MappedColumn[str], ForeignKeyConstraint]:
    """Hold a side table to the parent rows of one kind: a constant kind column, and the key matching it."""
    column: MappedColumn[str] = mapped_column(
        Text, Computed(f"'{kind.value}'", persisted=True), nullable=False
    )
    return column, ForeignKeyConstraint(
        [key, "kind"], [f"{parent}.id", f"{parent}.kind"], ondelete="CASCADE"
    )


def user_id_column() -> MappedColumn[str]:
    """Return the owning user's column: deleting the user deletes the row."""
    return mapped_column(Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False)


def system_owned_user_id_column() -> Mapped[str | None]:
    """Return the owner column of a table whose NULL owner means GAIA's own (system) rows."""
    return mapped_column(
        Text,
        ForeignKey(USERS_ID, ondelete="CASCADE"),
        comment="The owning user; NULL for a row GAIA itself owns",
    )


def created_at_column() -> MappedColumn[datetime]:
    """Return the creation column: the inserting statement's now() unless the row brings its own."""
    return mapped_column(AwareDateTime(), nullable=False, server_default=typed_sql(func.now()))


def updated_at_column() -> MappedColumn[datetime]:
    """Return the last-write column the touch_updated_at trigger keeps on every UPDATE."""
    return mapped_column(AwareDateTime(), nullable=False, server_default=typed_sql(func.now()))
