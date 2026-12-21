"""invalid_argument_lines: one bounded line per failing field."""

from pydantic_core import ErrorDetails

from app.agents.tools.invalid_arguments import invalid_argument_lines
from app.constants.llm import INVALID_ARGUMENTS_MAX_FIELDS, INVALID_ARGUMENTS_MAX_LINE_CHARS


def _error(loc: tuple[str | int, ...], msg: str) -> ErrorDetails:
    return {"type": "value_error", "loc": loc, "msg": msg, "input": "never shown"}


def test_a_field_is_named_with_its_dotted_location_and_message() -> None:
    assert invalid_argument_lines([_error(("labels", 0), "Input should be a string")]) == (
        "labels.0: Input should be a string"
    )


def test_a_long_message_is_cut_to_the_line_limit_and_marked_with_an_ellipsis() -> None:
    line = invalid_argument_lines([_error(("title",), "word " * 200)])

    assert line.endswith("...")
    assert len(line) <= INVALID_ARGUMENTS_MAX_LINE_CHARS


def test_fields_past_the_limit_are_counted_not_listed() -> None:
    errors = [_error((f"f{n}",), "bad") for n in range(INVALID_ARGUMENTS_MAX_FIELDS + 3)]

    lines = invalid_argument_lines(errors).splitlines()

    assert len(lines) == INVALID_ARGUMENTS_MAX_FIELDS + 1
    assert lines[-1] == "and 3 more"
