#!/usr/bin/env python3
"""Render scripts.email_judgment_replay's output as one HTML table, disagreements first.

Standard library only, so it runs anywhere the replay's output was saved:

    python3 apps/api/scripts/email_judgment_report.py replay.out results.html
"""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from html import escape
import json
from pathlib import Path
import sys

MARKER = "REPLAY_JSON "
NEEDS_YOU = "needs_you"
_CURRENT_LABELS = {
    "reply": "needs you (reply)",
    "act": "needs you (act)",
    "fyi": "FYI",
    "junk": "junk",
}


@dataclass(frozen=True)
class Row:
    """One email as the table shows it."""

    raw: Mapping[str, object]
    current: str
    current_needs_you: bool
    new: str
    did: str
    engaged: bool
    ignored: bool
    has_todo: bool

    @property
    def rank(self) -> int:
        """Sort key: 0 the two judges split on needs-you, 1 they differ otherwise, 2 they agree."""
        if self.current_needs_you != (self.new == NEEDS_YOU):
            return 0
        kind = _KINDS.get(self.current)
        return 1 if kind is not None and kind != _KINDS_NEW.get(self.new, self.new) else 2


# Today's filter has no cold-pitch class: its junk covers both. Other labels make no kind claim.
_KINDS = {"FYI": "fyi", "junk": "junk"}
_KINDS_NEW = {"cold_pitch": "junk"}


def _current(row: Mapping[str, object]) -> tuple[str, bool]:
    """Name what today's filter did with the email, and whether that put it on the user."""
    verdict = row["current"]
    founder = row["founder"]
    assert isinstance(verdict, dict) and isinstance(founder, dict)
    todo = bool(founder.get("todo"))
    bucket = verdict.get("bucket")
    if not row["in_desk_scope"]:
        label, needs = "filtered (desk never fetches it)", False
    elif bucket:
        label, needs = _CURRENT_LABELS[str(bucket)], bucket in ("reply", "act")
    else:
        label, needs = "undecided, desk's own call", False
    if todo and not needs:
        return f"{label}; todo made", True
    if label.startswith("undecided"):
        return "undecided, desk made no todo", False
    return label, needs


def _did(founder: Mapping[str, object]) -> tuple[str, bool, bool]:
    parts: list[str] = []
    todo = founder.get("todo")
    if founder.get("replied"):
        parts.append("replied")
    if isinstance(todo, dict):
        if not todo.get("completed"):
            parts.append(f"todo open: {todo.get('title')}")
        elif todo.get("completed_by") == "user":
            parts.append(f"completed the todo: {todo.get('title')}")
        else:
            parts.append(
                f"todo closed by {todo.get('completed_by') or 'unknown'}: {todo.get('title')}"
            )
    if founder.get("starred"):
        parts.append("starred")
    if founder.get("trashed"):
        parts.append("deleted the email")
    elif not founder.get("in_inbox"):
        parts.append("archived")
    parts.append("unread" if founder.get("unread") else "read")
    # A todo the user completed is no signal: ticking one off is also how a pitch is dismissed.
    engaged = bool(founder.get("replied") or founder.get("starred"))
    ignored = bool(founder.get("unread")) and not engaged
    return ", ".join(parts), engaged, ignored


def _rows(data: Mapping[str, object]) -> list[Row]:
    rows: list[Row] = []
    accounts = data["accounts"]
    assert isinstance(accounts, list)
    for account in accounts:
        for raw in account["rows"]:
            current, needs = _current(raw)
            did, engaged, ignored = _did(raw["founder"])
            rows.append(
                Row(
                    raw,
                    current,
                    needs,
                    raw["candidate"]["verdict"],
                    did,
                    engaged,
                    ignored,
                    bool(raw["founder"]["todo"]),
                )
            )
    rows.sort(key=lambda r: (r.rank, str(r.raw["date"])), reverse=False)
    return rows


def _counts(rows: list[Row]) -> list[tuple[str, str]]:
    current = Counter(r.current for r in rows)
    new = Counter(r.new for r in rows)
    engaged = [r for r in rows if r.engaged]
    ignored = [r for r in rows if r.ignored]
    split = sum(1 for r in rows if r.rank == 0)
    todo_rows = [r for r in rows if r.has_todo]

    def flagged(subset: list[Row], *, new_judge: bool) -> int:
        return sum(1 for r in subset if (r.new == NEEDS_YOU if new_judge else r.current_needs_you))

    return [
        ("Emails replayed", str(len(rows))),
        ("Today's filter", ", ".join(f"{k}: {v}" for k, v in current.most_common())),
        ("New judge", ", ".join(f"{k}: {v}" for k, v in new.most_common())),
        ("Split on 'needs you'", str(split)),
        ("Differ in kind only", str(sum(1 for r in rows if r.rank == 1))),
        (
            "Emails you replied to or starred",
            f"{len(engaged)}: today's filter flagged {flagged(engaged, new_judge=False)}, "
            f"new judge flagged {flagged(engaged, new_judge=True)}",
        ),
        (
            "Emails on a thread today's filter made a todo for",
            f"{len(todo_rows)}: new judge says "
            + ", ".join(f"{k}: {v}" for k, v in Counter(r.new for r in todo_rows).most_common()),
        ),
        (
            "Emails you never opened",
            f"{len(ignored)}: today's filter flagged {flagged(ignored, new_judge=False)}, "
            f"new judge flagged {flagged(ignored, new_judge=True)}",
        ),
    ]


_STYLE = """
body{font:14px/1.45 -apple-system,Inter,sans-serif;margin:24px;color:#18181b}
h1{font-size:20px}table{border-collapse:collapse;width:100%}
td,th{border-bottom:1px solid #e4e4e7;padding:6px 8px;vertical-align:top;text-align:left}
th{background:#f4f4f5;position:sticky;top:0}
tr.r0{background:#fef2f2}tr.r1{background:#fffbeb}
.k{color:#52525b}.small{color:#71717a;font-size:12px}
"""


def render(data: Mapping[str, object]) -> str:
    """Return the whole HTML page for one replay."""
    rows = _rows(data)
    head = "".join(
        f"<tr><td class=k>{escape(k)}</td><td>{escape(v)}</td></tr>" for k, v in _counts(rows)
    )
    body = "".join(
        f"<tr class=r{r.rank}><td>{escape(str(r.raw['date'])[:16])}</td>"
        f"<td>{escape(str(r.raw['from']))}<div class=small>emailed them {r.raw['sender_written_to']}x</div></td>"
        f"<td>{escape(str(r.raw['subject']))}</td>"
        f"<td>{escape(r.current)}</td>"
        f"<td><b>{escape(r.new)}</b><div>{escape(r.raw['candidate']['reason'])}</div></td>"
        f"<td>{escape(r.did)}</td></tr>"
        for r in rows
    )
    meta = (
        f"Last {data['days']} days, generated {data['generated_at']}. New judge: "
        f"{data['candidate_model']}, one call per email, given the full memory profile "
        f"({data['profile_chars']} chars; today's filter sees {data['profile_clipped_chars']}) "
        f"and the {data['sent_correspondents']} addresses written to in 90 days. Red rows: the two "
        "judges split on whether it needs you. Amber: they agree on that but differ in kind."
    )
    return (
        f"<!doctype html><meta charset=utf-8><title>Email judgment replay</title>"
        f"<style>{_STYLE}</style><h1>Email judgment replay</h1><p class=small>{escape(meta)}</p>"
        f"<table>{head}</table><h2>Every email</h2><table><tr><th>Date</th><th>Sender</th>"
        f"<th>Subject</th><th>Today's filter</th><th>New judge</th><th>What you did</th></tr>"
        f"{body}</table>"
    )


def load(path: Path) -> Mapping[str, object]:
    """Read the replay's JSON from its saved stdout; raise when the marker line is missing."""
    for line in path.read_text().splitlines():
        if line.startswith(MARKER):
            return json.loads(line[len(MARKER) :])
    raise ValueError(f"no {MARKER.strip()} line in {path}")


if __name__ == "__main__":
    source, target = Path(sys.argv[1]), Path(sys.argv[2])
    Path(target).write_text(render(load(source)))
