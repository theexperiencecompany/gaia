"""Check every protocol model: TLC passes it, TLC catches each mutant, and the real code conforms.

One area per folder beside this file (model.py, mutants.py, conformance.py). Folders under
awaiting_founder hold models that fail on a known bug the founder has not decided on; they are not
run here. Every area is replayed; --changed-for limits TLC to the areas whose verdict the change
could move (harness/selection.py). Exits 1 on any failure, printing each one. A conformance that replays Postgres
statements (harness/postgres.py) needs DATABASE_URL to reach one: run under
`bash scripts/ci/test-services.sh exec --`, as the nx target does.
"""

import argparse
import asyncio
from collections.abc import Callable, Coroutine
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass
import importlib.util
import multiprocessing
from multiprocessing.sharedctypes import Synchronized
import os
from pathlib import Path
import sys
import tempfile
import time
import types
from typing import Any

from harness.mutants import Mutant
from harness.selection import areas_to_check
from harness.tlc import PASSED, SetupError, Verdict, check_model, require_java
from harness.traces import Behaviour, leaf_behaviours
from tla_py.release_cache import ReleaseError
from tla_py.tlc_jar import find_jar

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
API = ROOT / "apps" / "api"
sys.path.append(str(HERE.parent))
from changed_files import changed_for

NOT_AREAS = frozenset({"harness", "awaiting_founder", "__pycache__"})
#: TLC jobs at once: each is one JVM; more than the runner's cores only queues them.
MAX_PARALLEL_MODELS = 4
#: Replay processes at once: each boots the app and has its own Postgres database and fake Redis.
MAX_REPLAY_PROCESSES = 4
#: bcrypt's cheapest cost: sign-up replays compare rows and steps, never a hash, and cost 12 was 70% of them.
REPLAY_BCRYPT_ROUNDS = 4

Replay = Callable[[Behaviour], Coroutine[Any, Any, None]]


@dataclass(frozen=True)
class Failure:
    """One way an area failed: which check, and what it printed."""

    area: str
    check: str
    detail: str


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--area", action="append", help="check only this area (repeatable)")
    parser.add_argument(
        "--changed-for",
        metavar="TASK",
        help="run TLC only where the files changes.sh lists for this nx task can move a verdict",
    )
    options = parser.parse_args()
    areas = sorted(
        path.name
        for path in HERE.iterdir()
        if (path / "model.py").is_file() and path.name not in NOT_AREAS
    )
    if options.area:
        unknown = set(options.area) - set(areas)
        if unknown:
            parser.error(
                f"no such area: {', '.join(sorted(unknown))}; areas are {', '.join(areas)}"
            )
        areas = [area for area in areas if area in options.area]
    try:
        require_java()
        jar = find_jar()
    except (SetupError, ReleaseError) as error:
        print(f"verification-python-protocols can't run: {error}")
        sys.exit(1)

    started = time.monotonic()
    modelled = _scoped(areas, options.changed_for) if options.changed_for else areas
    # TLC runs in JVMs while the replays run in their own processes, so the two overlap.
    with ThreadPoolExecutor(1) as background:
        models = background.submit(_check_models, modelled, jar)
        failures = _check_conformance(areas)
        failures = models.result() + failures
    print(f"\n{len(areas)} areas in {time.monotonic() - started:.1f}s.")
    if failures:
        for failure in failures:
            print(f"\nFAILED {failure.area} / {failure.check}\n{failure.detail}")
        sys.exit(1)
    print("Every model holds, every mutant is caught, and the real code conforms.")


def _scoped(areas: list[str], task: str) -> list[str]:
    """Narrow TLC to the areas the change can move, saying which it skips and why."""
    changed = changed_for(task, "py")
    if changed is None:
        print("TLC: every area, as the change has no file scope (a full run, config or lockfile).")
        return areas
    selected = areas_to_check(changed, areas, HERE)
    modelled = [area for area in areas if area in selected]
    skipped = [area for area in areas if area not in selected]
    print(f"TLC: {len(modelled)} of {len(areas)} areas; every area is still replayed.")
    if skipped:
        print(
            "TLC skipped, as their model.py, mutants.py, the harness and TLC are unchanged: "
            + ", ".join(skipped)
        )
    return modelled


def _check_models(areas: list[str], jar: Path) -> list[Failure]:
    """Run every model and every mutant through TLC, in parallel."""
    jobs: list[tuple[str, str, Mutant | None]] = []
    for area in areas:
        jobs.append((area, "model", None))
        jobs += [
            (area, f"mutant: {mutant.change}", mutant) for mutant in _load(area, "mutants").MUTANTS
        ]
    with tempfile.TemporaryDirectory() as scratch, ThreadPoolExecutor(MAX_PARALLEL_MODELS) as pool:
        verdicts = list(pool.map(lambda job: _verdict(job[0], job[2], Path(scratch), jar), jobs))
    failures = []
    for (area, check, mutant), (verdict, seconds) in zip(jobs, verdicts, strict=True):
        held = verdict.code == PASSED if mutant is None else verdict.violated(mutant.breaks)
        if mutant is None:
            outcome = "holds" if held else "VIOLATED"
        else:
            outcome = (
                f"breaks {mutant.breaks}" if held else f"NOT caught (should break {mutant.breaks})"
            )
        print(f"{'ok ' if held else 'BAD'} {area} {check}: {outcome} ({seconds:.1f}s)")
        if not held:
            failures.append(Failure(area, check, verdict.output))
    return failures


def _verdict(area: str, mutant: Mutant | None, scratch: Path, jar: Path) -> tuple[Verdict, float]:
    model = HERE / area / "model.py"
    if mutant is not None:
        mutated = scratch / f"{area}-{abs(hash(mutant.change))}" / "model.py"
        mutated.parent.mkdir()
        mutated.write_text(mutant.apply(model.read_text()))
        model = mutated
    started = time.monotonic()
    return check_model(model, jar), time.monotonic() - started


_WORKER_RUNNER: asyncio.Runner | None = None
# Any Postgres-backed area with more than this many leaf behaviours (e.g. payments_two_sellers:
# 265 behaviours, ~149s on one core) is sharded across all replay workers to eliminate tail straggle.
SHARD_BEHAVIOUR_THRESHOLD = 64


def _check_conformance(areas: list[str]) -> list[Failure]:
    """Replay every area on the real code, a few areas at a time, each process with its own stores."""

    # Dispatch Postgres-backed areas first (largest models first) so heavy areas never tail-straggle.
    def _area_priority(area: str) -> tuple[int, int, str]:
        conformance_path = HERE / area / "conformance.py"
        text = conformance_path.read_text(encoding="utf-8") if conformance_path.is_file() else ""
        uses_pg = 0 if "postgres" in text else 1
        model_path = HERE / area / "model.py"
        size = model_path.stat().st_size if model_path.is_file() else 0
        return (uses_pg, -size, area)

    ordered = sorted(areas, key=_area_priority)
    context = multiprocessing.get_context("spawn")
    processes = min(MAX_REPLAY_PROCESSES, os.cpu_count() or 1)
    tasks: list[tuple[str, int, int]] = []
    for area in ordered:
        conformance_path = HERE / area / "conformance.py"
        text = conformance_path.read_text(encoding="utf-8") if conformance_path.is_file() else ""
        if processes > 1 and "postgres" in text:
            behaviours = leaf_behaviours(HERE / area / "model.py")
            if len(behaviours) > SHARD_BEHAVIOUR_THRESHOLD:
                tasks.extend((area, idx, processes) for idx in range(processes))
                continue
        tasks.append((area, 0, 1))

    worker_count = min(processes, len(tasks))
    failures: list[Failure] = []
    totals: dict[str, int] = dict.fromkeys(ordered, 0)
    max_secs: dict[str, float] = dict.fromkeys(ordered, 0.0)
    first_failure: dict[str, str | None] = dict.fromkeys(ordered)
    with ProcessPoolExecutor(
        worker_count, mp_context=context, initializer=_boot_app, initargs=(context.Value("i", 0),)
    ) as pool:
        for (area, _idx, _total), (behaviours_count, seconds, failure) in zip(
            tasks, pool.map(_replay_area_shard, tasks), strict=True
        ):
            totals[area] += behaviours_count
            max_secs[area] = max(max_secs[area], seconds)
            if failure is not None and first_failure[area] is None:
                first_failure[area] = failure
    for area in ordered:
        failure = first_failure[area]
        print(
            f"{'ok ' if failure is None else 'BAD'} {area} conformance: "
            f"{totals[area]} behaviours on the real code ({max_secs[area]:.1f}s)"
        )
        if failure is not None:
            failures.append(Failure(area, "conformance", failure))
    return failures


def _boot_app(started: "Synchronized[int]") -> None:
    """Boot the app the way the API's tests do, hermetic and vault-free, in one replay process."""
    global _WORKER_RUNNER
    with started.get_lock():
        # The tests' helpers name each worker's database after this, so no two processes share one.
        os.environ["PYTEST_XDIST_WORKER"] = f"gw{started.value}"
        started.value += 1
    sys.path.insert(0, str(API))
    importlib.import_module("tests.offline_env")
    importlib.import_module("app.utils.password_hashing").BCRYPT_ROUNDS = REPLAY_BCRYPT_ROUNDS
    # One persistent event loop per worker so harness/postgres.py's _databases[loop] reuses its pool.
    _WORKER_RUNNER = asyncio.Runner()


def _replay_area_shard(task: tuple[str, int, int]) -> tuple[int, float, str | None]:
    """Replay one strided shard of a model's leaf behaviours on the real code."""
    area, shard_idx, num_shards = task
    replay: Replay = _load(area, "conformance").replay
    all_behaviours = leaf_behaviours(HERE / area / "model.py")
    behaviours = all_behaviours[shard_idx::num_shards] if num_shards > 1 else all_behaviours
    started = time.monotonic()
    runner = _WORKER_RUNNER
    failure = (
        runner.run(_replay_all(replay, behaviours))
        if runner is not None
        else asyncio.run(_replay_all(replay, behaviours))
    )
    return len(behaviours), time.monotonic() - started, failure


async def _replay_all(replay: Replay, behaviours: list[Behaviour]) -> str | None:
    # The timeline tells what a protocol did and decides nothing in it, so its writes are no step.
    timeline = importlib.import_module("tests._harness.timeline").recorded_timeline
    for behaviour in behaviours:
        try:
            with timeline():
                await replay(behaviour)
        except AssertionError as diverged:
            steps = "\n".join(
                f"  {index}. {step.action}{tuple(step.arguments)!r}"
                for index, step in enumerate(behaviour.steps, 1)
            )
            return f"{diverged}\nbehaviour:\n{steps}"
    return None


def _load(area: str, name: str) -> types.ModuleType:
    path = HERE / area / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"{area}_{name}", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"can't load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    os.environ.setdefault("LOG_LEVEL", "ERROR")
    main()
