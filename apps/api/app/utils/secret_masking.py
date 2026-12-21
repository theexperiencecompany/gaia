"""Masking secret values out of text, in every form a value takes: typed, URL-encoded, or split across lines."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from functools import lru_cache
import re
from urllib.parse import quote, quote_plus

from app.constants.browser import SECRET_MASK
from app.utils.sites import PLACEHOLDER


def _encodings(value: str) -> set[str]:
    """Return the forms a value takes exactly: as typed, and as a URL encodes it."""
    return {value, quote_plus(value), quote(value)}


def _forms(values: dict[str, str]) -> dict[str, str]:
    """Map each form of each value to its name; an exact form wins over another value's one-line form.

    The one-line form (whitespace collapsed) is how a caption shows a value split across lines.
    """
    one_line = {" ".join(value.split()): name for name, value in values.items()}
    exact = {form: name for name, value in values.items() for form in _encodings(value)}
    return {**{form: name for form, name in one_line.items() if form}, **exact}


class _Replacer:
    """Replace each form with its stand-in in one pass, so no stand-in is rewritten again.

    A placeholder already in the text is kept whole, so masking twice changes nothing
    even when a value occurs inside a placeholder ("<secret>admin</secret>" for "admin").
    """

    def __init__(self, stand_ins: dict[str, str]) -> None:
        self._stand_ins = stand_ins
        # Alternatives compete only where one starts another; reverse order puts the longer first.
        forms = sorted(stand_ins, reverse=True)
        alternatives = [PLACEHOLDER.pattern, *map(re.escape, forms)]
        self._pattern = re.compile("|".join(alternatives)) if forms else None

    def __call__(self, text: str) -> str:
        if self._pattern is None:
            return text
        return self._pattern.sub(
            lambda match: self._stand_ins.get(match.group(0), match.group(0)), text
        )


def masked_by_name(values: dict[str, str]) -> Callable[[str], str]:
    """Return what replaces each named value, in every form it takes, with <secret>name</secret>."""
    return _Replacer({form: f"<secret>{name}</secret>" for form, name in _forms(values).items()})


def masked(values: Iterable[str]) -> Callable[[str], str]:
    """Return what replaces each value, in every form it takes, with SECRET_MASK."""
    return _Replacer(dict.fromkeys(_forms({value: value for value in values}), SECRET_MASK))


@lru_cache(maxsize=64)
def value_masker(values: frozenset[str]) -> Callable[[str], str]:
    """Return what masks each of these values, in every form it takes, with SECRET_MASK."""
    return masked(values)
