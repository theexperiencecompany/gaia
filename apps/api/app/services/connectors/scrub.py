"""Remove a connector's secret from a call's output before the agent sees it.

Every form of the secret (app/utils/secret_forms.py) is matched, and across line
breaks, which is how a wrapped base64 dump or a CLI's column wrap would split it.
"""

from collections.abc import Iterable
import re

from app.constants.connectors import CONNECTOR_REDACTION, KEY_SHAPED_RUN_MIN_CHARS
from app.utils.secret_forms import secret_variants

_KEY_SHAPED_RUN = re.compile(rf"[A-Za-z0-9_+=-]{{{KEY_SHAPED_RUN_MIN_CHARS},}}")


def _split_tolerant(variant: str) -> str:
    """Return a pattern matching the variant even with line breaks or spaces between its characters."""
    return r"\s*".join(re.escape(char) for char in variant)


def secret_pattern(secrets: Iterable[str]) -> re.Pattern[str] | None:
    """Compile one pattern for every variant of every secret; None when there is none.

    Reverse order puts each variant before its own prefixes, so a match is never cut short.
    """
    variants = {variant for secret in secrets if secret for variant in secret_variants(secret)}
    if not variants:
        return None
    ordered = sorted(variants, reverse=True)
    return re.compile("|".join(_split_tolerant(variant) for variant in ordered))


def scrub(text: str, pattern: re.Pattern[str] | None) -> str:
    """Replace every match of the secret pattern with the redaction marker."""
    if pattern is None or not text:
        return text
    return pattern.sub(CONNECTOR_REDACTION, text)


class StreamScrubber:
    """Scrub output that arrives in chunks, holding back each chunk's tail until the next.

    A secret split across two chunks is matched whole: no chunk ends in a secret's prefix.
    """

    def __init__(self, secrets: Iterable[str]) -> None:
        kept = [secret for secret in secrets if secret]
        self._pattern = secret_pattern(kept)
        self._hold = max((len(variant) for s in kept for variant in secret_variants(s)), default=0)
        self._pending = ""

    def feed(self, chunk: str) -> str:
        """Return the part of the output so far that no later chunk can turn into a secret."""
        text = self._pending + chunk
        if self._pattern is None:
            return text
        cut = max(len(text) - self._hold, 0)
        # A match that runs into the held tail is held whole, so it is scrubbed as one.
        for match in self._pattern.finditer(text):
            if match.end() > cut:
                cut = min(cut, match.start())
        self._pending = text[cut:]
        return scrub(text[:cut], self._pattern)

    def flush(self) -> str:
        rest, self._pending = self._pending, ""
        return scrub(rest, self._pattern)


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
