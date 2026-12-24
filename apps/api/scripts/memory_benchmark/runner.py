"""Benchmark runner: retain turns then probe, one fresh user_id per scenario.

Each session runs at base_date + its day_offset on the engine's benchmark clock
(replay.benchmark_clock), and the probes at the day of the last one.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import UTC, datetime, timedelta
import time

from app.constants.memory import MemorySourceType
from app.memory import ingestion
from app.memory.engine import memory_engine
from app.models.memory_models import MemorySearchResult

from .dataset import Probe, ProbeResult, Scenario
from .replay import set_benchmark_now
from .users import benchmark_user_id, create_user, delete_user

#: Scenarios run at once: enough to be quick, few enough for a laptop database.
SCENARIO_CONCURRENCY = 8

BASE_DATE = datetime(2026, 1, 10, 12, 0, 0, tzinfo=UTC)  # base "today" for all runs


async def _retain_at(
    user_id: str, conversation_id: str, messages: list[dict[str, str]], turn_date: datetime
) -> None:
    """Retain one conversation as if it happened at turn_date."""
    set_benchmark_now(turn_date)
    await ingestion.retain(
        user_id=user_id,
        messages=messages,
        source_type=MemorySourceType.CONVERSATION,
        conversation_id=conversation_id,
        now=turn_date,
    )


def _extract_text(result: MemorySearchResult) -> str:
    """Pull plain text out of a MemorySearchResult."""
    return " | ".join(m.content for m in result.memories)


def _score_probe(recalled_text: str, probe: Probe) -> tuple[bool, list[str], list[str]]:
    """Return (passed, missing_terms, forbidden_found).

    A DISTRACTOR_ROBUSTNESS probe is judged on the first result alone: Jake's age may come
    back when Marcus's is asked for, as long as Marcus's comes first.
    """
    lower = recalled_text.lower()
    if probe.get("first_result_only"):
        lower = lower.split(" | ", 1)[0]

    missing = [term for term in probe["must_contain"] if term.lower() not in lower]
    forbidden = [term for term in probe["must_not_contain"] if term.lower() in lower]

    is_negative = probe.get("is_negative", False)
    if is_negative:
        # Negative abstention: pass when recalled text is short / empty.
        # We penalise if the engine returns more than 200 chars of fabricated content.
        passed = len(recalled_text.strip()) < 200
    else:
        passed = len(missing) == 0 and len(forbidden) == 0

    return passed, missing, forbidden


async def run_scenario(scenario: Scenario) -> list[ProbeResult]:
    """Run one scenario end-to-end with an isolated user_id."""
    user_id = benchmark_user_id(str(scenario["id"]))
    offsets = sorted({turn.get("day_offset", 0) for turn in scenario["turns"]})
    results: list[ProbeResult] = []

    try:
        await create_user(user_id, [f"{user_id}-{offset}" for offset in offsets])
        # ── Ingestion phase ──────────────────────────────────────────────
        # Group consecutive turns that share the same day_offset into one
        # retain() call (realistic: a whole conversation in one session).
        current_offset: int | None = None
        session_messages: list[dict[str, str]] = []

        for turn in scenario["turns"]:
            offset = turn.get("day_offset", 0)
            if current_offset is None:
                current_offset = offset
            if offset != current_offset:
                # Flush previous session
                turn_date = BASE_DATE + timedelta(days=current_offset)
                await _retain_at(
                    user_id, f"{user_id}-{current_offset}", session_messages, turn_date
                )
                session_messages = []
                current_offset = offset
            session_messages.append({"role": turn["role"], "content": turn["content"]})

        if session_messages and current_offset is not None:
            turn_date = BASE_DATE + timedelta(days=current_offset)
            await _retain_at(user_id, f"{user_id}-{current_offset}", session_messages, turn_date)

        # ── Probe phase ──────────────────────────────────────────────────
        for probe in scenario["probes"]:
            t0 = time.perf_counter()
            # Pass user_id and query as positional args: the @Cacheable key
            # generator reads args[0]/args[1] and fails if they're kwargs.
            recalled = await memory_engine.recall(user_id, probe["query"])
            latency = time.perf_counter() - t0

            recalled_text = _extract_text(recalled)
            passed, missing, forbidden = _score_probe(recalled_text, probe)

            results.append(
                {
                    "scenario_id": scenario["id"],
                    "category": scenario["category"],
                    "probe": probe["query"],
                    "description": probe["description"],
                    "passed": passed,
                    "latency_s": round(latency, 3),
                    "recalled_text": recalled_text[:2000],
                    "must_contain": probe["must_contain"],
                    "must_not_contain": probe["must_not_contain"],
                    "missing_terms": missing,
                    "forbidden_found": forbidden,
                    "is_negative": probe.get("is_negative", False),
                }
            )

    except Exception as exc:
        # Capture harness errors as failed probes so the report stays complete.
        for probe in scenario["probes"]:
            results.append(
                {
                    "scenario_id": scenario["id"],
                    "category": scenario["category"],
                    "probe": probe["query"],
                    "description": probe["description"],
                    "passed": False,
                    "latency_s": 0.0,
                    "recalled_text": f"[ERROR: {exc}]",
                    "must_contain": probe["must_contain"],
                    "must_not_contain": probe["must_not_contain"],
                    "missing_terms": probe["must_contain"],
                    "forbidden_found": [],
                    "is_negative": probe.get("is_negative", False),
                }
            )
    finally:
        # Best-effort teardown of the throwaway benchmark user; a failure here
        # must not mask the probe results the caller is about to read.
        with suppress(Exception):
            await delete_user(user_id)

    return results


async def run_all_scenarios(scenarios: list[Scenario]) -> list[ProbeResult]:
    """Run scenarios a few at a time and return every probe's result, in scenario order."""
    slots = asyncio.Semaphore(SCENARIO_CONCURRENCY)

    async def run(scenario: Scenario) -> list[ProbeResult]:
        async with slots:
            results = await run_scenario(scenario)
        passed = sum(1 for result in results if result["passed"])
        print(f"  {scenario['id']} ({scenario['category']}): {passed}/{len(results)}", flush=True)
        return results

    return [
        result
        for results in await asyncio.gather(*(run(scenario) for scenario in scenarios))
        for result in results
    ]
