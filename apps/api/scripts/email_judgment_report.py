#!/usr/bin/env python3
"""Render scripts.email_judgment_replay runs over one window as one HTML page.

The base run gives today's filter and what the user did; every LABEL=FILE run adds its judges,
matched by Gmail message id (a run that asked several models adds one judge per model). The page
opens with a hand-marking sample of the emails the judges disagree on most, then the scoreboard,
cost per model, the lessons, and every email, most disputed first. Standard library only:

    python3 apps/api/scripts/email_judgment_report.py out.html base.out "Round 1=r1.out" ...
"""

from collections.abc import Mapping
from dataclasses import dataclass
from html import escape
import json
from pathlib import Path
import sys

MARKER = "REPLAY_JSON "
NEEDS_YOU = "needs_you"
VERDICTS = (NEEDS_YOU, "fyi", "junk", "cold_pitch")
TODAY = "Today's filter"
HAND_SAMPLE_SIZE = 40
_PER_EMAILS = 100
_CURRENT_LABELS = {
    "reply": "needs you (reply)",
    "act": "needs you (act)",
    "fyi": "FYI",
    "junk": "junk",
}
# Today's filter as one of the judges' verdicts; filtered and undecided mail make no kind claim.
_TODAY_KINDS = {"FYI": "fyi", "junk": "junk"}
_MISSING = "not in run"
# The replay's source for a verdict code gave GAIA's own mail.
_GAIA_MAIL_SOURCE = "GAIA's own mail"

Payload = Mapping[str, object]


@dataclass(frozen=True)
class Verdict:
    """One judge's answer for one email, with what the call cost when the run measured it."""

    verdict: str
    reason: str
    cost_usd: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True)
class Row:
    """One email: today's filter, every judge, and what the user did."""

    raw: Payload
    current: str
    current_needs_you: bool
    judges: dict[str, Verdict]
    did: str
    engaged: bool
    ignored: bool
    has_todo: bool

    @property
    def from_gaia(self) -> bool:
        """GAIA's own mail, junk by code rule for today's filter and the later judges alike."""
        current = self.raw["current"]
        return isinstance(current, dict) and current.get("source") == _GAIA_MAIL_SOURCE

    @property
    def today_kind(self) -> str:
        return NEEDS_YOU if self.current_needs_you else _TODAY_KINDS.get(self.current, "none")

    @property
    def dispute(self) -> tuple[int, int]:
        """How much the judges and today's filter disagree: distinct verdicts, then needs-you balance."""
        votes = [self.today_kind, *(v.verdict for v in self.judges.values())]
        yes = sum(1 for vote in votes if vote == NEEDS_YOU)
        return len(set(votes)), -abs(2 * yes - len(votes))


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


def _raw_rows(data: Payload) -> list[Payload]:
    accounts = data["accounts"]
    assert isinstance(accounts, list)
    return [raw for account in accounts for raw in account["rows"]]


def _verdict(answer: Mapping[str, object]) -> Verdict:
    cost, tokens_in, tokens_out = (
        answer.get(k) for k in ("cost_usd", "input_tokens", "output_tokens")
    )
    return Verdict(
        str(answer["verdict"]),
        str(answer["reason"]),
        float(cost) if isinstance(cost, int | float) else None,
        tokens_in if isinstance(tokens_in, int) else None,
        tokens_out if isinstance(tokens_out, int) else None,
    )


def _judges_of(label: str, raw: Payload) -> dict[str, Verdict]:
    """Return a run's judges for one email: its one candidate, or one per model it asked."""
    judges = raw.get("judges")
    if isinstance(judges, dict):
        return {f"{label}, {model.split('/')[-1]}": _verdict(v) for model, v in judges.items()}
    candidate = raw["candidate"]
    assert isinstance(candidate, dict)
    return {label: _verdict(candidate)}


def _rows(base: Payload, runs: list[tuple[str, Payload]]) -> tuple[list[Row], list[str]]:
    by_run = [
        (label, {str(raw["message_id"]): _judges_of(label, raw) for raw in _raw_rows(data)})
        for label, data in runs
    ]
    names = list(dict.fromkeys(n for _, judged in by_run for js in judged.values() for n in js))
    rows: list[Row] = []
    for raw in _raw_rows(base):
        current, needs = _current(raw)
        founder = raw["founder"]
        assert isinstance(founder, dict)
        did, engaged, ignored = _did(founder)
        judges = {name: Verdict(_MISSING, "") for name in names}
        for _, judged in by_run:
            judges |= judged.get(str(raw["message_id"]), {})
        has_todo = bool(founder.get("todo"))
        rows.append(Row(raw, current, needs, judges, did, engaged, ignored, has_todo))
    rows.sort(key=lambda r: r.dispute, reverse=True)
    return rows, names


def _scoreboard(rows: list[Row], names: list[str]) -> list[tuple[str, list[int]]]:
    """Return one line per measure, today's filter first, then every judge."""

    def needs(row: Row, name: str) -> bool:
        return row.current_needs_you if name == TODAY else row.judges[name].verdict == NEEDS_YOU

    def kind(row: Row, name: str) -> str:
        return row.today_kind if name == TODAY else row.judges[name].verdict

    columns = [TODAY, *names]
    subsets = (
        ("Never-opened emails flagged needs you", [r for r in rows if r.ignored]),
        ("Replied-to or starred emails caught as needs you", [r for r in rows if r.engaged]),
        ("All emails marked needs you", rows),
        (
            "Emails on a thread today's filter made a todo for, marked needs you",
            [r for r in rows if r.has_todo],
        ),
    )
    lines = [
        (f"{label} (of {len(subset)})", [sum(1 for r in subset if needs(r, c)) for c in columns])
        for label, subset in subsets
    ]
    lines += [
        (verdict, [sum(1 for r in rows if kind(r, c) == verdict) for c in columns])
        for verdict in VERDICTS[1:]
    ]
    return lines


def _costs(rows: list[Row], names: list[str]) -> list[tuple[str, int, float, float, float]]:
    """Return, per judge whose run measured it: calls, mean tokens in and out, USD per 100 emails."""
    costs: list[tuple[str, int, float, float, float]] = []
    for name in names:
        calls = [r.judges[name] for r in rows if r.judges[name].input_tokens]
        priced = [v.cost_usd for v in calls if v.cost_usd is not None]
        if not calls or len(priced) != len(calls):
            continue
        mean_in = sum(v.input_tokens or 0 for v in calls) / len(calls)
        mean_out = sum(v.output_tokens or 0 for v in calls) / len(calls)
        costs.append((name, len(calls), mean_in, mean_out, sum(priced) / len(calls) * _PER_EMAILS))
    return costs


_STYLE = """
body{font:14px/1.45 -apple-system,Inter,sans-serif;margin:24px;color:#18181b}
h1{font-size:20px}table{border-collapse:collapse;width:100%;margin-bottom:24px}
td,th{border-bottom:1px solid #e4e4e7;padding:6px 8px;vertical-align:top;text-align:left}
th{background:#f4f4f5;position:sticky;top:0}
.k{color:#52525b}.small{color:#71717a;font-size:12px}.n{text-align:right}
.snip{color:#52525b;font-size:12px;display:-webkit-box;-webkit-line-clamp:2;
-webkit-box-orient:vertical;overflow:hidden;max-width:420px}
.needs_you{color:#b91c1c}.cold_pitch{color:#a16207}
"""


def _cell(verdict: Verdict) -> str:
    return (
        f"<td><b class={escape(verdict.verdict)}>{escape(verdict.verdict)}</b>"
        f"<div class=small>{escape(verdict.reason)}</div></td>"
    )


def _email_cells(r: Row) -> str:
    return (
        f"<td>{escape(str(r.raw['from']))}"
        f"<div class=small>emailed them {r.raw['sender_written_to']}x</div></td>"
        f"<td>{escape(str(r.raw['subject']))}<div class=snip>{escape(str(r.raw['snippet']))}</div></td>"
    )


def _header(names: list[str], *, lead: str, tail: str) -> str:
    judges = "".join(f"<th>{escape(n)}</th>" for n in names)
    return f"<tr>{lead}<th>Sender</th><th>Subject</th><th>{TODAY}</th>{judges}{tail}</tr>"


def render(base: Payload, runs: list[tuple[str, Payload]]) -> str:
    """Return the whole HTML page for the runs."""
    rows, names = _rows(base, runs)
    sample = [r for r in rows if not r.from_gaia]
    sample_rows = "".join(
        f"<tr><td>{i}</td>{_email_cells(r)}<td>{escape(r.current)}</td>"
        + "".join(_cell(r.judges[n]) for n in names)
        + "<td>needs you / FYI / junk / cold pitch</td></tr>"
        for i, r in enumerate(sample[:HAND_SAMPLE_SIZE], 1)
    )
    board = "".join(
        f"<tr><td class=k>{escape(label)}</td>"
        + "".join(f"<td class=n>{v}</td>" for v in values)
        + "</tr>"
        for label, values in _scoreboard(rows, names)
    )
    costs = "".join(
        f"<tr><td>{escape(name)}</td><td class=n>{calls}</td><td class=n>{tin:,.0f}</td>"
        f"<td class=n>{tout:,.0f}</td><td class=n>${usd:.4f}</td></tr>"
        for name, calls, tin, tout, usd in _costs(rows, names)
    )
    last = runs[-1][1]
    lessons = last["lessons"]
    sources = last["lesson_sources"]
    assert isinstance(lessons, list) and isinstance(sources, dict)
    lesson_items = "".join(f"<li>{escape(str(lesson))}</li>" for lesson in lessons)
    body = "".join(
        f"<tr><td>{escape(str(r.raw['date'])[:16])}</td>{_email_cells(r)}"
        f"<td>{escape(r.current)}</td>"
        + "".join(_cell(r.judges[n]) for n in names)
        + f"<td>{escape(r.did)}</td></tr>"
        for r in rows
    )
    meta = (
        f"{len(rows)} emails from the last {base['days']} days to {last['window_end']}. Every judge "
        f"reads the full memory profile ({last['profile_chars']} chars; today's filter sees "
        f"{last['profile_clipped_chars']}) and the {last['sent_correspondents']} addresses written "
        "to in 90 days. Round 2 adds lessons and a stricter needs you; round 3 adds the thread "
        "facts, puts the lessons above every default and drops the quota exception. GAIA's own "
        "mail is junk by code rule in rounds 2 and 3."
    )
    columns = "".join(f"<th class=n>{escape(c)}</th>" for c in (TODAY, *names))
    return (
        "<!doctype html><meta charset=utf-8><title>Email judgment replay</title>"
        f"<style>{_STYLE}</style><h1>Email judgment replay</h1><p class=small>{escape(meta)}</p>"
        f"<h2>Mark these {HAND_SAMPLE_SIZE} by hand</h2><p class=small>The emails where today's "
        "filter and the judges disagree most. Your call in the last column is the ground truth "
        "the next round is scored on.</p><table>"
        + _header(names, lead="<th>#</th>", tail="<th>Your call</th>")
        + f"{sample_rows}</table><h2>Scoreboard</h2><table><tr><th>Measure</th>{columns}</tr>"
        f"{board}</table><h2>Cost per model, from real token usage</h2><table><tr><th>Judge</th>"
        "<th class=n>Calls</th><th class=n>Mean tokens in</th><th class=n>Mean tokens out</th>"
        f"<th class=n>USD per {_PER_EMAILS} emails</th></tr>{costs}</table>"
        f"<h2>{len(lessons)} lessons round 3 reads</h2><p class=small>Written by the model from "
        "days 15 to 60 before the window end, never the replayed window: "
        f"{sources['engaged']} emails replied to or starred, {sources['ignored_senders']} "
        f"senders never answered.</p><ol>{lesson_items}</ol><h2>Every email, most disputed "
        "first</h2><table>"
        + _header(names, lead="<th>Date</th>", tail="<th>What you did</th>")
        + f"{body}</table>"
    )


def load(path: Path) -> Payload:
    """Read the replay's JSON from its saved stdout; raise when the marker line is missing."""
    for line in path.read_text().splitlines():
        if line.startswith(MARKER):
            return json.loads(line[len(MARKER) :])
    raise ValueError(f"no {MARKER.strip()} line in {path}")


if __name__ == "__main__":
    target, base_path, *labelled = sys.argv[1:]
    runs = [(label, load(Path(path))) for label, _, path in (a.partition("=") for a in labelled)]
    Path(target).write_text(render(load(Path(base_path)), runs))
