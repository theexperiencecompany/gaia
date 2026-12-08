"""apply_schema_rules gives every table its comment, its text keys a CHECK and its foreign keys an index."""

from __future__ import annotations

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    MetaData,
    Table,
    Text,
    text as sql_text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.db.postgresql import NAMING_CONVENTION
from app.db.tables.schema_rules import apply_schema_rules


class _Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class _Owner(_Base):
    """The rows a child belongs to."""

    __tablename__ = "owners"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (CheckConstraint("id <> 'x'", name="id_not_x"),)


class _Child(_Base):
    """A child, reached from its owner by an owned key."""

    __tablename__ = "children"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    checked: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    owner_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    sibling_id: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("checked ~ '^[a-z]+$'", name="checked_shape"),
        ForeignKeyConstraint(["owner_id", "user_id"], ["owners.id", "owners.user_id"]),
        ForeignKeyConstraint(["sibling_id", "user_id"], ["owners.id", "owners.user_id"]),
        Index(
            "ix_children_sibling",
            "sibling_id",
            "user_id",
            postgresql_where=sql_text("sibling_id IS NOT NULL"),
        ),
    )


apply_schema_rules(_Base, _Base.metadata)


def _table(name: str) -> Table:
    return _Base.metadata.tables[name]


def _check_names(table: Table) -> set[str]:
    return {str(c.name) for c in table.constraints if isinstance(c, CheckConstraint)}


def test_a_table_is_described_by_its_class_docstring() -> None:
    assert _table("owners").comment == "The rows a child belongs to."
    assert _table("children").comment == "A child, reached from its owner by an owned key."


def test_a_text_key_with_no_check_refuses_the_empty_string() -> None:
    assert "children_code_nonblank_check" in _check_names(_table("children"))
    assert "children_id_nonblank_check" in _check_names(_table("children"))


def test_a_key_some_check_already_covers_gets_no_second_one() -> None:
    assert "children_checked_nonblank_check" not in _check_names(_table("children"))
    assert "owners_id_nonblank_check" not in _check_names(_table("owners"))


def test_a_foreign_key_nothing_leads_with_gets_an_index_on_its_columns() -> None:
    indexes = {str(i.name): [c.name for c in i.columns] for i in _table("children").indexes}
    assert indexes["ix_children_owner_id_user_id"] == ["owner_id", "user_id"]


def test_a_foreign_key_an_index_already_serves_gets_no_second_one() -> None:
    names = {str(i.name) for i in _table("children").indexes}
    assert "ix_children_sibling_id_user_id" not in names
