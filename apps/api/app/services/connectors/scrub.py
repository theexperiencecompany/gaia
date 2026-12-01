"""Hide secrets in text a model or a person reads: the one masking engine every caller shares.

Every form of a secret (app/utils/secret_forms.py) is matched, and across line breaks
and spaces, which is how a wrapped base64 dump, a CLI's column wrap or a wrapped echo
would split it. A connector or a sandbox command marks each with one marker; a browser
run puts each value's own placeholder back.
"""

from collections.abc import Iterable, Mapping
from itertools import accumulate
import re

from app.constants.connectors import (
    CONNECTOR_REDACTION,
    KEY_SHAPED_RUN_MIN_CHARS,
    TYPED_PREFIX_MIN_CHARS,
)
from app.utils.secret_forms import secret_variants

_KEY_SHAPED_RUN = re.compile(rf"[A-Za-z0-9_+=-]{{{KEY_SHAPED_RUN_MIN_CHARS},}}")
_FORM_GROUP = "form"


def _split_tolerant(form: str) -> str:
    """Return a pattern matching the form even with line breaks or spaces between its characters."""
    return r"\s*".join(re.escape(char) for char in form)


class SecretMask:
    """Replace every form of each secret with that secret's stand-in, in one pass.

    Text the keep pattern matches is left whole, so masking twice changes nothing even
    when a value occurs inside a kept placeholder.
    """

    def __init__(
        self, stand_ins: Mapping[str, str], *, keep: re.Pattern[str] | None = None
    ) -> None:
        by_form = {
            form: stand_in
            for secret, stand_in in stand_ins.items()
            if secret
            for form in secret_variants(secret)
        }
        # Reverse order puts each form before its own prefixes, so a match is never cut short.
        self._forms = sorted(by_form, reverse=True)
        # Each form is its own named group, so the group that matched names its stand-in.
        self._by_group = {f"{_FORM_GROUP}{i}": by_form[form] for i, form in enumerate(self._forms)}
        kept = [f"(?:{keep.pattern})"] if keep is not None else []
        alternatives = [
            *kept,
            *(
                f"(?P<{_FORM_GROUP}{i}>{_split_tolerant(form)})"
                for i, form in enumerate(self._forms)
            ),
        ]
        self._pattern = re.compile("|".join(alternatives)) if self._forms else None

    @classmethod
    def marking(
        cls,
        secrets: Iterable[str],
        marker: str = CONNECTOR_REDACTION,
        *,
        typed: Iterable[str] = (),
    ) -> "SecretMask":
        """Mask every secret with the same marker, and every telling prefix of each typed value.

        A terminal that redraws its input line per keystroke shows each prefix of what was typed.
        """
        prefixes = (
            prefix
            for value in typed
            for prefix in accumulate(value)
            if len(prefix) >= TYPED_PREFIX_MIN_CHARS
        )
        return cls(dict.fromkeys([*secrets, *prefixes], marker))

    @property
    def longest(self) -> int:
        """The length of the longest form: the most of a secret a text's tail can hold unfinished."""
        return max(map(len, self._forms), default=0)

    def _stand_in(self, match: re.Match[str]) -> str:
        group = match.lastgroup
        return self._by_group[group] if group in self._by_group else match.group()

    def __call__(self, text: str) -> str:
        if self._pattern is None or not text:
            return text
        return self._pattern.sub(self._stand_in, text)

    def spans(self, text: str) -> list[tuple[int, int]]:
        """Return where each secret form starts and ends in text."""
        if self._pattern is None:
            return []
        return [match.span() for match in self._pattern.finditer(text)]

    def without_cut_tail(self, text: str) -> str:
        """Drop a tail that is the start of a form: text cut there would show part of a secret."""
        split = max(
            (k for form in self._forms for k in range(len(form)) if text.endswith(form[:k])),
            default=0,
        )
        return text[: len(text) - split]


class StreamScrubber:
    """Mask output that arrives in chunks, holding back each chunk's tail until the next.

    A secret split across two chunks is matched whole: no chunk ends in a secret's prefix.
    """

    def __init__(self, mask: SecretMask) -> None:
        self._mask = mask
        self._hold = mask.longest
        self._pending = ""

    def feed(self, chunk: str) -> str:
        """Return the part of the output so far that no later chunk can turn into a secret."""
        text = self._pending + chunk
        cut = max(len(text) - self._hold, 0)
        # A match that runs into the held tail is held whole, so it is masked as one.
        for start, end in self._mask.spans(text):
            if end > cut:
                cut = min(cut, start)
        self._pending = text[cut:]
        return self._mask(text[:cut])

    def flush(self) -> str:
        rest, self._pending = self._pending, ""
        return self._mask(rest)


def _redact_if_token(match: re.Match[str]) -> str:
    run = match.group()
    has_digit = any(char.isdigit() for char in run)
    mixed_case = run != run.lower() and run != run.upper()
    return CONNECTOR_REDACTION if has_digit or mixed_case else run


def redact_key_shaped(text: str, keep: Iterable[str] = ()) -> str:
    """Redact every run that looks like a credential, except the exact strings in keep.

    Catches a token the CLI printed before it saved the file that would name it.
    """
    kept = [value for value in keep if value]
    if not kept:
        return _KEY_SHAPED_RUN.sub(_redact_if_token, text)
    parts = re.split(f"({'|'.join(re.escape(value) for value in kept)})", text)
    return "".join(
        part if part in kept else _KEY_SHAPED_RUN.sub(_redact_if_token, part) for part in parts
    )
