"""Canonical fingerprints for approval dedup (exact bytes, never fuzzy)."""

from collections import Counter
from collections.abc import Iterable, Sequence
import hashlib
import json

from app.constants.ask_files import FILE_ID_CHARS
from app.constants.hil import APPROVAL_WORDING_ARGUMENTS


def canonical_digest(payload: object) -> str:
    """Return a 32-char SHA-256 hex digest of a canonically key-sorted JSON payload."""
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:32]


def file_ids(files: Iterable[object]) -> list[str]:
    """Return a short id for each of several files by what is known of it, two that are alike told apart."""
    seen: Counter[str] = Counter()
    ids: list[str] = []
    for file in files:
        alike = canonical_digest(file)
        ids.append(canonical_digest([alike, seen[alike]])[:FILE_ID_CHARS])
        seen[alike] += 1
    return ids


def approval_fingerprint(
    tool_name: str,
    args: dict[str, object] | None,
    account: str | None = None,
    *,
    draft_hash: str | None = None,
    file_hashes: Sequence[str] = (),
    grant: str | None = None,
) -> str:
    """Stable id for one exact call: same bytes in, same id out.

    Key order, nesting, and JSON round-trips do not move it; any byte of
    difference does. Rephrasing is a bypass vector, so there is deliberately
    no normalization beyond key sorting and no fuzzy match anywhere; an argument
    only worded for the user (APPROVAL_WORDING_ARGUMENTS) is not part of the call.
    """
    wording = APPROVAL_WORDING_ARGUMENTS.get(tool_name, frozenset())
    bound = {key: value for key, value in (args or {}).items() if key not in wording}
    call: dict[str, object] = {"tool": tool_name, "args": bound}
    # Only when named, so a primary-account call keeps the id it always had.
    if account:
        call["account"] = account
    if draft_hash:
        call["draft"] = draft_hash
    # The same path with other bytes in it is another call.
    if file_hashes:
        call["files"] = list(file_hashes)
    # An outside app's call is its grant's: one app's approval never answers another's.
    if grant:
        call["grant"] = grant
    return canonical_digest(call)
