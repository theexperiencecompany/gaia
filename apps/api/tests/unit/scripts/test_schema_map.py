"""The schema map flags each class of suspect column from pg_stats, and prints no free text."""

import pytest
from scripts.schema_map import Column, Stats, _tags, _values

ROWS = 100


def _column(name: str = "access", type_: str = "text", default: str | None = None) -> Column:
    return Column(name, type_, not_null=True, generated=False, default=default, references=None)


def test_a_column_no_row_set_is_always_null() -> None:
    assert _tags(_column(), Stats(1.0, 0, [], []), ROWS, []) == "  [ALWAYS-NULL]"


def test_a_default_the_rows_never_hold_is_flagged() -> None:
    column = _column(default="'unlisted'::text")
    checks = ["CHECK ((access = ANY (ARRAY['owner'::text, 'unlisted'::text])))"]

    tags = _tags(column, Stats(0.0, 1, ["owner"], [1.0]), ROWS, checks)

    assert tags == "  [ONE-VALUE owner DEFAULT-UNSEEN]"


def test_a_boolean_default_matches_pg_stats_spelling() -> None:
    column = _column("revoked", "boolean", default="false")

    assert _tags(column, Stats(0.0, 1, ["f"], [1.0]), ROWS, []) == "  [ONE-VALUE f]"


@pytest.mark.parametrize("checks", [[], ["CHECK ((char_length(note) < 500))"]])
def test_free_text_values_are_never_printed(checks: list[str]) -> None:
    tags = _tags(_column("note"), Stats(0.2, 3, ["Arjun", "Mira"], [0.5, 0.3]), ROWS, checks)

    assert tags == "  [null 20% d=3]"


def test_a_negative_distinct_is_a_share_of_the_rows() -> None:
    assert _tags(_column("n", "integer"), Stats(0.0, -0.5, [], []), ROWS, []) == "  [d=50]"


def test_pg_stats_array_text_splits_with_quoted_elements() -> None:
    assert _values('{owner,"two words",NULL}') == ["owner", "two words", "NULL"]
