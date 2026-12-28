"""Read a CLI login's output: the link and code it asks the user to approve, and why it stopped."""

from dataclasses import dataclass
import re

import regex

from app.constants.connectors import HTTPS_PREFIX
from app.constants.log_tags import LogTag
from app.models.connector_auth import CliLoginAuth
from shared.py.wide_events import log

_PATTERN_TIMEOUT_SECONDS = 0.1
_ERROR_LINE_MAX_CHARS = 200
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\r")


@dataclass(frozen=True)
class LoginPrompt:
    """What the CLI asked the user to do, read from its output."""

    verification_url: str
    user_code: str | None
    needs_code: bool


def _search(pattern: str, text: str) -> regex.Match[str] | None:
    # A drafted spec's pattern must not hold the worker on a backtracking blow-up.
    try:
        return regex.search(pattern, text, timeout=_PATTERN_TIMEOUT_SECONDS)
    except TimeoutError:
        log.warning(f"{LogTag.INTEGRATION} CLI login pattern timed out", pattern=pattern)
        return None


def read_prompt(method: CliLoginAuth, output: str) -> LoginPrompt | None:
    """Read the link (and code) the CLI printed; None until every part the spec names is there."""
    found = _search(method.url_pattern, output)
    url = found.group(1) if found else None
    if url is None or not url.startswith(HTTPS_PREFIX):
        return None
    code = None
    if method.code_pattern is not None:
        found_code = _search(method.code_pattern, output)
        if found_code is None:
            return None
        code = found_code.group(1)
    needs_code = method.code_from_browser is not None
    return LoginPrompt(verification_url=url, user_code=code, needs_code=needs_code)


def plain_text(chunk: str) -> str:
    """Drop the terminal colour codes and carriage returns a CLI prints around its link."""
    return _ANSI_RE.sub("", chunk)


def last_line(transcript: str) -> str | None:
    """Return the CLI's last words, which name why it stopped."""
    lines = [line.strip() for line in transcript.splitlines() if line.strip()]
    return lines[-1][:_ERROR_LINE_MAX_CHARS] if lines else None
