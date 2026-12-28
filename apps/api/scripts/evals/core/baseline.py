"""Compare a finished run against the suite's recorded baseline.

The baseline files existed and nothing ever read them for a verdict, so a run
produced a number floating in space and a regression shipped silently. This is
the comparison: it answers "did this change make it worse", which is the only
question an eval suite exists to answer.

Re-baselining is deliberate (--rebaseline). A baseline that updates itself
absorbs every regression it was meant to catch.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
import json
from pathlib import Path
from typing import Any

from .journal import RunJournal, RunMeta

BASELINES_DIR = Path(__file__).resolve().parent.parent / "baselines"

# Pass rates move on their own: the agent is non-deterministic and providers
# drift. This is the drop that means something rather than noise.
REGRESSION_MARGIN = 0.05

# Cost, latency, prompt-cache, and call-count budgets for live eval runs.
# Exceeding any of these against a recorded baseline fails `evals run` / `compare`.
COST_REGRESSION_FACTOR = 1.15
MEDIAN_LATENCY_REGRESSION_FACTOR = 1.25
P90_LATENCY_REGRESSION_FACTOR = 1.30
CACHE_HIT_DROP_MARGIN_PP = 5.0
AVG_CALLS_REGRESSION_FACTOR = 1.15

# Below this many graded cases a rate is an anecdote, so a "drop" is one case
# flipping. Reported, never failed on.
MIN_CASES_FOR_VERDICT = 8


@dataclass
class Comparison:
    suite: str
    accuracy: float
    graded: int
    errored: int
    baseline_accuracy: float | None
    baseline_run: str = ""
    per_category: dict[str, tuple[int, int]] = field(default_factory=dict)
    metrics: dict[str, float] = field(default_factory=dict)
    baseline_metrics: dict[str, float] = field(default_factory=dict)
    regressions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    provisional: str = ""
    """Why the recorded baseline is not a trustworthy reference point, if it isn't.

    A baseline is a claim about the agent, so it is only as good as the stack the
    run was made against. Every baseline on disk today was recorded from a native
    API with no JuiceFS mount — an agent with no working file ops, sandbox or
    artifact streaming — which makes a later comparison report an improvement
    that is really just a working stack. Recording the reason keeps that visible
    at the moment of comparison instead of in someone's memory.
    """

    @property
    def ok(self) -> bool:
        return not self.regressions

    @property
    def delta(self) -> float | None:
        if self.baseline_accuracy is None:
            return None
        return self.accuracy - self.baseline_accuracy

    def render(self) -> str:
        lines = ["", "=" * 74]
        if self.baseline_accuracy is None:
            lines += [
                f"BASELINE  {self.suite}: none recorded — run with --rebaseline to set one",
                "=" * 74,
                f"  this run: {self.accuracy:.1%} over {self.graded} graded",
            ]
            return "\n".join(lines + [""])
        arrow = "▲" if (self.delta or 0) >= 0 else "▼"
        if self.provisional:
            headline = "PROVISIONAL BASELINE"
        else:
            headline = "REGRESSION" if self.regressions else "BASELINE OK"
        lines.append(
            f"{headline}  {self.suite}: {self.accuracy:.1%} vs {self.baseline_accuracy:.1%} "
            f"{arrow} {abs(self.delta or 0):.1%}"
        )
        lines.append("=" * 74)
        if self.provisional:
            lines.append(f"  ⚠ this comparison means little: {self.provisional}")
        lines.append(
            f"  graded {self.graded} · errored {self.errored} · baseline from {self.baseline_run}"
        )
        if summary := _format_metrics(self.metrics):
            lines.append(f"  metrics: {summary}")
        for regression in self.regressions:
            lines.append(f"  ▼ {regression}")
        for note in self.notes:
            lines.append(f"    {note}")
        return "\n".join(lines + [""])


def _format_metrics(metrics: dict[str, float]) -> str:
    specs = (
        ("cost_per_100k_usd", "${:.2f}/100k"),
        ("cache_hit_pct", "cache {:.1f}%"),
        ("median_s", "p50 {:.2f}s"),
        ("p90_s", "p90 {:.2f}s"),
        ("avg_llm_calls", "{:.2f} calls/case"),
    )
    return " · ".join(fmt.format(metrics[key]) for key, fmt in specs if key in metrics)


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int((len(sorted_vals) - 1) * pct)))
    return sorted_vals[idx]


def _efficiency_metrics(records: list[dict[str, Any]]) -> dict[str, float]:
    """Compute cost, latency, cache hit rate, and LLM call count across graded records."""
    graded = [r for r in records if r.get("status") in GRADED_STATUSES]
    if not graded:
        return {}
    metrics: dict[str, float] = {}
    durations = sorted(
        float(r["duration_s"])
        for r in graded
        if isinstance(r.get("duration_s"), int | float) and float(r["duration_s"]) > 0
    )
    if durations:
        metrics["median_s"] = round(_percentile(durations, 0.50), 2)
        metrics["p90_s"] = round(_percentile(durations, 0.90), 2)
    wired = [r["wire"] for r in graded if isinstance(r.get("wire"), dict)]
    if wired:
        total_usd = sum(float(w.get("usd", 0.0) or 0.0) for w in wired)
        total_in = sum(int(w.get("input", 0) or 0) for w in wired)
        total_cached = sum(int(w.get("cached", 0) or 0) for w in wired)
        total_calls = sum(int(w.get("calls", 0) or 0) for w in wired)
        if total_usd > 0:
            metrics["cost_per_100k_usd"] = round((total_usd / len(wired)) * 100_000, 2)
        if total_in > 0:
            metrics["cache_hit_pct"] = round((total_cached / total_in) * 100.0, 2)
        if total_calls > 0:
            metrics["avg_llm_calls"] = round(total_calls / len(wired), 2)
    return metrics


def _compare_efficiency(
    current: dict[str, float], stored: dict[str, float], regressions: list[str]
) -> None:
    """Flag cost, latency, prompt-cache, or call-count regressions against a frozen baseline."""
    if not stored:
        return
    base_cost = stored.get("cost_per_100k_usd")
    cur_cost = current.get("cost_per_100k_usd")
    if base_cost and cur_cost and cur_cost > base_cost * COST_REGRESSION_FACTOR:
        regressions.append(
            f"cost ${cur_cost:.2f}/100k exceeded baseline ${base_cost:.2f}/100k "
            f"(+{((cur_cost / base_cost) - 1):.0%}, max +{(COST_REGRESSION_FACTOR - 1):.0%})"
        )
    base_cache = stored.get("cache_hit_pct")
    cur_cache = current.get("cache_hit_pct")
    if (
        base_cache is not None
        and cur_cache is not None
        and cur_cache < base_cache - CACHE_HIT_DROP_MARGIN_PP
    ):
        regressions.append(
            f"prompt cache hit {cur_cache:.1f}% dropped below baseline {base_cache:.1f}% "
            f"(max drop {CACHE_HIT_DROP_MARGIN_PP:.1f}pp)"
        )
    base_p50 = stored.get("median_s")
    cur_p50 = current.get("median_s")
    if base_p50 and cur_p50 and cur_p50 > base_p50 * MEDIAN_LATENCY_REGRESSION_FACTOR:
        regressions.append(
            f"median latency {cur_p50:.2f}s exceeded baseline {base_p50:.2f}s "
            f"(+{((cur_p50 / base_p50) - 1):.0%}, max +{(MEDIAN_LATENCY_REGRESSION_FACTOR - 1):.0%})"
        )
    base_p90 = stored.get("p90_s")
    cur_p90 = current.get("p90_s")
    if base_p90 and cur_p90 and cur_p90 > base_p90 * P90_LATENCY_REGRESSION_FACTOR:
        regressions.append(
            f"p90 latency {cur_p90:.2f}s exceeded baseline {base_p90:.2f}s "
            f"(+{((cur_p90 / base_p90) - 1):.0%}, max +{(P90_LATENCY_REGRESSION_FACTOR - 1):.0%})"
        )
    base_calls = stored.get("avg_llm_calls")
    cur_calls = current.get("avg_llm_calls")
    if base_calls and cur_calls and cur_calls > base_calls * AVG_CALLS_REGRESSION_FACTOR:
        regressions.append(
            f"avg LLM calls/case {cur_calls:.2f} exceeded baseline {base_calls:.2f} "
            f"(+{((cur_calls / base_calls) - 1):.0%}, max +{(AVG_CALLS_REGRESSION_FACTOR - 1):.0%})"
        )


#: What counts in the denominator.
#:
#: ``skipped`` is in it. A skip means the benchmark asked something we have no way
#: to answer, which is a wrong answer worth zero — dropping it from the denominator
#: is how a 36/165 became a published 40.4%. ``errored`` stays out: an outage
#: measured nothing, so there is no answer to be wrong.
GRADED_STATUSES = ("passed", "failed", "skipped")


def _accuracy(records: list[dict[str, Any]]) -> tuple[float, int, int]:
    graded = [r for r in records if r.get("status") in GRADED_STATUSES]
    errored = sum(1 for r in records if r.get("status") == "errored")
    if not graded:
        return 0.0, 0, errored
    passed = sum(1 for r in graded if r.get("status") == "passed")
    return passed / len(graded), len(graded), errored


def _by_category(records: list[dict[str, Any]]) -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    for record in records:
        if record.get("status") not in GRADED_STATUSES:
            continue
        category = str(record.get("category") or "uncategorised")
        passed, total = out.get(category, (0, 0))
        out[category] = (passed + (record.get("status") == "passed"), total + 1)
    return out


def path_for(suite: str) -> Path:
    return BASELINES_DIR / f"{suite}.json"


def compare(suite: str, records: list[dict[str, Any]]) -> Comparison:
    """Score this run against the stored baseline, per suite, per category, and on cost/speed/cache."""
    accuracy, graded, errored = _accuracy(records)
    metrics = _efficiency_metrics(records)
    comparison = Comparison(
        suite=suite,
        accuracy=accuracy,
        graded=graded,
        errored=errored,
        baseline_accuracy=None,
        per_category=_by_category(records),
        metrics=metrics,
    )
    stored_path = path_for(suite)
    if not stored_path.exists():
        return comparison
    stored = json.loads(stored_path.read_text())
    comparison.baseline_accuracy = float(stored.get("baseline_accuracy", 0.0))
    comparison.baseline_run = str(stored.get("run_id", "?"))
    comparison.provisional = str(stored.get("provisional") or "")
    raw_base_metrics = stored.get("baseline_metrics")
    if isinstance(raw_base_metrics, dict):
        comparison.baseline_metrics = {
            str(k): float(v) for k, v in raw_base_metrics.items() if isinstance(v, int | float)
        }

    if graded < MIN_CASES_FOR_VERDICT:
        comparison.notes.append(
            f"only {graded} graded case(s) — too few to call a regression, reporting only"
        )
        return comparison

    previous_graded = int(stored.get("graded", 0) or 0)
    if previous_graded and abs(graded - previous_graded) > previous_graded * 0.05:
        # Making a benchmark more honest moves the denominator, and a bigger
        # denominator with the same numerator reads exactly like the agent got
        # worse. It didn't; the measurement did. Say so before the rate is read.
        comparison.notes.append(
            f"denominator moved {previous_graded} -> {graded} case(s): the rate is over a "
            f"different set, so this comparison measures the harness, not the agent"
        )

    # Rounded: accuracies are ratios of small integers, and 0.9 - 0.05 is
    # 0.8500000000000001 in binary floating point — so a drop of exactly the
    # margin, which this check is written to allow, was reported as a
    # regression. The tolerance is the only thing float noise may not decide.
    if round(comparison.accuracy, 9) < round(comparison.baseline_accuracy - REGRESSION_MARGIN, 9):
        comparison.regressions.append(
            f"suite accuracy {comparison.accuracy:.1%} is more than "
            f"{REGRESSION_MARGIN:.0%} below the baseline {comparison.baseline_accuracy:.1%}"
        )

    stored_categories = stored.get("per_category") or {}
    for category, (passed, total) in sorted(comparison.per_category.items()):
        previous = stored_categories.get(category)
        if not previous or total < MIN_CASES_FOR_VERDICT:
            continue
        was = float(previous[0]) / float(previous[1]) if previous[1] else 0.0
        now = passed / total
        # Rounded like the suite check above: an exact-margin drop must not be
        # reported as a regression because binary floating point rounds the
        # subtraction differently.
        if round(now, 9) < round(was - REGRESSION_MARGIN, 9):
            comparison.regressions.append(
                f"{category}: {passed}/{total} ({now:.0%}) vs baseline {was:.0%}"
            )
    _compare_efficiency(comparison.metrics, comparison.baseline_metrics, comparison.regressions)
    return comparison


def _reject_unbaselineable(meta: RunMeta, run_id: str) -> None:
    """Refuse to enshrine a run whose numbers are known not to mean anything.

    Both of these have already happened: a run whose token accounting was wrong
    was kept for the record with excluded set, and a run aborted by a dead
    backend holds only the cases that ran before the outage. Either one, made
    the baseline, becomes the bar every later run is judged against.
    """
    if meta.excluded:
        raise SystemExit(
            f"refusing to baseline {run_id}: the run is excluded from aggregation — {meta.excluded}"
        )
    if meta.status != "finished":
        raise SystemExit(
            f"refusing to baseline {run_id}: status is {meta.status!r}, not 'finished'. "
            f"A partial run's case set is not the suite."
        )


def for_run(journal: RunJournal, *, rebaseline: bool = False, provisional: str = "") -> Comparison:
    """Judge a run against its suite's baseline, or record it as the new one.

    The single path both the live run loop and the offline compare command
    take, so a verdict cannot differ depending on which one asked.
    """
    run_id = journal.dir.name
    meta = journal.load_meta()
    if meta is None:
        raise SystemExit(f"no run.json for {run_id}")
    records = list(journal.latest_per_case().values())
    if rebaseline:
        _reject_unbaselineable(meta, run_id)
        written = write(meta.suite, records, run_id, meta.app_version, provisional)
        print(f"[baseline] recorded {written}")
    return compare(meta.suite, records)


def write(
    suite: str,
    records: list[dict[str, Any]],
    run_id: str,
    app_version: str,
    provisional: str = "",
) -> Path:
    """Record this run as the suite's baseline. Only ever called explicitly."""
    accuracy, graded, errored = _accuracy(records)
    metrics = _efficiency_metrics(records)
    stored_path = path_for(suite)
    stored_path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "suite": suite,
        "run_id": run_id,
        "app_version": app_version,
        "baseline_accuracy": round(accuracy, 4),
        "graded": graded,
        "errored": errored,
        "per_category": {k: list(v) for k, v in sorted(_by_category(records).items())},
        "provisional": provisional or None,
        "captured_at": datetime.now(UTC).date().isoformat(),
    }
    if metrics:
        payload["baseline_metrics"] = metrics
    stored_path.write_text(
        json.dumps(payload, indent=2) + "\n",
        encoding="utf-8",
    )
    return stored_path
