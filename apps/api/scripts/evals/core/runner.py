"""The run loop: journal → provider rotation → run → score → append → finalize."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
import os
from pathlib import Path
import subprocess
import time
from typing import Any, TypeVar, cast
import uuid

from opik.evaluation.metrics.base_metric import BaseMetric

from . import baseline, faults, opiksink
from .cost import EvalCostTracker
from .invariants import check_records
from .journal import RunJournal, RunMeta
from .providers import (
    EvalConfig,
    ProviderConfig,
    health_check,
    pin_settings,
    price_book,
    rotation_chain,
)
from .report import write_report
from .scorers import judge_env
from .types import GATE_PASS_THRESHOLD, Case, CaseRun, CaseTrace, PriceBook, ProviderError
from .wire_meter import WireMeter, summarize

RUNS_DIR = Path(__file__).resolve().parent.parent / "runs"

_MARKERS = {"passed": "✓", "failed": "✗", "errored": "!"}

#: A suite class, or a function building one.
SuiteFactoryT = TypeVar("SuiteFactoryT", bound="Callable[[EvalConfig], Suite]")

SUITE_REGISTRY: dict[str, Callable[[EvalConfig], Suite]] = {}


def register_suite(
    name: str,
) -> Callable[[SuiteFactoryT], SuiteFactoryT]:
    """Register a suite under name, handing the class or factory back unchanged."""

    def decorator(factory: SuiteFactoryT) -> SuiteFactoryT:
        SUITE_REGISTRY[name] = factory
        return factory

    return decorator


class Suite:
    """Interface implemented by every suite module."""

    name: str = "?"
    project: str = "gaia-memory"
    label: str = "?"

    def load_cases(self, cfg: EvalConfig) -> list[Case]:
        raise NotImplementedError

    def score(self, case: Case, run: CaseRun) -> dict[str, float]:
        raise NotImplementedError

    def transport(
        self, case: Case, cfg: EvalConfig, tracker: EvalCostTracker, provider: ProviderConfig
    ) -> Awaitable[CaseRun]:
        raise NotImplementedError

    def finalize_scorers(self, cfg: EvalConfig) -> list[BaseMetric]:
        del cfg
        return []


def project_of(entry: Callable[[EvalConfig], Suite]) -> str:
    """Return the Opik project a registered suite writes to.

    SUITE_REGISTRY is annotated as a factory callable but the suites register
    their classes, which carry project as a class attribute.
    """
    return str(cast("type[Suite]", entry).project)


@dataclass(kw_only=True)
class RunOptions:
    suite: str
    resume: str | None = None
    limit: int | None = None
    from_case: str | None = None
    only: list[str] | None = None
    only_failed: bool = False
    repeat: int = 1
    providers: list[str] | None = None
    exclude: list[str] | None = None
    max_usd: float | None = None
    sim: bool = False
    no_finalize: bool = False
    tags: list[str] | None = None
    concurrency: int = 1
    rebaseline: bool = False

    def __post_init__(self) -> None:
        self.concurrency = max(1, self.concurrency)


#: Journals one finished case: case, run, scores, status, error.
RecordCase = Callable[[Case, CaseRun, dict[str, float], str, str | None], None]


@dataclass(frozen=True)
class _ActiveRun:
    """Everything the case loops of one invocation share."""

    cfg: EvalConfig
    opts: RunOptions
    suite: Suite
    journal: RunJournal
    tracker: EvalCostTracker
    record_case: RecordCase


def select_cases(cases: list[Case], opts: RunOptions, journal: RunJournal) -> list[Case]:
    """Decide which of the suite's cases this run executes.

    Kept whole and apart from the run loop because the selection is where every
    "the run did nothing and said nothing" defect has come from — and because
    testing it against a journal costs nothing, while testing it through
    run_suite costs a live API and a model bill.
    """
    if opts.only:
        # --from is an ordered cursor, so it cannot pick out a case that sorts
        # after cases in an earlier data file. --only names cases outright, and
        # fails loudly on a typo rather than silently running nothing.
        wanted = set(opts.only)
        cases = [c for c in cases if c.id in wanted]
        unknown = sorted(wanted - {c.id for c in cases})
        if unknown:
            raise SystemExit(f"--only: no such case id(s): {', '.join(unknown)}")
    if opts.from_case:
        cases = [c for c in cases if c.id >= opts.from_case]
    repeats = (replace(c, id=f"{c.id}#{n}") for n in range(2, opts.repeat + 1) for c in cases)
    cases = [*cases, *repeats]

    # Journal-based selection is ONE decision, not a chain of filters: running
    # --only-failed after --resume already removed finished cases silently
    # selected nothing in both modes, so every retry became a full re-run.
    if opts.only_failed:
        latest = journal.latest_per_case()
        if not latest:
            raise SystemExit("--only-failed needs an existing run to read: pass --resume <run-id>")
        failed = {cid for cid, rec in latest.items() if rec.get("status") == "failed"}
        if not failed:
            raise SystemExit("--only-failed: that run has no failed cases")
        cases = [c for c in cases if c.id in failed]
    elif opts.resume:
        cases = [c for c in cases if not journal.has_terminal(c.id)]

    if opts.limit is not None:
        cases = cases[: opts.limit]
    return cases


def _open_journal(opts: RunOptions, suite: Suite, order: list[str]) -> RunJournal:
    """Create a new run's journal, or reopen the one being resumed."""
    run_id = (
        opts.resume
        or f"{opts.suite}-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    )
    # Checked before RunJournal, which creates the directory unconditionally: a
    # mistyped run id used to leave an empty run dir whose metadata read then
    # died on `NoneType has no attribute` far from the actual typo.
    if opts.resume is not None and not (RUNS_DIR / opts.resume / "run.json").exists():
        raise SystemExit(f"--resume: no run '{opts.resume}' under {RUNS_DIR}")
    journal = RunJournal(RUNS_DIR, run_id)
    if opts.resume is None:
        journal.create_meta(
            RunMeta(
                run_id=run_id,
                suite=suite.name,
                started_at=datetime.now(UTC).isoformat(timespec="seconds"),
                provider_order=order,
                tags=opts.tags or [],
                app_version=_app_version(),
                extra={"sim": opts.sim},
            )
        )
    else:
        # A resumed run is live again. Leaving the stale terminal status in
        # place made a mid-append run look finished to ingest, whose read-back
        # then chased a moving target and failed on a phantom mismatch.
        journal.update_meta(status="running")
    return journal


def _healthy_providers(cfg: EvalConfig, order: list[str]) -> list[str]:
    # Boot-time provider health: dead providers are skipped for the whole run.
    healthy: list[str] = []
    skipped: dict[str, str] = {}
    for name in order:
        provider = cfg.providers[name]
        check = health_check(provider)
        if check.ok:
            healthy.append(name)
        else:
            skipped[name] = check.reason
            print(f"[health] skipping {name}: {check.reason}")
    if not healthy:
        raise SystemExit(f"no healthy providers: {skipped}")
    return healthy


async def run_suite(cfg: EvalConfig, opts: RunOptions) -> Path:
    factory = SUITE_REGISTRY.get(opts.suite)
    if factory is None:
        raise SystemExit(
            f"unknown suite '{opts.suite}'. Available: {', '.join(sorted(SUITE_REGISTRY))}"
        )
    suite = factory(cfg)

    order = rotation_chain(cfg, opts.providers, opts.exclude or [])
    if not order:
        raise SystemExit("no providers available (all excluded or unknown)")

    journal = _open_journal(opts, suite, order)
    run_id = journal.dir.name

    tracker = EvalCostTracker(cfg.providers, opts.max_usd or cfg.default_max_usd)

    healthy = _healthy_providers(cfg, order)
    wire = WireMeter()
    wire.install()

    cases = select_cases(suite.load_cases(cfg), opts, journal)

    print(f"[run] {run_id} · suite={suite.name} · providers={healthy} · cases={len(cases)}")

    prices = price_book(cfg)
    # Read once: a resumed run's version is the one the journal recorded, not
    # whatever the working tree describes as now.
    app_version = _require_meta(journal).app_version

    def _sink_deferred() -> bool:
        return os.environ.get("EVALS_DEFER_OPIK_SINK", "") == "1"

    # Records appended during THIS invocation, kept apart from the journal's
    # full history: a resumed run appends a second attempt for cases the
    # journal already holds, and publish must validate this run's own scope.
    run_records: list[dict[str, Any]] = []

    def record_case(
        case: Case, run: CaseRun, scores: dict[str, float], status: str, error: str | None
    ) -> None:
        """Journal a finished case and mirror it into Opik, including failures — exactly the cases worth looking at in the UI."""
        source = _attribute_tokens(run, tracker, case.id)
        record = _record(case, run, scores, status, error, source)
        wire_summary = summarize(wire.of_case(case.id), cfg.wire_prices)
        if not wire_summary.get("calls") and isinstance(run.end_state, dict):
            end_wire = run.end_state.get("wire")
            if isinstance(end_wire, dict) and end_wire.get("calls"):
                wire_summary = end_wire
        record["wire"] = wire_summary
        journal.append(record)
        run_records.append(record)
        # The live sink serializes/compresses every transcript on SDK background
        # threads during the run, which burned more CPU than the cases themselves
        # on long-context suites; `evals seed` rebuilds traces afterwards.
        if not _sink_deferred():
            _log_trace(suite.project, run_id, record, prices, suite.name, app_version)

    active = _ActiveRun(cfg, opts, suite, journal, tracker, record_case)
    aborted: str | None = None
    run_status = "finished"

    # Both modes run inside this one try so an interrupt is recorded the same
    # way: before this handler existed, Ctrl-C left traces unflushed and
    # run.json saying "running" forever, which resume/sweep/ingest read as live.
    try:
        aborted = await _run_cases(active, cases, healthy)
    except KeyboardInterrupt:
        print("\n[run] interrupted — finishing current case, journal is resumable")
        run_status = "stopped"
    else:
        run_status = "aborted" if aborted else "finished"
    finally:
        _flush_traces(suite.project)
        journal.update_meta(
            status=run_status, finished_at=datetime.now(UTC).isoformat(timespec="seconds")
        )

    return _publish_run(active, cases, prices, run_records)


async def _run_cases(ctx: _ActiveRun, cases: list[Case], healthy: list[str]) -> str | None:
    """Run the cases concurrently or one at a time; return an abort reason, if any."""
    # Concurrency deliberately pins ONE provider (rotation is sequential
    # only): pin_settings mutates a shared settings singleton, so re-pinning
    # mid-flight once turned one Postgres blip into 76 fabricated zeros.
    if ctx.opts.concurrency <= 1:
        return await _run_cases_sequentially(ctx, cases, healthy)
    pinned_name = healthy[0]
    pin_settings(ctx.cfg.providers[pinned_name])
    ctx.tracker.set_provider(pinned_name)
    print(
        f"[run] concurrency={ctx.opts.concurrency} · provider pinned to {pinned_name} "
        f"(rotation disabled: the app's provider settings are process-global)"
    )
    aborted = await _run_cases_concurrently(ctx, cases, ctx.cfg.providers[pinned_name], pinned_name)
    if aborted:
        print(f"\n[abort] {aborted}")
    return aborted


async def _run_cases_sequentially(
    ctx: _ActiveRun, cases: list[Case], healthy: list[str]
) -> str | None:
    """Run cases one at a time, rotating providers within each case.

    Returns an abort reason when a backend is confirmed down — the remaining
    cases are left unrun rather than journaled as scores nobody measured.
    """
    cfg, suite, tracker, record_case = ctx.cfg, ctx.suite, ctx.tracker, ctx.record_case
    transport = suite.transport
    aborted: str | None = None
    for case in cases:
        if tracker.total_exceeded:
            # A budget stop is a deliberate halt, not a finished run: the cases
            # after the cap were never attempted, so publishing this as
            # "finished" would finalize a partial run as a complete experiment.
            print(f"[budget] total cap exceeded — stopping before {case.id}")
            aborted = "total budget cap exceeded — remaining cases were not attempted"
            break
        last_error: str | None = None
        # Rotation is reset per case: it used to persist across cases, so once
        # one case rotated past the last provider, every remaining case
        # skipped the loop with no attempt, no error, no journal record.
        provider_index = 0
        while provider_index < len(healthy):
            provider_name = healthy[provider_index]
            provider = cfg.providers[provider_name]
            if tracker.exceeded_budget.intersection({provider_name}):
                print(f"[budget] {provider_name} budget exhausted — rotating")
                provider_index += 1
                continue
            start = time.monotonic()
            try:
                tracker.set_provider(provider_name)
                pin_settings(provider)
                with tracker.case_scope(case.id):
                    run = await transport(case, cfg, tracker, provider)
                run.provider = provider_name
                run.model = provider.model
                run.duration_s = time.monotonic() - start
                scores = _score_or_zero(case, run, suite)
                status = _status_from_scores(case, scores, run.error)
                record_case(case, run, scores, status, run.error)
                print(
                    f"  {_MARKERS.get(status, '✗')} {case.id} [{provider_name}] "
                    + " ".join(f"{k}={v:.2f}" for k, v in scores.items())
                )
                break
            except ProviderError as e:
                last_error = str(e)
                print(f"  ✗ {case.id} [{provider_name}] provider error: {e.reason} — rotating")
                provider_index += 1
            except Exception as e:
                # Classifying here is the one place a fault becomes a status,
                # which stops the next 400 cases from measuring the outage
                # instead of the agent.
                fault = faults.classify(e)
                if fault is not None and faults.confirmed_down(fault):
                    aborted = str(fault.as_infra_error())
                    break
                last_error = f"{type(e).__name__}: {e}"
                record_case(
                    case,
                    _failed_run(
                        case,
                        provider_name,
                        provider.model,
                        time.monotonic() - start,
                        last_error,
                    ),
                    {},
                    "errored",
                    last_error,
                )
                print(f"  ! {case.id} [{provider_name}] errored: {last_error}")
                break
        if aborted:
            break
        _record_unrun(ctx, case, healthy, provider_index, last_error)
    if aborted:
        _report_abort(ctx, cases, aborted)
    return aborted


def _record_unrun(
    ctx: _ActiveRun,
    case: Case,
    healthy: list[str],
    provider_index: int,
    last_error: str | None,
) -> None:
    # Every case leaves a record: without the `or` clause, a case that
    # never entered the loop (every provider over budget) vanished from
    # the run without ever being counted as unrun.
    if ctx.journal.record_for(case.id) is None:
        reason = last_error or (
            f"no provider available: every lane in {healthy} was over budget "
            f"or exhausted before this case was attempted"
        )
        ctx.record_case(
            case,
            _failed_run(
                case,
                healthy[provider_index - 1] if provider_index else "?",
                "?",
                0,
                reason,
            ),
            {},
            "errored",
            reason,
        )


def _report_abort(ctx: _ActiveRun, cases: list[Case], aborted: str) -> None:
    print(f"\n[abort] {aborted}")
    if not ctx.tracker.total_exceeded:
        print(
            f"[abort] {len(cases) - len(ctx.journal.records())} case(s) did not run. "
            "Fix the backend and resume — no scores were recorded for them."
        )


def _app_version() -> str:
    """Return the app build under test: nearest tag plus short sha, or the sha alone."""

    # parents[4] resolves to apps/ — a git invocation there still finds the
    # repository root by walking up, which is all the describe needs.
    apps_dir = Path(__file__).resolve().parents[4]
    try:
        described = subprocess.run(
            ["git", "describe", "--tags", "--always", "--dirty"],
            cwd=apps_dir,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return described.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def _require_meta(journal: RunJournal) -> RunMeta:
    """Return the run's metadata, which every path into the loop guarantees exists.

    run.json is written before the first case and only ever updated after,
    so its absence means the run directory itself is broken. Saying that is the
    whole job — the alternative, a default RunMeta, publishes a run under an
    empty suite name and an empty app version as though both were real.
    """
    meta = journal.load_meta()
    if meta is None:
        raise SystemExit(f"{journal.dir} holds no run.json — the run directory is incomplete")
    return meta


def _publish_run(
    ctx: _ActiveRun,
    cases: list[Case],
    prices: PriceBook,
    run_records: list[dict[str, Any]],
) -> Path:
    """Validate the run's numbers against themselves, then finalize and report."""
    journal, suite, cfg, opts, tracker = ctx.journal, ctx.suite, ctx.cfg, ctx.opts, ctx.tracker
    meta = _require_meta(journal)

    # A loud stop beats a plausible figure: both defects this catches
    # (cumulative tokens, an outage scored as zeros) reached a PR because no
    # quantity was ever checked against a second, independently-derived one.
    invariants = check_records(
        run_records,
        metered_by_case={
            cid: tracker.case_totals(cid)
            for cid in set(tracker.case_input) | set(tracker.case_output)
        },
        sim=opts.sim,
    )
    if not invariants.ok:
        print(invariants.render())
        raise SystemExit(2)

    if meta.status == "finished" and not opts.no_finalize:
        try:
            _finalize_experiment(suite, cfg, journal, opts, cases)
        except Exception as e:
            print(f"[finalize] failed (run still complete in journal): {e}")

    comparison = baseline.for_run(journal, rebaseline=opts.rebaseline)
    print(comparison.render())

    html_path = write_report(journal, suite.label, prices)
    _print_summary(journal, meta.suite, prices)
    print(f"[report] {html_path}")
    if not comparison.ok:
        # A regression is a result, not a crash: the report is written and the
        # journal is intact, but the exit code says the suite got worse.
        raise SystemExit(1)
    return journal.dir


async def _run_cases_concurrently(
    ctx: _ActiveRun, cases: list[Case], provider: ProviderConfig, provider_name: str
) -> str | None:
    """Run cases against one pinned provider, at most concurrency at a time.

    Safe only because a case now owns its user: two cases sharing an account
    would write over each other's todos and memory. Returns an abort reason when
    a backend is down — nothing about the agent was measured, so journaling those
    cases would publish an outage as a score.
    """
    semaphore = asyncio.Semaphore(ctx.opts.concurrency)
    aborted: str | None = None
    done = 0
    cfg, suite, tracker, record_case = ctx.cfg, ctx.suite, ctx.tracker, ctx.record_case

    async def run_one(case: Case) -> None:
        nonlocal aborted, done
        async with semaphore:
            if aborted:
                return
            if tracker.total_exceeded:
                # Same contract as the sequential loop: a budget stop halts
                # the run without finishing it, so it is never finalized as
                # a complete experiment.
                aborted = "total budget cap exceeded — remaining cases were not attempted"
                return
            start = time.monotonic()
            try:
                with tracker.case_scope(case.id):
                    outcome = await suite.transport(case, cfg, tracker, provider)
                outcome.provider = provider_name
                outcome.model = provider.model
                outcome.duration_s = time.monotonic() - start
                scores = {} if outcome.error else suite.score(case, outcome)
                status = _status_from_scores(case, scores, outcome.error)
                record_case(case, outcome, scores, status, outcome.error)
            except Exception as e:
                fault = faults.classify(e)
                if fault is not None and faults.confirmed_down(fault):
                    aborted = str(fault.as_infra_error())
                    return
                detail = f"{type(e).__name__}: {e}"
                record_case(
                    case,
                    _failed_run(
                        case, provider_name, provider.model, time.monotonic() - start, detail
                    ),
                    {},
                    "errored",
                    detail,
                )
                status = "errored"
                scores = {}
            done += 1
            print(
                f"  {_MARKERS.get(status, '✗')} [{done}/{len(cases)}] {case.id} "
                + " ".join(f"{k}={v:.2f}" for k, v in scores.items())
            )

    await asyncio.gather(*(run_one(case) for case in cases))
    return aborted


def _score_or_zero(case: Case, run: CaseRun, suite: Suite) -> dict[str, float]:
    """Grade the case, or record the zero a declined case earned.

    A case with no answer gets no scores (would write a phantom 0.0 into
    averages); a DECLINED case is the exception, scored zero here so every
    suite counts a skip the same way, matching GAIA's official scorer.
    """
    if case.skip_reason:
        return dict.fromkeys(case.gates, 0.0)
    return {} if run.error else suite.score(case, run)


def _status_from_scores(case: Case, scores: dict[str, float], error: str | None) -> str:
    """Grade a case, keeping "the agent was wrong" apart from "the case blew up".

    failed = the agent answered and missed the gate. errored = no answer was
    produced (timeout/crash/dead backend) and must not be averaged as quality.
    skipped = declined to attempt, scored zero and kept in the denominator.
    """
    if case.skip_reason:
        # Checked before the error: the transport signals a skip by also
        # setting `error`, and reading the error first once filed every skip
        # as an outage, scoring 36/89 as 40.4% on a 165-question benchmark.
        return "skipped"
    if error:
        return "errored"
    gates = case.gates
    if not gates:
        return "passed"
    gate_values = [scores.get(g, 0.0) for g in gates]
    return "passed" if all(v >= GATE_PASS_THRESHOLD for v in gate_values) else "failed"


def _log_trace(
    project: str,
    run_id: str,
    record: dict[str, Any],
    prices: PriceBook,
    suite: str,
    app_version: str,
) -> None:
    """Log one journaled case as an Opik trace with its feedback scores.

    Built from the journal record, so a live run and a later seed backfill
    produce the identical trace. Opik being down must not fail the eval run —
    the journal still holds the case and seed picks it up later — so the
    failure is reported and the loop continues.
    """
    try:
        opiksink.log_case_trace(
            project,
            CaseTrace.from_record(run_id, record, prices, suite=suite, app_version=app_version),
        )
    except Exception as e:
        print(f"[opik] trace for {record['case_id']} not logged: {type(e).__name__}: {e}")


def _flush_traces(project: str) -> None:
    """Push the run's buffered traces and shut the client down.

    Traces are batched rather than flushed per case, so the flush is what
    actually gets them into Opik. The shutdown matters just as much: the SDK's
    sender runs on non-daemon threads, so a run that only flushes leaves the
    process alive after its last case instead of exiting.
    """
    try:
        opiksink.flush(project)
    except Exception as e:
        print(f"[opik] flush failed: {type(e).__name__}: {e} — run `evals seed` to backfill")
    finally:
        opiksink.close_clients()


#: Provider-reported usage for every LLM call the case made. The real number.
TOKENS_METERED = "metered"

#: A transport's own guess when its endpoint reports no usage. Not a
#: measurement — it never sees the system prompt, tool schemas or
#: intermediate turns, so it reads low by orders of magnitude.
TOKENS_ESTIMATED = "estimated"

#: Nothing was measured and nothing was claimed.
TOKENS_NONE = "none"


def _attribute_tokens(run: CaseRun, tracker: EvalCostTracker, case_id: str) -> str:
    """Settle what this case's tokens are, and say where the figure came from.

    One definition for every suite: provider-reported input/output per call,
    replacing suite-specific guesses (one low by ~1000x). A transport's own
    estimate survives only when the meter saw nothing, and is labelled as such.
    """
    metered_in, metered_out = tracker.case_totals(case_id)
    if metered_in or metered_out:
        run.tokens_in, run.tokens_out = metered_in, metered_out
        return TOKENS_METERED
    return TOKENS_ESTIMATED if (run.tokens_in or run.tokens_out) else TOKENS_NONE


def _record(
    case: Case,
    run: CaseRun,
    scores: dict[str, float],
    status: str,
    error: str | None,
    token_source: str = TOKENS_NONE,
) -> dict[str, Any]:
    return {
        "case_id": case.id,
        "ticket": case.ticket,
        "prompt": case.prompt,
        "expected": case.expected,
        "tags": case.tags,
        "category": case.expected.get("category"),
        "status": status,
        # Present only on a declined case, and the only thing that tells the
        # publish gate "this produced nothing because we never asked" apart from
        # "we asked and got silence" — which look identical in the record.
        "skip_reason": case.skip_reason or None,
        "provider": run.provider,
        "model": run.model,
        "text": run.text,
        "messages": run.messages,
        "tool_calls": run.tool_calls,
        "end_state": run.end_state,
        "scores": scores,
        "tokens": {"input": run.tokens_in, "output": run.tokens_out, "source": token_source},
        "duration_s": round(run.duration_s, 2),
        "error": error,
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def _failed_run(case: Case, provider: str, model: str, duration: float, error: str) -> CaseRun:
    return CaseRun(
        case_id=case.id, provider=provider, model=model, duration_s=duration, error=error
    )


def _finalize_experiment(
    suite: Suite, cfg: EvalConfig, journal: RunJournal, opts: RunOptions, cases: list[Case]
) -> None:
    opiksink.load_opik_env()
    if not opiksink.ENV_OPIK.exists():
        print("[finalize] .env.opik missing — skipping Opik experiment")
        return

    judge_env(cfg.judge["base_url_env"], cfg.judge["api_key_env"])
    replay = _make_replay(journal)
    scorers = suite.finalize_scorers(cfg)
    tags = (opts.tags or []) + [journal.dir.name]
    opiksink.finalize(
        project=suite.project,
        cases=cases,
        journal=journal,
        scoring_metrics=scorers,
        experiment_name=journal.dir.name,
        tags=tags,
        replay=replay,
    )


def _make_replay(journal: RunJournal) -> Callable[[dict[str, object]], dict[str, object]]:
    records = {r["case_id"]: r for r in journal.records()}

    def replay(item: dict[str, object]) -> dict[str, object]:
        case_id = item.get("case_id", "")
        rec = records.get(case_id, {})
        return {
            "output": rec.get("text", "") or "",
            "messages": rec.get("messages", []),
            "tool_calls": rec.get("tool_calls", []),
            "end_state": rec.get("end_state"),
            "provider": rec.get("provider", ""),
            "model": rec.get("model", ""),
        }

    return replay


def _print_summary(journal: RunJournal, suite: str, prices: PriceBook) -> None:
    records = list(journal.latest_per_case().values())
    passed = sum(1 for r in records if r.get("status") == "passed")
    errored = sum(1 for r in records if r.get("status") == "errored")
    skipped = sum(1 for r in records if r.get("status") == "skipped")
    graded = len(records) - errored
    attempted = graded - skipped
    tokens_in, tokens_out = journal.tokens()
    print("\n" + "=" * 60)
    # The headline is over everything asked (declined counted as zero, the
    # figure comparable to anyone else's); the second is diagnostic, over what
    # was attempted. Errors are excluded from both — an outage measured nothing.
    if graded:
        print(
            f"SUITE {suite} · "
            f"FULL SPLIT {passed}/{graded} = {passed / graded * 100:.1f}% "
            f"(skips count as zero — comparable to the benchmark)"
        )
        if attempted:
            print(
                f"  attempted-only {passed}/{attempted} = {passed / attempted * 100:.1f}% "
                f"(diagnostic only — NOT comparable, {skipped} case(s) removed)"
            )
        print(f"  cases {len(records)} · graded {graded} · skipped {skipped} · errored {errored}")
    else:
        print(f"no cases graded · {skipped} skipped · {errored} errored")
    print(f"tokens: {tokens_in:,} in / {tokens_out:,} out · est USD {journal.cost_usd(prices):.2f}")
    per_provider: dict[str, tuple[int, int]] = {}
    for r in records:
        bucket = per_provider.setdefault(r.get("provider", "?"), (0, 0))
        per_provider[r.get("provider", "?")] = (
            bucket[0] + int(r.get("tokens", {}).get("input", 0)),
            bucket[1] + int(r.get("tokens", {}).get("output", 0)),
        )
    for p, (i, o) in sorted(per_provider.items()):
        print(f"  provider {p}: {i:,} in / {o:,} out")
    print("=" * 60)
