"""Text waterfall analyzer for eval journals and Postgres conversations.

Prints exact interval unions, overlap savings, unattributed critical-path gaps,
TTFT/TTFA milestones, cache hits and prefix changes, and cost/time by lane.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .wire_meter import WirePrice

if TYPE_CHECKING:
    from psycopg import Cursor

BAR_WIDTH = 48
GAP_THRESHOLD_MS = 150
_OFF_PATH_AGENTS = frozenset({"follow_up_actions", "chatbot", "reaction_ack"})


@dataclass(frozen=True)
class Span:
    """One timed LLM/tool call on a relative millisecond axis."""

    label: str
    phase: str
    start_ms: int
    end_ms: int
    ttft_ms: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    usd: float = 0.0
    prefix: str = ""
    off_critical_path: bool = False
    detail: str = ""

    @property
    def duration_ms(self) -> int:
        return max(self.end_ms - self.start_ms, 0)


@dataclass(frozen=True)
class Milestone:
    """One user-visible or runtime event on the same millisecond axis."""

    at_ms: int
    label: str


@dataclass(frozen=True)
class IntervalStats:
    """Exact wall, overlap, and gap breakdown for one set of spans."""

    wall_ms: int
    union_busy_ms: int
    sum_span_ms: int
    overlap_saved_ms: int
    overlap_ratio: float
    gaps: tuple[tuple[int, int], ...]
    gap_total_ms: int
    ttfa_ms: int | None
    total_usd: float
    total_in: int
    total_cached: int
    total_out: int
    total_reasoning: int


@dataclass(frozen=True)
class CaseTrace:
    """Normalized trace ready for rendering regardless of source (journal or Postgres)."""

    name: str
    wall_ms: int
    status: str = ""
    spans: tuple[Span, ...] = ()
    milestones: tuple[Milestone, ...] = ()
    approx_serial: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def _merge_intervals(intervals: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    ordered = sorted((max(a, 0), max(b, a)) for a, b in intervals if b > a)
    if not ordered:
        return []
    merged: list[tuple[int, int]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def compute_stats(
    spans: Sequence[Span],
    wall_ms: int,
    milestones: Sequence[Milestone] = (),
    gap_threshold_ms: int = GAP_THRESHOLD_MS,
) -> IntervalStats:
    """Compute exact interval union, overlap savings, and critical-path gaps."""
    on_path = [s for s in spans if not s.off_critical_path]
    effective_wall = max(wall_ms, max((s.end_ms for s in on_path), default=0))
    merged = _merge_intervals((s.start_ms, s.end_ms) for s in on_path)
    union_busy = sum(end - start for start, end in merged)
    sum_span = sum(s.duration_ms for s in on_path)
    overlap_saved = max(sum_span - union_busy, 0)
    overlap_ratio = round(sum_span / union_busy, 2) if union_busy > 0 else 1.0

    gaps: list[tuple[int, int]] = []
    cursor = 0
    for start, end in merged:
        if start - cursor >= gap_threshold_ms:
            gaps.append((cursor, start))
        cursor = max(cursor, end)
    if effective_wall - cursor >= gap_threshold_ms:
        gaps.append((cursor, effective_wall))

    ttfa = min(
        (m.at_ms for m in milestones if "ack:" in m.label or "reply:" in m.label),
        default=None,
    )
    return IntervalStats(
        wall_ms=effective_wall,
        union_busy_ms=union_busy,
        sum_span_ms=sum_span,
        overlap_saved_ms=overlap_saved,
        overlap_ratio=overlap_ratio,
        gaps=tuple(gaps),
        gap_total_ms=sum(b - a for a, b in gaps),
        ttfa_ms=ttfa,
        total_usd=sum(s.usd for s in spans),
        total_in=sum(s.input_tokens for s in spans),
        total_cached=sum(s.cached_tokens for s in spans),
        total_out=sum(s.output_tokens for s in spans),
        total_reasoning=sum(s.reasoning_tokens for s in spans),
    )


def _fmt_ms(ms: int) -> str:
    return f"{ms / 1000:.2f}s" if abs(ms) >= 1000 else f"{ms}ms"


def _fmt_delta_ms(ms: int) -> str:
    if ms > 0:
        return f"+{_fmt_ms(ms)}"
    if ms < 0:
        return f"-{_fmt_ms(-ms)}"
    return "0ms"


def _bar(start_ms: int, end_ms: int, wall_ms: int, ttft_ms: int = 0) -> str:
    if wall_ms <= 0:
        return " " * BAR_WIDTH
    lo = min(int(start_ms / wall_ms * BAR_WIDTH), BAR_WIDTH - 1)
    hi = max(lo + 1, min(round(end_ms / wall_ms * BAR_WIDTH), BAR_WIDTH))
    chars = [" "] * BAR_WIDTH
    ttft_hi = lo
    if ttft_ms > 0:
        ttft_hi = min(hi, max(lo, int((start_ms + ttft_ms) / wall_ms * BAR_WIDTH)))
    for i in range(lo, hi):
        chars[i] = "░" if i < ttft_hi else "█"
    return "".join(chars)


def _phase_for_wire(call: dict[str, Any]) -> tuple[str, bool]:
    path = str(call.get("path") or "")
    model = str(call.get("model") or "")
    if "/embeddings" in path:
        return "embed", False
    if "/decisions" in path:
        return "aux", True
    if "gpt-5.6-luna" in model:
        return "comms", False
    if "gpt-6-luna" in model:
        return "worker", False
    if "gemini" in model:
        return "memory", True
    return "llm", False


def _estimate_wire_usd(call: dict[str, Any], prices: dict[str, WirePrice] | None) -> float:
    if call.get("usd"):
        return float(call["usd"])
    if not prices:
        return 0.0
    model = str(call.get("model") or "")
    price = prices.get(model) or prices.get(model.rpartition("/")[2])
    if price is None:
        return 0.0
    inp = int(call.get("input") or 0)
    cached = int(call.get("cached") or 0)
    written = int(call.get("written") or 0)
    w12 = int(call.get("written_12h") or 0)
    out = int(call.get("output") or 0)
    plain = max(inp - cached - written, 0)
    long = bool(price.long_above) and inp > price.long_above
    cost_in = (
        plain * price.input
        + cached * price.cached
        + (written - w12) * price.written
        + w12 * price.written_12h
    ) * (price.long_input_x if long else 1.0)
    cost_out = out * price.output * (price.long_output_x if long else 1.0)
    return (cost_in + cost_out) / 1_000_000


def trace_from_journal_row(
    row: dict[str, Any], prices: dict[str, WirePrice] | None = None
) -> CaseTrace:
    """Convert one journal.jsonl row into a CaseTrace (handles legacy rows without start_ms)."""
    each = list((row.get("wire") or {}).get("each") or [])
    has_start = any("start_ms" in c for c in each)
    approx_serial = bool(each) and not has_start
    spans: list[Span] = []
    cursor = 0
    for c in each:
        ms = int(c.get("ms") or 0)
        start = int(c.get("start_ms") or 0) if has_start else cursor
        end = start + ms
        if approx_serial:
            cursor = end
        phase, off_path = _phase_for_wire(c)
        status = int(c.get("status") or 200)
        model = str(c.get("model") or "?").rpartition("/")[2]
        label = f"{phase}:{model}" + (f" [{status}]" if status >= 400 else "")
        spans.append(
            Span(
                label=label,
                phase=phase,
                start_ms=start,
                end_ms=end,
                ttft_ms=int(c.get("ttft_ms") or 0),
                input_tokens=int(c.get("input") or 0),
                cached_tokens=int(c.get("cached") or 0),
                output_tokens=int(c.get("output") or 0),
                reasoning_tokens=int(c.get("reasoning") or 0),
                usd=_estimate_wire_usd(c, prices),
                prefix=str(c.get("prefix") or ""),
                off_critical_path=off_path,
                detail=f"tools={c.get('tools', 0)}",
            )
        )
    wall_ms = int(float(row.get("duration_s") or 0.0) * 1000)
    return CaseTrace(
        name=str(row.get("case_id") or "?"),
        wall_ms=wall_ms,
        status=str(row.get("status") or ""),
        spans=tuple(spans),
        approx_serial=approx_serial,
    )


def _timeline_rows(trace: CaseTrace, stats: IntervalStats) -> list[tuple[int, str]]:
    """Build ordered (sort_ms, formatted_line) rows for spans, milestones, and gaps."""
    rows: list[tuple[int, str]] = []
    seen_prefixes: dict[str, str] = {}
    for s in sorted(trace.spans, key=lambda x: (x.start_ms, x.end_ms)):
        bar = _bar(s.start_ms, s.end_ms, stats.wall_ms, s.ttft_ms)
        cache_pct = f"{100 * s.cached_tokens / s.input_tokens:3.0f}%" if s.input_tokens else "  - "
        prefix_note = ""
        if s.prefix and s.phase in ("comms", "worker"):
            prev = seen_prefixes.get(s.phase)
            if prev is not None and prev != s.prefix:
                prefix_note = " *CACHE_BUST*"
            seen_prefixes[s.phase] = s.prefix
        ttft_col = _fmt_ms(s.ttft_ms) if s.ttft_ms else "   -"
        off_mark = " (bg)" if s.off_critical_path else ""
        line = (
            f"  {_fmt_ms(s.start_ms):>6} |{bar}| {_fmt_ms(s.duration_ms):>6} "
            f"ttft={ttft_col:>6} in={s.input_tokens:>6} ca={cache_pct} "
            f"out={s.output_tokens:>4} ${s.usd:.5f}  {s.label}{off_mark}{prefix_note}"
        )
        rows.append((s.start_ms, line))

    for g_start, g_end in stats.gaps:
        bar = _bar(g_start, g_end, stats.wall_ms).replace("█", "·")
        rows.append(
            (
                g_start,
                f"  {_fmt_ms(g_start):>6} |{bar}| {_fmt_ms(g_end - g_start):>6} "
                f"          [gap / tools / queue / db]",
            )
        )

    for m in trace.milestones:
        pos = min(int(m.at_ms / stats.wall_ms * BAR_WIDTH), BAR_WIDTH - 1) if stats.wall_ms else 0
        bar = " " * pos + "◆" + " " * (BAR_WIDTH - pos - 1)
        rows.append((m.at_ms, f"  {_fmt_ms(m.at_ms):>6} |{bar}|        MILESTONE  {m.label}"))

    rows.sort(key=lambda item: item[0])
    return rows


def _phase_breakdown(trace: CaseTrace) -> list[str]:
    totals: dict[str, dict[str, float]] = {}
    for s in trace.spans:
        slot = totals.setdefault(s.phase, {"calls": 0, "ms": 0, "usd": 0.0, "in": 0, "ca": 0})
        slot["calls"] += 1
        slot["ms"] += s.duration_ms
        slot["usd"] += s.usd
        slot["in"] += s.input_tokens
        slot["ca"] += s.cached_tokens
    all_usd = sum(v["usd"] for v in totals.values())
    lines = ["  PHASE     CALLS   SUM_TIME      USD  SHARE  CACHE%"]
    for phase, d in sorted(totals.items(), key=lambda kv: (-kv[1]["usd"], -kv[1]["ms"])):
        share = f"{100 * d['usd'] / all_usd:4.1f}%" if all_usd > 0 else "  -  "
        cache = f"{100 * d['ca'] / d['in']:4.1f}%" if d["in"] > 0 else "  -  "
        lines.append(
            f"  {phase:<9} {int(d['calls']):>5} {_fmt_ms(int(d['ms'])):>10} "
            f"${d['usd']:.5f}  {share}  {cache}"
        )
    return lines


def render_case_waterfall(trace: CaseTrace, gap_threshold_ms: int = GAP_THRESHOLD_MS) -> str:
    """Render one case's complete ASCII waterfall, overlap summary, and phase breakdown."""
    stats = compute_stats(trace.spans, trace.wall_ms, trace.milestones, gap_threshold_ms)
    ca_pct = f"{100 * stats.total_cached / stats.total_in:.1f}%" if stats.total_in else "n/a"
    reas_pct = f"{100 * stats.total_reasoning / stats.total_out:.1f}%" if stats.total_out else "n/a"
    approx_note = " [approx-serial: journal predates start_ms]" if trace.approx_serial else ""
    ttfa_str = _fmt_ms(stats.ttfa_ms) if stats.ttfa_ms is not None else "n/a"
    header = [
        f"=== WATERFALL: {trace.name} ({trace.status or 'trace'}){approx_note} ===",
        f"  wall={_fmt_ms(stats.wall_ms)}  busy_union={_fmt_ms(stats.union_busy_ms)}  "
        f"sum_spans={_fmt_ms(stats.sum_span_ms)}  overlap_saved={_fmt_ms(stats.overlap_saved_ms)} "
        f"({stats.overlap_ratio:.2f}x)  gaps={_fmt_ms(stats.gap_total_ms)}  ttfa={ttfa_str}",
        f"  usd=${stats.total_usd:.5f}  in={stats.total_in:,} (ca {ca_pct})  "
        f"out={stats.total_out:,} (reas {reas_pct})",
        f"  {'START':>6} |0s{' ' * (BAR_WIDTH - 2 - len(_fmt_ms(stats.wall_ms)))}{_fmt_ms(stats.wall_ms)}| {'DUR':>6}",
    ]
    body = [line for _, line in _timeline_rows(trace, stats)]
    return "\n".join([*header, *body, "", *_phase_breakdown(trace)])


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(len(ordered) * pct))
    return ordered[idx]


def summarize_traces(
    label: str, traces: Sequence[CaseTrace], gap_threshold_ms: int = GAP_THRESHOLD_MS
) -> dict[str, Any]:
    """Aggregate latency, overlap, gaps, tokens, and USD across many traces."""
    n = len(traces)
    if n == 0:
        return {"label": label, "cases": 0}
    all_stats = [compute_stats(t.spans, t.wall_ms, t.milestones, gap_threshold_ms) for t in traces]
    by_phase: dict[str, dict[str, float]] = {}
    for t in traces:
        for s in t.spans:
            d = by_phase.setdefault(s.phase, {"calls": 0, "ms": 0, "usd": 0.0})
            d["calls"] += 1
            d["ms"] += s.duration_ms
            d["usd"] += s.usd
    walls = [s.wall_ms for s in all_stats]
    return {
        "label": label,
        "cases": n,
        "passed": sum(1 for t in traces if t.status == "passed"),
        "p50_ms": int(_percentile(walls, 0.5)),
        "p90_ms": int(_percentile(walls, 0.9)),
        "avg_wall_ms": int(sum(walls) / n),
        "avg_busy_ms": int(sum(s.union_busy_ms for s in all_stats) / n),
        "avg_overlap_ms": int(sum(s.overlap_saved_ms for s in all_stats) / n),
        "avg_gap_ms": int(sum(s.gap_total_ms for s in all_stats) / n),
        "avg_usd": sum(s.total_usd for s in all_stats) / n,
        "avg_in": sum(s.total_in for s in all_stats) / n,
        "by_phase": {
            p: {
                "calls_per_case": d["calls"] / n,
                "ms_per_case": d["ms"] / n,
                "usd_per_case": d["usd"] / n,
            }
            for p, d in sorted(by_phase.items(), key=lambda kv: -kv[1]["usd"])
        },
    }


def render_run_summary(
    label: str,
    traces: Sequence[CaseTrace],
    top: int = 3,
    sort_by: str = "wall",
) -> str:
    """Render aggregate timing/overlap/cost summary plus top-N individual waterfalls."""
    agg = summarize_traces(label, traces)
    if not agg["cases"]:
        return f"=== WATERFALL SUMMARY: {label} (0 cases) ==="
    lines = [
        f"=== WATERFALL SUMMARY: {label} ({agg['passed']}/{agg['cases']} passed) ===",
        f"  wall: p50={_fmt_ms(agg['p50_ms'])}  p90={_fmt_ms(agg['p90_ms'])}  "
        f"avg={_fmt_ms(agg['avg_wall_ms'])}",
        f"  avg_busy_union={_fmt_ms(agg['avg_busy_ms'])}  "
        f"avg_overlap_saved={_fmt_ms(agg['avg_overlap_ms'])}  "
        f"avg_gaps/tools={_fmt_ms(agg['avg_gap_ms'])}",
        f"  avg_usd=${agg['avg_usd']:.5f}  avg_in={agg['avg_in']:,.0f}",
        "  PHASE     CALLS/C   SUM_MS/C      USD/C",
    ]
    for p, d in agg["by_phase"].items():
        lines.append(
            f"  {p:<9} {d['calls_per_case']:>7.2f} {_fmt_ms(int(d['ms_per_case'])):>10} "
            f"${d['usd_per_case']:.5f}"
        )
    if top > 0:
        key_fn = {
            "wall": lambda t: compute_stats(t.spans, t.wall_ms, t.milestones).wall_ms,
            "usd": lambda t: compute_stats(t.spans, t.wall_ms, t.milestones).total_usd,
            "gaps": lambda t: compute_stats(t.spans, t.wall_ms, t.milestones).gap_total_ms,
        }.get(sort_by, lambda t: t.wall_ms)
        chosen = sorted(traces, key=key_fn, reverse=True)[:top]
        for t in chosen:
            lines.append("")
            lines.append(render_case_waterfall(t))
    return "\n".join(lines)


def render_compare_waterfall(
    base_label: str,
    base_traces: Sequence[CaseTrace],
    exp_label: str,
    exp_traces: Sequence[CaseTrace],
) -> str:
    """Render side-by-side average timing, overlap, gaps, and cost per phase."""
    shared = {t.name for t in base_traces} & {t.name for t in exp_traces}
    filtered = bool(shared) and (len(shared) != len(base_traces) or len(shared) != len(exp_traces))
    if shared:
        base_cmp = [t for t in base_traces if t.name in shared]
        exp_cmp = [t for t in exp_traces if t.name in shared]
    else:
        base_cmp = list(base_traces)
        exp_cmp = list(exp_traces)
    b = summarize_traces(base_label, base_cmp)
    e = summarize_traces(exp_label, exp_cmp)
    if not b["cases"] or not e["cases"]:
        return "Nothing to compare (one side has 0 traces)."
    counts = (
        f"matched={len(shared)} of {len(base_traces)} vs {len(exp_traces)}"
        if filtered
        else f"{b['cases']} vs {e['cases']}"
    )
    lines = [
        f"=== WATERFALL COMPARE: {base_label} vs {exp_label} ({counts}) ===",
        f"  metric          {base_label:>14}  {exp_label:>14}   delta",
        f"  pass            {b['passed']:>11}/{b['cases']:<2}  {e['passed']:>11}/{e['cases']:<2}",
        f"  p50 wall        {_fmt_ms(b['p50_ms']):>14}  {_fmt_ms(e['p50_ms']):>14}   "
        f"{_fmt_delta_ms(e['p50_ms'] - b['p50_ms'])}",
        f"  p90 wall        {_fmt_ms(b['p90_ms']):>14}  {_fmt_ms(e['p90_ms']):>14}   "
        f"{_fmt_delta_ms(e['p90_ms'] - b['p90_ms'])}",
        f"  avg busy union  {_fmt_ms(b['avg_busy_ms']):>14}  {_fmt_ms(e['avg_busy_ms']):>14}",
        f"  avg overlap     {_fmt_ms(b['avg_overlap_ms']):>14}  {_fmt_ms(e['avg_overlap_ms']):>14}",
        f"  avg gaps/tools  {_fmt_ms(b['avg_gap_ms']):>14}  {_fmt_ms(e['avg_gap_ms']):>14}",
        f"  avg USD/case    ${b['avg_usd']:>13.5f}  ${e['avg_usd']:>13.5f}   "
        f"{100 * (e['avg_usd'] - b['avg_usd']) / max(b['avg_usd'], 1e-9):+.1f}%",
        f"  avg in/case     {b['avg_in']:>14,.0f}  {e['avg_in']:>14,.0f}   "
        f"{100 * (e['avg_in'] - b['avg_in']) / max(b['avg_in'], 1):+.1f}%",
    ]
    phases = sorted(set(b["by_phase"]) | set(e["by_phase"]))
    lines.append("\n  PHASE USD/CASE (SUM_MS/CASE):")
    for p in phases:
        bd = b["by_phase"].get(p, {"usd_per_case": 0.0, "ms_per_case": 0.0})
        ed = e["by_phase"].get(p, {"usd_per_case": 0.0, "ms_per_case": 0.0})
        lines.append(
            f"    {p:<10} ${bd['usd_per_case']:.5f} ({_fmt_ms(int(bd['ms_per_case'])):>6}) -> "
            f"${ed['usd_per_case']:.5f} ({_fmt_ms(int(ed['ms_per_case'])):>6})"
        )
    return "\n".join(lines)


def load_journal_traces(
    path: Path, prices: dict[str, WirePrice] | None = None, case_filter: str | None = None
) -> list[CaseTrace]:
    """Load traces from a journal.jsonl file."""
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    if case_filter:
        rows = [r for r in rows if r.get("case_id") == case_filter]
    return [trace_from_journal_row(r, prices) for r in rows]


def _phase_for_agent(agent_name: str) -> tuple[str, bool]:
    if agent_name == "comms_agent":
        return "comms", False
    if agent_name in ("executor_agent", "workflow_agent"):
        return "worker", False
    if agent_name == "embedding":
        return "embed", False
    if agent_name.startswith("memory:"):
        return "memory", True
    if agent_name in _OFF_PATH_AGENTS:
        return "aux", True
    return agent_name[:9], False


def load_db_traces(
    db_url: str,
    *,
    conversation_id: str | None = None,
    since: str | None = None,
    top: int = 5,
) -> list[CaseTrace]:
    """Load real timestamped conversation traces from Postgres (conversation_entries + llm_calls)."""
    import psycopg  # local import so journal-only callers never require DB driver

    conn = psycopg.connect(db_url)
    try:
        cur = conn.cursor()
        if conversation_id:
            conv_ids = [conversation_id]
        else:
            since_val = since or "1970-01-01T00:00:00+00:00"
            cur.execute(
                """
                SELECT conversation_id, max(at) - min(at) AS wall
                FROM conversation_entries
                WHERE at >= %s
                GROUP BY conversation_id
                ORDER BY wall DESC
                LIMIT %s
                """,
                (since_val, top),
            )
            conv_ids = [r[0] for r in cur.fetchall()]
        traces: list[CaseTrace] = []
        for cid in conv_ids:
            traces.append(_load_one_db_trace(cur, cid))
        return traces
    finally:
        conn.close()


def _ms_since(t0: datetime, ts: datetime) -> int:
    return max(int((ts - t0).total_seconds() * 1000), 0)


def _load_one_db_trace(cur: Cursor[tuple[Any, ...]], cid: str) -> CaseTrace:
    cur.execute(
        """
        SELECT seq, kind, at, coalesce(text, '')
        FROM conversation_entries
        WHERE conversation_id = %s
        ORDER BY at, seq
        """,
        (cid,),
    )
    entries = cur.fetchall()
    cur.execute(
        """
        SELECT agent_name, model_requested, created_at, coalesce(duration_ms, 0),
               input_tokens, cached_tokens, output_tokens, reasoning_tokens,
               coalesce(cost_usd, 0)
        FROM llm_calls
        WHERE conversation_id = %s
        ORDER BY created_at
        """,
        (cid,),
    )
    calls = cur.fetchall()
    times = [e[2] for e in entries] + [c[2] for c in calls]
    if not times:
        return CaseTrace(name=cid, wall_ms=0, status="empty")
    t0 = min(times)
    milestones: list[Milestone] = []
    answer_end_ms = 0
    for seq, kind, at, text in entries:
        at_ms = _ms_since(t0, at)
        snippet = text.replace("\n", " ").strip()[:55]
        if kind == "user_message":
            milestones.append(Milestone(at_ms, f"user#{seq}: {snippet!r}"))
        elif kind == "reply" and snippet:
            tag = "ack" if at_ms < answer_end_ms or seq <= 5 else "reply"
            milestones.append(Milestone(at_ms, f"{tag}: {snippet!r}"))
            answer_end_ms = max(answer_end_ms, at_ms)
        elif kind in ("work_started", "work_finished"):
            milestones.append(Milestone(at_ms, kind))
            answer_end_ms = max(answer_end_ms, at_ms)

    spans: list[Span] = []
    for agent, model, created_at, dur_ms, inp, ca, out, reas, usd in calls:
        end_ms = _ms_since(t0, created_at)
        dur = int(dur_ms or 0)
        start_ms = max(end_ms - dur, 0)
        phase, off_path = _phase_for_agent(str(agent))
        short_model = str(model or "?").rpartition("/")[2]
        spans.append(
            Span(
                label=f"{agent}:{short_model}",
                phase=phase,
                start_ms=start_ms,
                end_ms=end_ms,
                input_tokens=int(inp or 0),
                cached_tokens=int(ca or 0),
                output_tokens=int(out or 0),
                reasoning_tokens=int(reas or 0),
                usd=float(usd or 0.0),
                off_critical_path=off_path,
            )
        )
    wall_ms = max(
        answer_end_ms,
        max((s.end_ms for s in spans if not s.off_critical_path), default=0),
    )
    return CaseTrace(
        name=cid,
        wall_ms=wall_ms,
        status="postgres",
        spans=tuple(spans),
        milestones=tuple(milestones),
    )
