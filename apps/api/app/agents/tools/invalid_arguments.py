"""How a tool call's invalid arguments read to the model: each failing field and its problem, bounded."""

from collections.abc import Sequence
from textwrap import shorten

from pydantic_core import ErrorDetails

from app.constants.llm import INVALID_ARGUMENTS_MAX_FIELDS, INVALID_ARGUMENTS_MAX_LINE_CHARS


def _line(error: ErrorDetails) -> str:
    field = ".".join(str(part) for part in error["loc"])
    return shorten(f"{field}: {error['msg']}", INVALID_ARGUMENTS_MAX_LINE_CHARS, placeholder="...")


def invalid_argument_lines(errors: Sequence[ErrorDetails]) -> str:
    """Name each failing field once per line, never echoing the input: a few, then how many more."""
    named = [_line(error) for error in errors[:INVALID_ARGUMENTS_MAX_FIELDS]]
    unnamed = len(errors) - len(named)
    return "\n".join([*named, f"and {unnamed} more"] if unnamed else named)
