"""apply_schema_rules gives every table its comment, its text keys a CHECK and its foreign keys an index."""

from __future__ import annotations

import pytest
from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    text as sql_text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.schema import SchemaItem

from app.db.postgresql import NAMING_CONVENTION
from app.db.tables.schema_rules import (
    _add_foreign_key_indexes,
    _add_key_checks,
    _constrained_names,
    _covers,
    _is_text,
    _key_columns,
    _usable_for,
    apply_schema_rules,
)
from app.db.timeline_rules import NotRecorded, Records


class _Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    timeline = NotRecorded("a test table")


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


@pytest.fixture(scope="module", autouse=True)
def _rules_applied() -> None:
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


def _plain(name: str, *items: SchemaItem) -> Table:
    return Table(name, MetaData(), *items)


def test_text_means_postgres_text_and_nothing_else() -> None:
    assert _is_text(Text())
    assert _is_text(String().with_variant(Text(), "postgresql"))
    assert not _is_text(String(20))
    assert not _is_text(Integer())


def test_constrained_names_collects_every_check_and_ignores_quoted_words() -> None:
    table = _plain(
        "t",
        Column("a", Text),
        Column("b", Text),
        Column("c", Text),
        Column("d", Text, primary_key=True),
        CheckConstraint("a <> '' AND b <> 'c'", name="first"),
        CheckConstraint("'it''s c' <> a OR d IS NOT NULL", name="second"),
    )
    assert _constrained_names(table) == {"a", "b", "d"}


def test_constrained_names_skips_constraints_that_have_no_expression() -> None:
    table = _plain("t", Column("a", Text, primary_key=True), UniqueConstraint("a"))
    assert _constrained_names(table) == set()


def test_key_columns_unions_primary_and_every_unique_constraint() -> None:
    table = _plain(
        "t",
        Column("a", Text, primary_key=True),
        Column("b", Text),
        Column("c", Text),
        Column("d", Text),
        UniqueConstraint("b"),
        UniqueConstraint("c", "d"),
    )
    assert _key_columns(table) == {"a", "b", "c", "d"}


def test_key_checks_go_only_on_unconstrained_unreferenced_text_keys() -> None:
    meta = MetaData()
    Table("parents", meta, Column("id", Text, primary_key=True))
    table = Table(
        "t",
        meta,
        Column("id", Text, primary_key=True),
        Column("ref", Text, ForeignKey("parents.id"), unique=True),
        Column("shaped", Text, unique=True),
        Column("number", Integer, unique=True),
        Column("loose", Text),
        Column("only_sql", String().with_variant(Text(), "postgresql"), unique=True),
        CheckConstraint("shaped ~ '^a'", name="shaped_shape"),
    )
    _add_key_checks(table)
    assert _check_names(table) == {"shaped_shape", "id_nonblank", "only_sql_nonblank"}
    added = next(c for c in table.constraints if c.name == "id_nonblank")
    assert isinstance(added, CheckConstraint)
    assert str(added.sqltext) == "id <> ''"


def _index(*columns: str, where: str | None = None) -> Index:
    table = _plain("t", *(Column(name, Text) for name in ("a", "b", "c")))
    return Index(
        "ix",
        *(table.c[name] for name in columns),
        postgresql_where=sql_text(where) if where else None,
    )


def test_an_index_with_no_predicate_serves_any_lookup() -> None:
    assert _usable_for(_index("a"), ["a"])


def test_a_partial_index_serves_a_lookup_only_when_its_predicate_is_not_null_on_the_key() -> None:
    assert _usable_for(_index("a", where="a IS NOT NULL"), ["a"])
    assert _usable_for(_index("a", "b", where="(a IS NOT NULL) AND (b IS NOT NULL)"), ["a", "b"])
    assert not _usable_for(_index("a", where="c IS NOT NULL"), ["a"])
    assert not _usable_for(_index("a", where="a IS NOT NULL OR b = 1"), ["a", "b"])
    assert not _usable_for(_index("a", where="a > 1"), ["a"])
    assert not _usable_for(_index("a", where="a IS NOT NULL and b IS NOT NULL"), ["a", "b"])


def test_covers_needs_a_leading_key_column_of_the_primary_key_unique_or_usable_index() -> None:
    table = _plain(
        "t",
        Column("a", Text, primary_key=True),
        Column("b", Text),
        Column("c", Text),
        Column("d", Text),
        Column("e", Text),
        UniqueConstraint("b", "c"),
        Index("ix_d", "d", "e"),
        Index("ix_e", "e", postgresql_where=sql_text("e > 1")),
    )
    assert _covers(table, ["a"])
    assert _covers(table, ["b"])
    assert _covers(table, ["c", "b"])
    assert _covers(table, ["d"])
    assert not _covers(table, ["c"])
    assert not _covers(table, ["e"])
    assert not _covers(table, ["a", "z"])


def test_a_covered_foreign_key_and_an_uncovered_one_are_told_apart() -> None:
    meta = MetaData()
    Table("parents", meta, Column("id", Text, primary_key=True), Column("tag", Text))
    child = Table(
        "kids",
        meta,
        Column("id", Text, primary_key=True),
        Column("parent_id", Text),
        Column("other_id", Text),
        Column("tag", Text),
        ForeignKeyConstraint(["id"], ["parents.id"]),
        ForeignKeyConstraint(["parent_id", "tag"], ["parents.id", "parents.tag"]),
        ForeignKeyConstraint(["other_id"], ["parents.id"]),
    )
    _add_foreign_key_indexes(child)
    assert {str(i.name): [c.name for c in i.columns] for i in child.indexes} == {
        "ix_kids_parent_id_tag": ["parent_id", "tag"],
        "ix_kids_other_id": ["other_id"],
    }


def test_apply_schema_rules_refuses_a_class_mapped_to_something_other_than_a_table() -> None:
    class Base(DeclarativeBase):
        metadata = MetaData()

    parents = Table("p", Base.metadata, Column("id", Text, primary_key=True))
    kids = Table("k", Base.metadata, Column("kid_id", Text, primary_key=True))

    class Joined:
        pass

    Base.registry.map_imperatively(Joined, parents.join(kids, parents.c.id == kids.c.kid_id))
    with pytest.raises(TypeError, match="Joined maps something other than a table"):
        apply_schema_rules(Base, Base.metadata)


def _mapped(**declared: object) -> type[DeclarativeBase]:
    """Return a base holding one table that declares what is given, and nothing else."""
    base = type("Lone", (DeclarativeBase,), {"metadata": MetaData()})
    fields = {
        "__tablename__": "things",
        "__annotations__": {"id": Mapped[str]},
        "id": mapped_column(Text, primary_key=True),
        "__doc__": "A thing.",
        **declared,
    }
    type("Thing", (base,), fields)
    return base


def test_a_table_that_never_says_what_it_tells_the_timeline_does_not_load() -> None:
    silent = _mapped()
    with pytest.raises(TypeError) as refused:
        apply_schema_rules(silent, silent.metadata)
    assert str(refused.value) == (
        "Thing declares no timeline: say what a change to things means to the user with Records or"
        " RecordsWork, or why it is no news with NotRecorded (app/db/timeline_rules.py)"
    )


def test_a_timeline_that_names_a_column_the_table_lacks_does_not_load() -> None:
    wrong = _mapped(timeline=Records("thing", changes=["colour"], owner="id"))
    with pytest.raises(TypeError, match="things.timeline names no such column: colour"):
        apply_schema_rules(wrong, wrong.metadata)
