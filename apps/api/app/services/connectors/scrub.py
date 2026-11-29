"""Remove a connector's secret from a call's output before the agent sees it.

Every form of the secret (app/utils/secret_forms.py) is matched, and across line
breaks, which is how a wrapped base64 dump or a CLI's column wrap would split it.
"""

from collections.abc import Iterable
import re

from app.constants.connectors import CONNECTOR_REDACTION
from app.utils.secret_forms import secret_variants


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
