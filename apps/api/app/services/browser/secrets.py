"""The credentials a task was given, by name, and the one rule that keeps them out of what people and models read.

The executor names a secret, never its value: type_secret(name) in its sandbox asks
GAIA, and the browser host types the value into the focused field, only on the site
the secret was given for. Every value is masked out of what people and models read.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from functools import lru_cache
import re
from urllib.parse import quote, quote_plus

from app.constants.browser import SECRET_MASK
from app.schemas.browser import BrowserSecret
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


def _masked_by_name(values: dict[str, str]) -> _Replacer:
    return _Replacer({form: f"<secret>{name}</secret>" for form, name in _forms(values).items()})


def _masked(values: Iterable[str]) -> _Replacer:
    return _Replacer(dict.fromkeys(_forms({value: value for value in values}), SECRET_MASK))


@lru_cache(maxsize=64)
def value_masker(values: frozenset[str]) -> Callable[[str], str]:
    """Return what masks each of these values, in every form it takes, with SECRET_MASK."""
    return _masked(values)


class RunSecrets:
    """Secret values by placeholder name, each typed only on its own site, never read back."""

    def __init__(self, secrets: dict[str, BrowserSecret]) -> None:
        self._secrets: dict[str, BrowserSecret] = {}
        #: Values the run typed into a password field that the task never named a secret.
        self._typed: set[str] = set()
        self._mask_typed = _masked(self._typed)
        self.add(secrets)

    def add(self, secrets: dict[str, BrowserSecret]) -> None:
        """Take more secrets for the rest of the run: a later task in the same browser brings its own."""
        self._secrets |= {name: secret for name, secret in secrets.items() if secret.value}
        self._values = {name: secret.value for name, secret in self._secrets.items()}
        # A form sent by GET puts a password in the next page's URL, encoded.
        self._mask = _masked_by_name(self._values)
        self._redact = _masked([*self._values.values(), *self._typed])

    @property
    def names(self) -> list[str]:
        return list(self._values)

    def get(self, name: str) -> BrowserSecret | None:
        """Return the secret given under name; None when this process holds none by that name."""
        return self._secrets.get(name)

    def mask(self, text: str) -> str:
        """Replace every secret value in text with its placeholder (a typed password with the mask), for text a model reads."""
        return self._mask_typed(self._mask(text))

    def hold_unmaskable(self, names: Iterable[str], values: Iterable[str]) -> None:
        """Treat every value as a secret when names holds one this process has no value for.

        A process that reattached to a browser holds none of the secrets typed into it,
        so it cannot tell which of the page's values is one: it withholds them all.
        """
        if set(names) <= set(self._values):
            return
        for value in values:
            self.learn(value)

    def learn(self, typed: str) -> None:
        """Treat a value the run typed into a password field as a secret for everything a person reads.

        A task can spell a password out instead of naming a secret; once it is in
        a password field, it is one, and the page may echo it (a GET form puts it in the URL).
        """
        if not typed or PLACEHOLDER.fullmatch(typed):
            return
        self._typed.add(typed)
        self._redact = _masked([*self._values.values(), *self._typed])
        self._mask_typed = _masked(self._typed)

    def redact(self, text: str) -> str:
        """Replace every secret value and placeholder with the mask, for text a person reads."""
        return PLACEHOLDER.sub(SECRET_MASK, self._redact(text))
