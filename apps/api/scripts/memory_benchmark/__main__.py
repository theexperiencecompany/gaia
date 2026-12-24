"""Run the GAIA memory scenarios: uv run python -m scripts.memory_benchmark [scenario-id ...]

The real pipeline on the app's own model route, against a local database. Model and embedding
answers are cached on disk (replay.py), so a rerun pays only for what a change reached.
"""

import asyncio
from pathlib import Path
import sys
import time

from app.agents.llm.client import register_llm_providers
from app.db.postgresql import init_postgresql_engine

from .dataset import SCENARIOS
from .replay import DEFAULT_CACHE_PATH, ReplayCache, scored_model
from .report import generate_report, print_summary
from .runner import run_all_scenarios

#: Below this share of probes the run exits 1.
PASS_FLOOR = 0.5


async def main(wanted: list[str]) -> int:
    init_postgresql_engine()
    register_llm_providers()
    model = await scored_model()
    print(f"Memory model: {model}")
    chosen = [scenario for scenario in SCENARIOS if not wanted or scenario["id"] in wanted]
    cache = ReplayCache(DEFAULT_CACHE_PATH, model=model)
    started = time.perf_counter()
    with cache.install():
        results = await run_all_scenarios(chosen)
    print(
        f"\nWall time {time.perf_counter() - started:.1f}s, "
        f"{cache.hits} answers reused, {cache.misses} paid for\n"
    )
    if not wanted:
        generate_report(results, output_path=Path(__file__).parent / "benchmark_report.md")
    print_summary(results)
    passed = sum(1 for result in results if result["passed"])
    return 0 if results and passed / len(results) >= PASS_FLOOR else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
