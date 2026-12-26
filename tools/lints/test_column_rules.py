"""Unit tests for the dead-columns, repository-mapping and dead-model-fields lints.

Each test plants a small app tree in a temp dir and runs one rule over it: a planted violation
fails and the matching clean case passes.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dead_columns
import dead_model_fields
import repository_mapping

_TABLE = (
    "from sqlalchemy import Text\n"
    "from sqlalchemy.orm import Mapped, mapped_column\n"
    "class NoteRow(Base):\n"
    "    __tablename__ = 'notes'\n"
    "    id: Mapped[str] = mapped_column(Text, primary_key=True)\n"
    "    title: Mapped[str] = mapped_column(Text)\n"
    "{extra}"
)
_USES_TITLE = "def f(row, make):\n    make(id=row.id, title=row.title)\n"


def _write(base: Path, rel: str, src: str) -> Path:
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(src, encoding="utf-8")
    return path


def _table(base: Path, extra: str = "") -> Path:
    return _write(base, "api/app/db/tables/notes.py", _TABLE.format(extra=extra))


def _openapi(base: Path, **response_properties: list[str]) -> None:
    schemas: dict[str, dict[str, dict[str, dict[str, object]]]] = {
        name: {"properties": {prop: {} for prop in props}}
        for name, props in response_properties.items()
    }
    spec = {
        "paths": {
            f"/{name}": {
                "get": {
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": f"#/components/schemas/{name}"}
                                }
                            }
                        }
                    }
                }
            }
            for name in schemas
        },
        "components": {"schemas": schemas},
    }
    _write(base, "api/openapi.json", json.dumps(spec))


def _details(violations: list) -> list[str]:
    return [v.detail for v in violations]


# --------------------------------------------------------------------------- #
# dead-columns
# --------------------------------------------------------------------------- #


def test_a_column_nothing_reads_is_flagged(tmp_path: Path) -> None:
    table = _table(tmp_path, "    pinned: Mapped[bool] = mapped_column(Text)\n")
    _write(
        tmp_path, "api/app/services/notes.py", _USES_TITLE + "def g(make):\n    make(pinned=1)\n"
    )
    assert _details(dead_columns.check([table])) == ["NoteRow.pinned is never read in app/"]


def test_a_column_nothing_writes_is_flagged(tmp_path: Path) -> None:
    table = _table(tmp_path, "    pinned: Mapped[bool] = mapped_column(Text)\n")
    _write(
        tmp_path, "api/app/services/notes.py", _USES_TITLE + "def g(row):\n    return row.pinned\n"
    )
    assert _details(dead_columns.check([table])) == ["NoteRow.pinned is never written in app/"]


@pytest.mark.parametrize(
    ("dumped", "picked", "missing"),
    [
        ("draft: Draft", "exclude_none=True", []),
        ("draft: Draft", "include={title_only}", ["NoteRow.pinned is never written in app/"]),
        ("draft", "", ["NoteRow.pinned is never written in app/"]),
    ],
)
def test_a_column_a_dumped_parameter_carries_is_written(
    tmp_path: Path, dumped: str, picked: str, missing: list[str]
) -> None:
    table = _table(tmp_path, "    pinned: Mapped[bool] = mapped_column(Text)\n")
    _write(
        tmp_path,
        "api/app/models/drafts.py",
        "from pydantic import BaseModel\nclass Draft(BaseModel):\n    pinned: bool\n",
    )
    _write(
        tmp_path,
        "api/app/services/notes.py",
        _USES_TITLE
        + f"def g({dumped}):\n    return Note(**draft.model_dump({picked}))\n"
        + "def h(row):\n    return row.pinned\n",
    )
    assert _details(dead_columns.check([table])) == missing


def test_a_column_that_is_read_and_written_is_clean(tmp_path: Path) -> None:
    table = _table(tmp_path, "    pinned: Mapped[bool] = mapped_column(Text)\n")
    _write(
        tmp_path,
        "api/app/services/notes.py",
        _USES_TITLE + "def g(row, make):\n    make(pinned=row.pinned)\n",
    )
    assert dead_columns.check([table]) == []


def test_a_database_defaulted_column_needs_only_a_reader(tmp_path: Path) -> None:
    table = _table(tmp_path, "    pinned: Mapped[bool] = mapped_column(Text, server_default='x')\n")
    _write(
        tmp_path, "api/app/services/notes.py", _USES_TITLE + "def g(row):\n    return row.pinned\n"
    )
    assert dead_columns.check([table]) == []


def test_a_recorded_fact_needs_a_writer_but_no_reader(tmp_path: Path) -> None:
    recorded = (
        "    pinned: Mapped[bool] = mapped_column(Text, **recorded_fact(Reader.OPERATOR_QUERIES))\n"
    )
    written, unwritten = tmp_path / "written", tmp_path / "unwritten"
    writes = _USES_TITLE + "def g(make):\n    make(pinned=1)\n"
    _write(written, "api/app/services/notes.py", writes)
    _write(unwritten, "api/app/services/notes.py", _USES_TITLE)
    assert dead_columns.check([_table(written, recorded)]) == []
    assert _details(dead_columns.check([_table(unwritten, recorded)])) == [
        "NoteRow.pinned is never written in app/"
    ]


def test_a_column_the_self_host_cli_owns_needs_no_app_reader_or_writer(tmp_path: Path) -> None:
    owned = "    pinned: Mapped[bool] = mapped_column(Text, **cli_owned('Pinned'))\n"
    plain = "    pinned: Mapped[bool] = mapped_column(Text)\n"
    declared, undeclared = tmp_path / "declared", tmp_path / "undeclared"
    _write(declared, "api/app/services/notes.py", _USES_TITLE)
    _write(undeclared, "api/app/services/notes.py", _USES_TITLE)
    assert dead_columns.check([_table(declared, owned)]) == []
    assert _details(dead_columns.check([_table(undeclared, plain)])) == [
        "NoteRow.pinned is never read or written in app/"
    ]


def test_a_generated_column_needs_a_reader_unless_its_tables_foreign_key_holds_it(
    tmp_path: Path,
) -> None:
    held, loose = tmp_path / "held", tmp_path / "loose"
    _write(held, "api/app/services/notes.py", _USES_TITLE)
    _write(loose, "api/app/services/notes.py", _USES_TITLE)
    generated = "    level: Mapped[int] = mapped_column(Integer, Computed('0', persisted=True))\n"
    key = "    __table_args__ = (ForeignKeyConstraint(['parent_id', 'level'], ['a.id', 'a.level']),)\n"

    assert dead_columns.check([_table(held, generated + key)]) == []
    assert _details(dead_columns.check([_table(loose, generated)])) == [
        "NoteRow.level is never read in app/"
    ]


def test_a_column_the_next_release_drops_is_clean_only_once_nothing_uses_it(tmp_path: Path) -> None:
    leaving = "    pinned: Mapped[bool] = mapped_column(Text, **leaving())\n"
    unused, used = tmp_path / "unused", tmp_path / "used"
    _write(unused, "api/app/services/notes.py", _USES_TITLE)
    _write(used, "api/app/services/notes.py", _USES_TITLE + "def g(row):\n    return row.pinned\n")
    assert dead_columns.check([_table(unused, leaving)]) == []
    assert _details(dead_columns.check([_table(used, leaving)])) == [
        "NoteRow.pinned is leaving() but app/ still uses it"
    ]


def test_a_column_a_response_schema_carries_is_read_by_the_client(tmp_path: Path) -> None:
    table = _table(tmp_path, "    pinned: Mapped[bool] = mapped_column(Text)\n")
    _write(
        tmp_path, "api/app/services/notes.py", _USES_TITLE + "def g(make):\n    make(pinned=1)\n"
    )
    _openapi(tmp_path, NoteResponse=["pinned"])
    assert dead_columns.check([table]) == []


@pytest.mark.parametrize(
    "insert",
    [
        "INSERT INTO notes (id, title, logged) VALUES (1, 2, 3)",
        "INSERT INTO public.notes (id, title, logged) VALUES (1, 2, 3)",
    ],
)
def test_a_column_a_trigger_inserts_counts_as_written(tmp_path: Path, insert: str) -> None:
    table = _table(tmp_path, "    logged: Mapped[str] = mapped_column(Text)\n")
    _write(tmp_path, "api/app/db/tables/triggers.py", f"FN = {insert!r}\n")
    _write(
        tmp_path, "api/app/services/notes.py", _USES_TITLE + "def g(row):\n    return row.logged\n"
    )
    assert dead_columns.check([table]) == []


def test_a_prefix_family_spelled_from_a_model_field_is_reached(tmp_path: Path) -> None:
    table = _table(tmp_path, "    snapshot_mime: Mapped[str] = mapped_column(Text)\n")
    _write(
        tmp_path,
        "api/app/models/snap.py",
        "from pydantic import BaseModel\nclass Snap(BaseModel):\n    mime: str\n",
    )
    _write(
        tmp_path,
        "api/app/services/notes.py",
        _USES_TITLE + "COLUMNS = {f: f'snapshot_{f}' for f in Snap.model_fields}\n",
    )
    assert dead_columns.check([table]) == []


# --------------------------------------------------------------------------- #
# repository-mapping
# --------------------------------------------------------------------------- #

_REPOSITORY = (
    "from app.db.tables.notes import NoteRow\n"
    "from app.models.note_models import NoteDocument\n"
    "class NotesRepository(PostgresRepository):\n"
    "    table = NoteRow\n"
    "    document_model = NoteDocument\n"
    "{extra}"
)
_MODEL = (
    "from pydantic import BaseModel\n"
    "class NoteDocument(BaseModel):\n"
    "    id: str\n"
    "    title: str\n"
    "{extra}"
)


def _mapped_tree(
    base: Path, *, columns: str = "", fields: str = "", repository: str = ""
) -> tuple[Path, Path]:
    table = _table(base, columns)
    model = _write(base, "api/app/models/note_models.py", _MODEL.format(extra=fields))
    _write(base, "api/app/db/repositories/notes.py", _REPOSITORY.format(extra=repository))
    return table, model


def test_a_document_field_with_no_column_is_flagged(tmp_path: Path) -> None:
    _, model = _mapped_tree(tmp_path, fields="    color: str\n")
    assert _details(repository_mapping.check([model])) == [
        "NoteDocument.color has no column in NoteRow"
    ]


def test_a_column_with_no_field_is_flagged(tmp_path: Path) -> None:
    table, _ = _mapped_tree(tmp_path, columns="    color: Mapped[str] = mapped_column(Text)\n")
    assert _details(repository_mapping.check([table])) == [
        "NoteRow.color has no field on NoteDocument"
    ]


def test_a_column_the_next_release_drops_needs_no_field(tmp_path: Path) -> None:
    table, _ = _mapped_tree(
        tmp_path, columns="    color: Mapped[str] = mapped_column(Text, **leaving())\n"
    )
    assert repository_mapping.check([table]) == []


def test_matching_fields_and_columns_are_clean(tmp_path: Path) -> None:
    table, model = _mapped_tree(
        tmp_path,
        columns="    color: Mapped[str] = mapped_column(Text)\n",
        fields="    color: str\n",
    )
    assert repository_mapping.check([table, model]) == []


def test_a_column_named_by_keyword_backs_the_field_of_that_name(tmp_path: Path) -> None:
    table, model = _mapped_tree(
        tmp_path,
        columns="    text_: Mapped[str] = mapped_column(Text, name='text')\n",
        fields="    text: str\n",
    )
    assert repository_mapping.check([table, model]) == []


def test_a_composed_field_needs_no_column_of_its_own(tmp_path: Path) -> None:
    table, model = _mapped_tree(
        tmp_path,
        columns="    target_id: Mapped[str] = mapped_column(Text)\n",
        fields="    target: str\n",
        repository="    composed_fields = frozenset({'target'})\n    COLUMN = 'target_id'\n",
    )
    assert repository_mapping.check([table, model]) == []


def test_a_generated_column_may_back_a_field_and_updated_at_needs_none(tmp_path: Path) -> None:
    table, model = _mapped_tree(
        tmp_path,
        columns=(
            "    slug: Mapped[str] = mapped_column(Text, Computed('lower(title)'))\n"
            "    updated_at: Mapped[str] = updated_at_column()\n"
        ),
        fields="    slug: str\n",
    )
    assert repository_mapping.check([table, model]) == []


def test_a_column_the_repository_names_without_a_field_is_its_own_to_manage(
    tmp_path: Path,
) -> None:
    table, _ = _mapped_tree(
        tmp_path,
        columns="    lease: Mapped[str] = mapped_column(Text)\n",
        repository="    def claim(self):\n        return NoteRow.lease\n",
    )
    assert repository_mapping.check([table]) == []


# --------------------------------------------------------------------------- #
# dead-model-fields
# --------------------------------------------------------------------------- #

_PLAIN_MODEL = "from pydantic import BaseModel\nclass Card(BaseModel):\n    title: str\n"


def _model(base: Path, src: str = _PLAIN_MODEL) -> Path:
    return _write(base, "api/app/models/card_models.py", src)


def test_a_field_nothing_reads_is_flagged(tmp_path: Path) -> None:
    model = _model(tmp_path)
    _write(tmp_path, "api/app/services/cards.py", "def f(make):\n    make(title='x')\n")
    assert _details(dead_model_fields.check([model])) == [
        "Card.title is never read outside card_models.py"
    ]


def test_a_field_only_its_own_module_reads_is_flagged(tmp_path: Path) -> None:
    model = _model(tmp_path, _PLAIN_MODEL + "def shout(card):\n    return card.title\n")
    assert _details(dead_model_fields.check([model])) == [
        "Card.title is never read outside card_models.py"
    ]


def test_a_field_spelling_a_recorded_fact_column_is_clean(tmp_path: Path) -> None:
    model = _model(tmp_path)
    _write(
        tmp_path,
        "api/app/db/tables/notes.py",
        _TABLE.replace(
            "title: Mapped[str] = mapped_column(Text)",
            "title: Mapped[str] = mapped_column(Text, **recorded_fact(Reader.OPERATOR_QUERIES))",
        ).format(extra=""),
    )
    assert dead_model_fields.check([model]) == []


def test_a_field_a_model_method_reads_through_self_is_clean(tmp_path: Path) -> None:
    model = _model(tmp_path, _PLAIN_MODEL + "    def shout(self):\n        return self.title\n")
    assert dead_model_fields.check([model]) == []


def test_a_field_a_dumped_model_splatted_into_a_model_class_is_clean(tmp_path: Path) -> None:
    model = _model(tmp_path)
    _write(
        tmp_path,
        "api/app/services/cards.py",
        "def f(stored):\n    return Card(**stored.model_dump())\n",
    )
    assert dead_model_fields.check([model]) == []


def test_a_field_a_match_pattern_reads_is_clean(tmp_path: Path) -> None:
    model = _model(tmp_path)
    _write(
        tmp_path,
        "api/app/services/cards.py",
        "def f(card):\n    match card:\n        case Card(title=t):\n            return t\n",
    )
    assert dead_model_fields.check([model]) == []


def test_a_field_another_module_reads_is_clean(tmp_path: Path) -> None:
    model = _model(tmp_path)
    _write(tmp_path, "api/app/services/cards.py", "def f(card):\n    return card.title\n")
    assert dead_model_fields.check([model]) == []


def test_a_field_of_a_response_schema_is_read_by_the_client(tmp_path: Path) -> None:
    model = _model(tmp_path)
    _openapi(tmp_path, Card=["title"])
    assert dead_model_fields.check([model]) == []


def test_a_field_a_subclass_response_serves_is_read_by_the_client(tmp_path: Path) -> None:
    model = _model(tmp_path, _PLAIN_MODEL + "class CardResponse(Card):\n    extra: int = 0\n")
    _write(tmp_path, "api/app/services/cards.py", "def f(card):\n    return card.extra\n")
    _openapi(tmp_path, CardResponse=["title", "extra"])
    assert dead_model_fields.check([model]) == []


def test_a_field_of_a_request_only_schema_is_not_served(tmp_path: Path) -> None:
    model = _model(tmp_path)
    _openapi(tmp_path, Other=["title"])
    assert _details(dead_model_fields.check([model])) == [
        "Card.title is never read outside card_models.py"
    ]


def test_a_wire_model_is_exempt(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "api/app/models/wire_models.py",
        "from pydantic import BaseModel\nclass WireModel(BaseModel):\n    pass\n",
    )
    model = _model(
        tmp_path,
        "from app.models.wire_models import WireModel\nclass Card(WireModel):\n    title: str\n",
    )
    assert dead_model_fields.check([model]) == []
