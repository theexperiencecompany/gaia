"""The credentials a task was given, by name, and the one rule that keeps them out of what people and models read.

The executor names a secret, never its value: type_secret(name) in its sandbox asks
GAIA, and the browser host types the value into the focused field, only on the site
the secret was given for. Every value is masked out of what people and models read.
"""

from __future__ import annotations

from collections.abc import Iterable

from app.constants.browser import SECRET_MASK
from app.schemas.browser import BrowserSecret
from app.utils.secret_masking import masked, masked_by_name
from app.utils.sites import PLACEHOLDER


class RunSecrets:
    """Secret values by placeholder name, each typed only on its own site, never read back."""

    def __init__(self, secrets: dict[str, BrowserSecret]) -> None:
        self._secrets: dict[str, BrowserSecret] = {}
        #: Values the run typed into a password field that the task never named a secret.
        self._typed: set[str] = set()
        self._mask_typed = masked(self._typed)
        self.add(secrets)

    def add(self, secrets: dict[str, BrowserSecret]) -> None:
        """Take more secrets for the rest of the run: a later task in the same browser brings its own."""
        self._secrets |= {name: secret for name, secret in secrets.items() if secret.value}
        self._values = {name: secret.value for name, secret in self._secrets.items()}
        # A form sent by GET puts a password in the next page's URL, encoded.
        self._mask = masked_by_name(self._values)
        self._redact = masked([*self._values.values(), *self._typed])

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
        self._redact = masked([*self._values.values(), *self._typed])
        self._mask_typed = masked(self._typed)

    def redact(self, text: str) -> str:
        """Replace every secret value and placeholder with the mask, for text a person reads."""
        return PLACEHOLDER.sub(SECRET_MASK, self._redact(text))
