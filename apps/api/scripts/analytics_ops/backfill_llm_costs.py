"""Correct what the llm_calls ledger holds from before the recorder: prices, then the calls it never saw.

Three corrections, each only to rows the recorder did not write (their job is NULL):

- Prices. A row priced from our table is priced again with its cache writes, which the ledger did
  not know. OpenRouter booked our own key's OpenAI calls at $0 until 2026-12-03; those get the
  table's price. Cache writes are inferred: OpenAI writes every uncached token of a prompt of
  1,024 tokens or more. The 5,247 gpt-6-luna calls OpenRouter priced itself in December 2026 were
  billed exactly so.
- Lost calls. Folds and digests wrote no row. The ones Langfuse holds are added with its counts.
- Estimates. Langfuse was down on some days and dropped calls on the others. Each day's share of
  the ledger's agent steps it holds is measured on a sample, and the folds and digests of the
  steps it lacks are added at the day's own rate, or its nearest covered days' where it holds too
  few. They are copies of real calls' counts with no owner, marked cost_source "estimated".

Lost and estimated calls are never charged. Correcting a price moves no budget: the allowance is
counted in Redis as calls happen. PostHog is not told, so reconcile differs for these windows.

Dry run by default. Run it inside the API container, on its own settings:

    python -m scripts.analytics_ops.backfill_llm_costs [--apply SNAPSHOT]

It is no subcommand of analytics_ops: that loads the PostHog checker, which the image does not ship.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
import hashlib
import json
from pathlib import Path
import sys

from app.config.model_pricing import BilledTokens, calculate_token_cost, rate_card
from app.constants.llm import UNKNOWN_MODEL_NAME
from app.constants.llm_ledger import LlmStep
from app.db.postgresql import run_with_postgres
from app.db.repositories.llm_calls import llm_calls_repository, split_lane_thread
from app.models.llm_call_models import CostSource, LLMCallDocument, Repricing

from .langfuse_calls import LangfuseCalls, SeenCall, langfuse_calls

#: From here on OpenRouter's answers state what our own key was billed.
OWN_KEY_PRICED_FROM = datetime(2026, 12, 3, tzinfo=UTC)
#: The upstream our own key pays, as OpenRouter names it.
_OWN_KEY_PROVIDER = "OpenAI"
#: The shortest prompt OpenAI caches.
_MIN_CACHED_PROMPT = 1_024
#: Prices were stored to a millionth of a dollar; a smaller difference is only that rounding.
_PRICE_ROUNDING = 1e-6

#: How many of a day's steps are looked up in Langfuse to measure how many it holds.
SAMPLED_STEPS = 20
#: A day holding a smaller share of its steps than this is estimated from its neighbours.
_COVERED_SHARE = 0.3
#: How many covered days on each side stand in for a day that has too few of its own.
_NEIGHBOURS = 3
#: How far from its row's time and duration a step's generation may have started.
_LOOKUP_SLACK = timedelta(seconds=4)
#: How long after a call its row was stored, at the most.
_SAME_CALL = timedelta(minutes=2)
_LOOKUPS_AT_ONCE = 3
_BATCH = 500
_DAY = timedelta(days=1)
_LOST_STEPS = (LlmStep.FOLD, LlmStep.DIGEST)


def _cache_writes(model: str, input_tokens: int, cached_tokens: int) -> int:
    """Return what a request that did not report its cache writes wrote."""
    card = rate_card(model)
    if card is None or card.cache_write is None or input_tokens < _MIN_CACHED_PROMPT:
        return 0
    return max(input_tokens - cached_tokens, 0)


# --- prices --------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class Correction:
    """A row's corrected price beside the one it holds; a plan keeps over 100,000 of these."""

    id: str
    made_at: datetime
    charged: bool
    was_usd: float
    was_source: CostSource
    cost_usd: float
    cache_write_tokens: int


def corrected(row: LLMCallDocument) -> Correction | None:
    """Return the row's corrected price, or None when it is right or is not ours to correct."""
    billed_to_us = (
        row.cost_source == "provider"
        and row.cost_usd == 0
        and row.provider == _OWN_KEY_PROVIDER
        and row.created_at < OWN_KEY_PRICED_FROM
    )
    priced_by_us = row.cost_source == "table" and not row.audio_seconds
    if row.job is not None or not row.input_tokens or not (billed_to_us or priced_by_us):
        return None
    writes = _cache_writes(row.model_requested, row.input_tokens, row.cached_tokens)
    cost = calculate_token_cost(
        row.model_requested,
        BilledTokens(
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            cached_tokens=row.cached_tokens,
            cache_write_tokens=writes,
        ),
    )
    if cost is None:
        return None
    total = cost.total_cost
    if writes == row.cache_write_tokens and abs(total - row.cost_usd) <= _PRICE_ROUNDING:
        return None
    return Correction(
        id=row.id,
        made_at=row.created_at,
        charged=row.charge_to_budget,
        was_usd=row.cost_usd,
        was_source=row.cost_source,
        cost_usd=total,
        cache_write_tokens=writes,
    )


# --- lost calls ------------------------------------------------------------------ #


def _document(call: SeenCall, *, at: datetime, source: CostSource, key: str) -> LLMCallDocument:
    writes = call.cache_write_tokens or _cache_writes(
        call.model, call.input_tokens, call.cached_tokens
    )
    cost = calculate_token_cost(
        call.model,
        BilledTokens(
            input_tokens=call.input_tokens,
            output_tokens=call.output_tokens,
            cached_tokens=call.cached_tokens,
            cache_write_tokens=writes,
        ),
    )
    return LLMCallDocument(
        created_at=at,
        step=call.step,
        agent_name=call.agent_name,
        background=True,
        charge_to_budget=False,
        model_requested=call.model,
        model_served=call.model if call.model != UNKNOWN_MODEL_NAME else None,
        input_tokens=call.input_tokens,
        cached_tokens=call.cached_tokens,
        cache_write_tokens=writes,
        output_tokens=call.output_tokens,
        reasoning_tokens=call.reasoning_tokens,
        cost_usd=0.0 if cost is None else cost.total_cost,
        cost_source="unpriced" if cost is None else source,
        backfill_key=hashlib.sha256(key.encode()).hexdigest(),
    )


def rebuilt_row(call: SeenCall) -> LLMCallDocument:
    """Return the ledger row a call Langfuse saw should have written."""
    lane = split_lane_thread(call.thread_id)
    key = (
        f"langfuse|{call.started_at.isoformat(timespec='seconds')}|{call.user_id}|{call.step}"
        f"|{call.model}|{call.input_tokens}|{call.output_tokens}"
    )
    row = _document(call, at=call.ended_at, source="table", key=key)
    return row.model_copy(
        update={
            "user_id": call.user_id,
            "conversation_id": lane.conversation_id if call.user_id else None,
            "lane_thread": lane.lane_thread,
            "duration_ms": round((call.ended_at - call.started_at).total_seconds() * 1000),
        }
    )


def not_in_ledger(calls: Iterable[SeenCall], rows: Sequence[LLMCallDocument]) -> list[SeenCall]:
    """Drop the calls that did write a row, told by their owner, counts and time, and those of deleted accounts.

    A fold or digest serves agent steps of its owner's, so an owner with no row that day had them
    all deleted with the account.
    """
    owners = {row.user_id for row in rows} | {None}
    stored: defaultdict[tuple[str | None, int, int], list[datetime]] = defaultdict(list)
    for row in rows:
        stored[row.user_id, row.input_tokens, row.output_tokens].append(row.created_at)
    return [
        call
        for call in calls
        if call.user_id in owners
        and not any(
            abs(at - call.ended_at) <= _SAME_CALL
            for at in stored[call.user_id, call.input_tokens, call.output_tokens]
        )
    ]


# --- estimates ------------------------------------------------------------------- #


@dataclass(frozen=True)
class DayEvidence:
    """What one UTC day tells about the folds and digests it lost."""

    day: date
    #: The ledger's agent steps of the day, and the share of them Langfuse holds.
    steps: int
    covered_share: float
    lost: tuple[SeenCall, ...]

    @property
    def covered_steps(self) -> float:
        return self.steps * self.covered_share


def is_step(row: LLMCallDocument) -> bool:
    """Whether the row is an agent's own answered step, which Langfuse saw whenever it was up."""
    return row.charge_to_budget and row.status == "ok" and row.input_tokens > 0


def sampled(rows: Iterable[LLMCallDocument]) -> list[LLMCallDocument]:
    """Pick the day's steps to look up: the same ones on every run."""
    steps = [row for row in rows if is_step(row)]
    return sorted(steps, key=lambda row: hashlib.sha256(row.id.encode()).digest())[:SAMPLED_STEPS]


def estimate(evidence: DayEvidence, days: Sequence[DayEvidence]) -> list[LLMCallDocument]:
    """Return rows for the folds and digests of the steps Langfuse does not hold."""
    pool = _pool(evidence, days)
    covered = sum(day.covered_steps for day in pool)
    if not covered:
        return []
    missing = evidence.steps - evidence.covered_steps
    rows: list[LLMCallDocument] = []
    for step in _LOST_STEPS:
        seen = sorted(
            (call for day in pool for call in day.lost if call.step is step),
            key=lambda call: (call.input_tokens, call.output_tokens, call.started_at),
        )
        count = round(missing * len(seen) / covered)
        for index in range(count):
            # Evenly along the seen calls by size, so the copies keep their mix of sizes and models.
            like = seen[int((index + 0.5) * len(seen) / count)]
            at = datetime.combine(evidence.day, time.min, tzinfo=UTC) + _DAY * (index + 0.5) / count
            rows.append(
                _document(
                    like, at=at, source="estimated", key=f"estimate|{evidence.day}|{step}|{index}"
                )
            )
    return rows


def _pool(evidence: DayEvidence, days: Sequence[DayEvidence]) -> list[DayEvidence]:
    """Return the days whose rate stands for this one: itself when covered, else its nearest covered days."""
    if evidence.covered_share >= _COVERED_SHARE:
        return [evidence]
    covered = [day for day in days if day.covered_share >= _COVERED_SHARE]
    before = [day for day in covered if day.day < evidence.day][-_NEIGHBOURS:]
    after = [day for day in covered if day.day > evidence.day][:_NEIGHBOURS]
    return [*before, *after]


# --- the plan --------------------------------------------------------------------- #


@dataclass
class _Month:
    """One month's line of the plan."""

    repriced: int = 0
    before: float = 0.0
    after: float = 0.0
    charged_before: float = 0.0
    charged_after: float = 0.0
    added: Counter[str] = field(default_factory=Counter)
    added_usd: defaultdict[str, float] = field(default_factory=lambda: defaultdict(float))


@dataclass
class Plan:
    """Every correction the run would make."""

    corrections: list[Correction] = field(default_factory=list)
    rebuilt: list[LLMCallDocument] = field(default_factory=list)
    estimated: list[LLMCallDocument] = field(default_factory=list)
    days: list[DayEvidence] = field(default_factory=list)

    def summary(self) -> str:
        """Return the plan by month: rows and dollars of each correction."""
        months: defaultdict[str, _Month] = defaultdict(_Month)
        for each in self.corrections:
            month = months[f"{each.made_at:%Y-%m}"]
            month.repriced += 1
            month.before += each.was_usd
            month.after += each.cost_usd
            if each.charged:
                month.charged_before += each.was_usd
                month.charged_after += each.cost_usd
        for kind, rows in (("found", self.rebuilt), ("estimated", self.estimated)):
            for row in rows:
                month = months[f"{row.created_at:%Y-%m}"]
                what = f"{kind} {row.step}"
                month.added[what] += 1
                month.added_usd[what] += row.cost_usd
        lines: list[str] = []
        for name, month in sorted(months.items()):
            lines.append(
                f"{name}  repriced {month.repriced} rows ${month.before:.2f} -> ${month.after:.2f}"
                f" (charged ${month.charged_before:.2f} -> ${month.charged_after:.2f})"
            )
            lines.extend(
                f"         {what}: {count} rows ${month.added_usd[what]:.2f}"
                for what, count in sorted(month.added.items())
            )
        return "\n".join(lines)

    def coverage(self) -> str:
        """Return each day's steps and the share of them Langfuse holds."""
        return "\n".join(
            f"{day.day}  steps {day.steps}  in Langfuse {day.covered_share:.0%}"
            f"  lost calls found {len(day.lost)}"
            for day in self.days
        )


async def _covered_share(langfuse: LangfuseCalls, rows: Sequence[LLMCallDocument]) -> float:
    steps = sampled(rows)
    if not steps:
        return 0.0
    gate = asyncio.Semaphore(_LOOKUPS_AT_ONCE)

    async def held(row: LLMCallDocument) -> bool:
        ran_for = timedelta(milliseconds=row.duration_ms or 0)
        async with gate:
            near = await langfuse.around(
                row.created_at - ran_for - _LOOKUP_SLACK, row.created_at + _LOOKUP_SLACK
            )
        return any(
            (call.input_tokens, call.output_tokens) == (row.input_tokens, row.output_tokens)
            for call in near
        )

    return sum(await asyncio.gather(*(held(row) for row in steps))) / len(steps)


def _days(start: datetime, end: datetime) -> Iterator[tuple[datetime, datetime]]:
    """Yield the UTC days of the window, its first and last cut to it."""
    while start < end:
        midnight = datetime.combine(start.date(), time.min, tzinfo=UTC) + _DAY
        yield start, min(midnight, end)
        start = midnight


async def make_plan(langfuse: LangfuseCalls) -> Plan:
    """Read every day from the ledger's first call to the recorder's, and plan its corrections."""
    plan = Plan()
    window = await llm_calls_repository.before_recorder()
    if window is None:
        return plan
    for start, end in _days(*window):
        # Only this script gives an old row its step, so a run after one that stopped halfway plans the same.
        rows = [
            row for row in await llm_calls_repository.made_between(start, end) if row.step is None
        ]
        plan.corrections.extend(each for row in rows if (each := corrected(row)) is not None)
        lost = not_in_ledger(await langfuse.lost(start, end), rows)
        plan.rebuilt.extend(rebuilt_row(call) for call in lost)
        plan.days.append(
            DayEvidence(
                day=start.date(),
                steps=sum(map(is_step, rows)),
                covered_share=await _covered_share(langfuse, rows),
                lost=tuple(lost),
            )
        )
    plan.estimated = [row for day in plan.days for row in estimate(day, plan.days)]
    return plan


def write_snapshot(plan: Plan, path: Path) -> None:
    """Write each row about to be repriced as it stands: the record its old price is read back from."""
    # The operator running this names the file; "x" never overwrites one.
    with path.open("x", encoding="utf-8") as snapshot:  # NOSONAR pythonsecurity:S8707
        for each in plan.corrections:
            old = {"id": each.id, "cost_usd": each.was_usd, "cost_source": each.was_source}
            snapshot.write(json.dumps(old) + "\n")


async def apply(plan: Plan) -> tuple[int, int]:
    """Write the plan; return how many rows were repriced and how many added."""
    prices = [
        Repricing(id=each.id, cost_usd=each.cost_usd, cache_write_tokens=each.cache_write_tokens)
        for each in plan.corrections
    ]
    added = [*plan.rebuilt, *plan.estimated]
    repriced = [
        await llm_calls_repository.reprice(prices[at : at + _BATCH])
        for at in range(0, len(prices), _BATCH)
    ]
    inserted = [
        await llm_calls_repository.insert_backfilled(added[at : at + _BATCH])
        for at in range(0, len(added), _BATCH)
    ]
    return sum(repriced), sum(inserted)


async def _backfill(snapshot: Path | None) -> None:
    async with langfuse_calls() as langfuse:
        plan = await make_plan(langfuse)
    print(plan.coverage())
    print(plan.summary())
    if snapshot is None:
        print("dry run; --apply SNAPSHOT writes it, keeping every old price in SNAPSHOT")
        return
    write_snapshot(plan, snapshot)
    repriced, inserted = await apply(plan)
    print(f"repriced {repriced} rows and added {inserted}; old prices in {snapshot}")


def main(argv: Sequence[str] | None = None) -> int:
    """Plan the corrections, and with --apply write them."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument(
        "--apply",
        type=Path,
        metavar="SNAPSHOT",
        help="write the corrections, after saving every old price to this new JSONL file",
    )
    asyncio.run(run_with_postgres(_backfill(parser.parse_args(argv).apply)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
