#!/usr/bin/env python3
"""Render two scripts.email_judgment_replay runs over one window as one HTML table.

The first run gives today's filter, what the user did and the first judge; the second gives
the tuned judge and its lessons, matched by Gmail message id. Rows where today's filter and
the tuned judge split come first. Standard library only:

    python3 apps/api/scripts/email_judgment_report.py first.out tuned.out results.html
"""

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from html import escape
import json
from pathlib import Path
import sys

MARKER = "REPLAY_JSON "
NEEDS_YOU = "needs_you"
VERDICTS = (NEEDS_YOU, "fyi", "junk", "cold_pitch")
_CURRENT_LABELS = {
    "reply": "needs you (reply)",
    "act": "needs you (act)",
    "fyi": "FYI",
    "junk": "junk",
}
# Today's filter has no cold-pitch class: its junk covers both. Other labels make no kind claim.
_KINDS = {"FYI": "fyi", "junk": "junk"}
_KINDS_NEW = {"cold_pitch": "junk"}
_NOT_RERUN = "not in rerun"

Payload = Mapping[str, object]


@dataclass(frozen=True)
class Verdict:
    """One judge's answer for one email."""

    verdict: str
    reason: str


@dataclass(frozen=True)
class Row:
    """One email as the table shows it."""

    raw: Payload
    current: str
    current_needs_you: bool
    first: Verdict
    tuned: Verdict
    did: str
    engaged: bool
    ignored: bool
    has_todo: bool

    @property
    def rank(self) -> int:
        """Sort key: 0 today's filter and the tuned judge split on needs-you, 1 differ in kind, 2 agree."""
        if self.current_needs_you != (self.tuned.verdict == NEEDS_YOU):
            return 0
        kind = _KINDS.get(self.current)
        tuned = _KINDS_NEW.get(self.tuned.verdict, self.tuned.verdict)
        return 1 if kind is not None and kind != tuned else 2


def _current(row: Payload) -> tuple[str, bool]:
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


def _did(founder: Payload) -> tuple[str, bool, bool]:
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


def _verdict(raw: Payload) -> Verdict:
    candidate = raw["candidate"]
    assert isinstance(candidate, dict)
    return Verdict(str(candidate["verdict"]), str(candidate["reason"]))


def _raw_rows(data: Payload) -> list[Payload]:
    accounts = data["accounts"]
    assert isinstance(accounts, list)
    return [raw for account in accounts for raw in account["rows"]]


def _rows(first: Payload, tuned: Payload) -> list[Row]:
    tuned_by_id = {str(raw["message_id"]): _verdict(raw) for raw in _raw_rows(tuned)}
    rows: list[Row] = []
    for raw in _raw_rows(first):
        current, needs = _current(raw)
        founder = raw["founder"]
        assert isinstance(founder, dict)
        did, engaged, ignored = _did(founder)
        missing = Verdict(_NOT_RERUN, "")
        tuned_verdict = tuned_by_id.get(str(raw["message_id"]), missing)
        rows.append(
            Row(
                raw,
                current,
                needs,
                _verdict(raw),
                tuned_verdict,
                did,
                engaged,
                ignored,
                bool(founder.get("todo")),
            )
        )
    rows.sort(key=lambda r: (r.rank, str(r.raw["date"])))
    return rows


def _scoreboard(rows: list[Row]) -> list[tuple[str, int, int, int]]:
    """Return one line per measure: today's filter, the first judge and the tuned judge."""
    never_opened = [r for r in rows if r.ignored]
    replied = [r for r in rows if r.engaged]
    todo = [r for r in rows if r.has_todo]
    judges: tuple[Callable[[Row], bool], ...] = (
        lambda r: r.current_needs_you,
        lambda r: r.first.verdict == NEEDS_YOU,
        lambda r: r.tuned.verdict == NEEDS_YOU,
    )

    def line(label: str, subset: list[Row]) -> tuple[str, int, int, int]:
        a, b, c = (sum(1 for r in subset if judge(r)) for judge in judges)
        return label, a, b, c

    current_kind = Counter(_KINDS.get(r.current, "") for r in rows)
    first_kind = Counter(r.first.verdict for r in rows)
    tuned_kind = Counter(r.tuned.verdict for r in rows)
    lines = [
        line(f"Never-opened emails flagged needs you (of {len(never_opened)})", never_opened),
        line(f"Replied-to or starred emails caught as needs you (of {len(replied)})", replied),
        line(f"All emails marked needs you (of {len(rows)})", rows),
        line(f"Emails on a thread today's filter made a todo for (of {len(todo)})", todo),
    ]
    lines += [
        (kind, current_kind[kind], first_kind[kind], tuned_kind[kind]) for kind in VERDICTS[1:]
    ]
    return lines


_STYLE = """
body{font:14px/1.45 -apple-system,Inter,sans-serif;margin:24px;color:#18181b}
h1{font-size:20px}table{border-collapse:collapse;width:100%}
td,th{border-bottom:1px solid #e4e4e7;padding:6px 8px;vertical-align:top;text-align:left}
th{background:#f4f4f5;position:sticky;top:0}
tr.r0{background:#fef2f2}tr.r1{background:#fffbeb}
.k{color:#52525b}.small{color:#71717a;font-size:12px}.n{text-align:right}
"""


def _cell(verdict: Verdict) -> str:
    return f"<td><b>{escape(verdict.verdict)}</b><div>{escape(verdict.reason)}</div></td>"


def render(first: Payload, tuned: Payload) -> str:
    """Return the whole HTML page for the two runs."""
    rows = _rows(first, tuned)
    board = "".join(
        f"<tr><td class=k>{escape(label)}</td><td class=n>{a}</td><td class=n>{b}</td>"
        f"<td class=n>{c}</td></tr>"
        for label, a, b, c in _scoreboard(rows)
    )
    lessons = tuned["lessons"]
    sources = tuned["lesson_sources"]
    assert isinstance(lessons, list) and isinstance(sources, dict)
    lesson_items = "".join(f"<li>{escape(str(lesson))}</li>" for lesson in lessons)
    body = "".join(
        f"<tr class=r{r.rank}><td>{escape(str(r.raw['date'])[:16])}</td>"
        f"<td>{escape(str(r.raw['from']))}"
        f"<div class=small>emailed them {r.raw['sender_written_to']}x</div></td>"
        f"<td>{escape(str(r.raw['subject']))}</td><td>{escape(r.current)}</td>"
        f"{_cell(r.first)}{_cell(r.tuned)}<td>{escape(r.did)}</td></tr>"
        for r in rows
    )
    missing = sum(1 for r in rows if r.tuned.verdict == _NOT_RERUN)
    meta = (
        f"Last {first['days']} days to {tuned['window_end']}. Both judges: "
        f"{tuned['candidate_model']}, one call per email, with the full memory profile "
        f"({tuned['profile_chars']} chars; today's filter sees {tuned['profile_clipped_chars']}) "
        f"and the {tuned['sent_correspondents']} addresses written to in 90 days. The tuned judge "
        "also reads the lessons below and a stricter meaning of needs you. Red rows: today's "
        "filter and the tuned judge split on whether it needs you. Amber: they agree on that but "
        f"differ in kind. {missing} emails of the first run were not in the rerun's window."
    )
    return (
        "<!doctype html><meta charset=utf-8><title>Email judgment replay</title>"
        f"<style>{_STYLE}</style><h1>Email judgment replay</h1><p class=small>{escape(meta)}</p>"
        "<table><tr><th>Measure</th><th class=n>Today's filter</th><th class=n>First judge</th>"
        f"<th class=n>Tuned judge</th></tr>{board}</table>"
        f"<h2>{len(lessons)} lessons the tuned judge reads</h2><p class=small>Written by the model "
        f"from days 15 to 60 before the window end, never the replayed window: "
        f"{sources['engaged']} emails replied to or starred, {sources['ignored_senders']} "
        f"senders never answered.</p><ol>{lesson_items}</ol>"
        "<h2>Every email</h2><table><tr><th>Date</th><th>Sender</th><th>Subject</th>"
        "<th>Today's filter</th><th>First judge</th><th>Tuned judge</th><th>What you did</th>"
        f"</tr>{body}</table>"
    )


def load(path: Path) -> Payload:
    """Read the replay's JSON from its saved stdout; raise when the marker line is missing."""
    for line in path.read_text().splitlines():
        if line.startswith(MARKER):
            return json.loads(line[len(MARKER) :])
    raise ValueError(f"no {MARKER.strip()} line in {path}")


if __name__ == "__main__":
    first_path, tuned_path, target = (Path(arg) for arg in sys.argv[1:4])
    target.write_text(render(load(first_path), load(tuned_path)))
