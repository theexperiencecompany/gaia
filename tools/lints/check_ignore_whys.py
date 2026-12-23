#!/usr/bin/env python3
"""Why-comments are mandatory on every lint escape hatch in ``pyproject.toml``.

Replaces the old set-ratchet (``check_ignore_ratchet.py``): a baseline that
blocks additions cannot tell a load-bearing exemption from stale debt, and the
stock never gets re-litigated. The durable governance is documentation AT the
escape hatch, enforced mechanically:

  - every rule in ``[tool.ruff.lint] ignore``
  - every glob in ``[tool.ruff.lint.per-file-ignores]``
  - every ``ignore`` or ``warn`` in ``[tool.ty.rules]`` and ``[tool.ty.overrides.rules]``,
    and ``[tool.ty.src] exclude``

must carry a WHY — a trailing comment on the entry's line, or a comment block
directly above it. One comment may cover a run of consecutive entries that
share a rationale (the normal shape here); a blank line or an undocumented
entry ends its reach, so newly appended escapes fail until annotated.

What this does NOT do: judge the reason (review does), or block additions by
set-comparison (nothing to compare against — there is no baseline). An escape
hatch with a stated why is a decision; one without is a hole.

Usage::

    python3 tools/lints/check_ignore_whys.py

Stdlib only; parsed textually so any Python >= 3.9 runs it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import sys

from _common import Violation, report_rule

RULE = "ignore-whys"
WHY = (
    "a lint escape hatch without a written why is a hole nobody can audit — "
    "state the rationale beside every ignore / per-file-ignores / ty rule"
)
DOC = "tools/lints/README.md#ignore-whys"

_HERE = Path(__file__).resolve().parent
REPO_ROOT = _HERE.parents[1]
PYPROJECT = REPO_ROOT / "pyproject.toml"

_MIN_WHY_LEN = 8


@dataclass(frozen=True)
class Entry:
    """One escape hatch that must be justified."""

    label: str  # human-readable subject, e.g. per-file-ignores["apps/..."]
    line: int  # 1-based pyproject.toml line, for the clickable failure


def _comment_prose(line: str) -> str | None:
    """Return the prose after a ``#``, or None when the line carries no comment."""
    i = line.find("#")
    if i == -1:
        return None
    return line[i + 1 :].strip()


def _documented(lines: list[str], idx0: int) -> bool:
    """Return True if the entry at ``idx0`` has prose in a trailing or directly preceding comment.

    Strict adjacency, so an appended escape hatch cannot inherit a comment higher up.
    """
    own = _comment_prose(lines[idx0])
    if own and len(own) >= _MIN_WHY_LEN:
        return True
    j = idx0 - 1
    while j >= 0 and not lines[j].strip():
        j -= 1
    if j < 0:
        return False
    if not lines[j].strip().startswith("#"):
        return False
    # Walk up the contiguous comment block; any line in it may carry the prose.
    while j >= 0 and lines[j].strip().startswith("#"):
        prose = _comment_prose(lines[j])
        if prose and len(prose) >= _MIN_WHY_LEN:
            return True
        j -= 1
    return False


_TY_RULE_TABLES = ("tool.ty.rules", "tool.ty.overrides.rules")
_TY_WEAKENED_RE = re.compile(r'^([a-z][a-z-]*)\s*=\s*"(?:ignore|warn)"')


def _section_span(lines: list[str], header: str) -> tuple[int, int]:
    """Return the half-open [start, end) line span of a TOML table's body, after its header."""
    start = next(i for i, ln in enumerate(lines) if ln.strip() == header)
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if lines[i].strip().startswith("["):
            end = i
            break
    return start + 1, end


# Entry shapes whose lines never break a comment's reach above them: quoted
# keys in both ruff sections ("RULE", / "glob" = [ … ]).
def ruff_entries(lines: list[str]) -> list[Entry]:
    """Every ``ignore`` rule and every ``per-file-ignores`` glob, with its line."""
    out: list[Entry] = []

    # Global ignore array inside [tool.ruff.lint].
    s, e = _section_span(lines, "[tool.ruff.lint]")
    in_ignore = False
    for i in range(s, e):
        st = lines[i].strip()
        if st.startswith("ignore") and st.endswith("["):
            in_ignore = True
        elif in_ignore:
            if st == "]":
                in_ignore = False
            elif st.startswith('"'):
                out.append(Entry(f'ignore["{st.split(chr(34))[1]}"]', i + 1))

    # Per-file-ignores keys form their own table.
    s, e = _section_span(lines, "[tool.ruff.lint.per-file-ignores]")
    for i in range(s, e):
        st = lines[i].strip()
        m = re.match(r'^"([^"]+)"\s*=', st)
        if m:
            out.append(Entry(f'per-file-ignores["{m.group(1)}"]', i + 1))
    return out


def ty_entries(lines: list[str]) -> list[Entry]:
    """Return each ty rule set below ``error``, and the list of files ty skips."""
    out: list[Entry] = []
    table = ""
    for i, line in enumerate(lines):
        st = line.strip()
        if st.startswith("["):
            table = st.strip("[]")
        elif table in _TY_RULE_TABLES and (m := _TY_WEAKENED_RE.match(st)):
            out.append(Entry(f"ty-rule[{m.group(1)}]", i + 1))
        elif table == "tool.ty.src" and st.startswith("exclude"):
            out.append(Entry("ty-exclude", i + 1))
    return out


def main(argv: list[str]) -> int:  # noqa: ARG001 -- CLI symmetry with the sibling checkers
    lines = PYPROJECT.read_text(encoding="utf-8").splitlines()

    entries = [*ruff_entries(lines), *ty_entries(lines)]
    violations = [
        Violation(
            path=PYPROJECT,
            line=entry.line,
            detail=f"{entry.label} has no why-comment",
            fix=(
                "add the rationale as a trailing comment or a comment block "
                "directly above — one sentence; if you cannot state it, fix the "
                "code instead of exempting it"
            ),
        )
        for entry in entries
        if not _documented(lines, entry.line - 1)
    ]

    if violations:
        report_rule(RULE, WHY, DOC, violations)
        print(f"\n{len(violations)} escape hatch(es) without a why.", file=sys.stderr)
        return 1

    print(f"{RULE}: OK — {len(entries)} escape hatch(es), all documented")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
