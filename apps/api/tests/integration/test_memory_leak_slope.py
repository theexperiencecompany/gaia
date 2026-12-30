"""Steady-state leak-slope guard for the API's long-lived runtime paths.

Runs 2 warmup rounds + 5 measured rounds across the exact paths that previously drove
unbounded memory climbs in production:
- PreparedFolds + outcome_of(task) summarization fold lifecycle (#2953)
- StructuredTool.described deferred tool materialization + LRU cap (#2951)
- Wide-event log_context open/close lifecycles

Fails with the top 10 growing tracemalloc call sites if steady-state live objects or
Linux VmRSS climb past the ratcheted ceilings in scripts/ci/lib/memory_budgets.py.
"""

from __future__ import annotations

import asyncio
import gc
import json
from pathlib import Path
import tracemalloc
from typing import cast

from composio.utils.shared import json_schema_to_model
from langchain_core.messages import AIMessage, HumanMessage
import pytest

from app.agents.middleware.prepared_folds import PreparedFold, PreparedFolds, outcome_of
from app.constants.integrations import BUILT_COMPOSIO_TOOLS_MAX
from app.services.composio.langchain_composio_service import (
    StructuredTool,
    _built,
    _JsonSchema,
    _ToolDefinition,
    _ToolParts,
)
from shared.py.wide_events import log, log_context
from tests.integration.test_load_on_use_startup import load_memory_budgets

_MEMORY_BUDGETS = load_memory_budgets()
OBJECT_GROWTH_BUDGET_PCT = float(_MEMORY_BUDGETS["api:steady_state_object_growth_pct"])
RSS_GROWTH_BUDGET_MB = float(_MEMORY_BUDGETS["api:steady_state_rss_growth_mb"])


def _linux_rss_mb() -> float | None:
    status = Path("/proc/self/status")
    if not status.is_file():
        return None
    for line in status.read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024.0
    return None


def _make_tool_definition(index: int) -> _ToolDefinition:
    schema = {
        "title": f"SynthTool{index}",
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": f"Search query {index}"},
            "limit": {"type": "integer", "description": "Max items"},
        },
        "required": ["query"],
    }

    def _build(parsed: _JsonSchema) -> _ToolParts:
        return _ToolParts(
            args_schema=json_schema_to_model(cast(dict[str, object], parsed)),
            func=lambda **_kwargs: {"data": {"ok": True}, "successful": True, "error": None},
        )

    return _ToolDefinition(input_schema=json.dumps(schema), build=_build)


async def _run_steady_state_round(folds: PreparedFolds, round_idx: int) -> None:
    for user_idx in range(25):
        thread_id = f"thread-{round_idx}-{user_idx}"
        async with log_context(
            "memory_soak_turn",
            user_id=f"507f1f77bcf86cd79943{user_idx:04x}",
            thread_id=thread_id,
        ):
            log.set(round_idx=round_idx, user_idx=user_idx)
            log.set_ns("chat", tokens=128 + user_idx)

            # Exercise PreparedFolds + outcome_of task release (guards #2953).
            payload = "x" * 2048

            async def _summarize(text: str = payload) -> str | None:
                return f"summary:{len(text)}"

            task = asyncio.create_task(_summarize())
            fold = PreparedFold(
                folded=[
                    HumanMessage(id=f"h-{round_idx}-{user_idx}", content=payload),
                    AIMessage(id=f"a-{round_idx}-{user_idx}", content=payload),
                ],
                summary=outcome_of(task),
            )
            folds.add(thread_id, fold)
            await task
            taken = folds.take(thread_id)
            assert taken is not None
            assert await taken.summary == f"summary:{len(payload)}"

    # Exercise deferred StructuredTool materialization across distinct tool schemas (guards #2951).
    base = round_idx * 40
    for idx in range(base, base + 40):
        definition = _make_tool_definition(idx)
        tool = StructuredTool.described(
            definition,
            name=f"SYNTH_TOOL_{idx}",
            description=f"Synthetic tool {idx}",
            metadata={"toolkit": "synth"},
        )
        assert tool.args_schema is not None


@pytest.mark.integration
async def test_api_steady_state_memory_stays_flat() -> None:
    """After warmup, repeated multi-user turns and tool builds must not grow live objects or RSS."""
    folds = PreparedFolds()
    _built.cache_clear()

    # 2 warmup rounds populate caches and module-level tables.
    for warmup in range(2):
        await _run_steady_state_round(folds, warmup)
    gc.collect()

    tracemalloc.start()
    try:
        # Round 2 is the post-warmup baseline; rounds 3..6 are measured steady state.
        await _run_steady_state_round(folds, 2)
        gc.collect()
        baseline_objs = len(gc.get_objects())
        baseline_rss = _linux_rss_mb()
        snap_first = tracemalloc.take_snapshot()

        for measured in range(3, 7):
            await _run_steady_state_round(folds, measured)
        gc.collect()
        final_objs = len(gc.get_objects())
        final_rss = _linux_rss_mb()
        snap_last = tracemalloc.take_snapshot()
        top_sites = [str(stat) for stat in snap_last.compare_to(snap_first, "lineno")[:10]]
    finally:
        tracemalloc.stop()
        _built.cache_clear()

    assert _built.cache_info().currsize <= BUILT_COMPOSIO_TOOLS_MAX
    assert folds._by_thread == {}
    assert folds._expiries == {}

    growth_pct = ((final_objs - baseline_objs) / max(baseline_objs, 1)) * 100.0
    assert growth_pct <= OBJECT_GROWTH_BUDGET_PCT, (
        f"API steady-state GC objects grew {growth_pct:.2f}% "
        f"({baseline_objs} -> {final_objs}, budget {OBJECT_GROWTH_BUDGET_PCT}%). "
        f"Top tracemalloc growth sites:\n" + "\n".join(top_sites)
    )
    if baseline_rss is not None and final_rss is not None:
        rss_delta = final_rss - baseline_rss
        assert rss_delta <= RSS_GROWTH_BUDGET_MB, (
            f"API steady-state VmRSS grew {rss_delta:.1f} MB "
            f"({baseline_rss:.1f} -> {final_rss:.1f} MB, budget {RSS_GROWTH_BUDGET_MB} MB). "
            f"Top tracemalloc growth sites:\n" + "\n".join(top_sites)
        )
