"""Check every protocol model: TLC passes it, TLC catches each mutant, and the real code conforms.

One area per folder beside this file (model.py, mutants.py, conformance.py). Folders under
awaiting_founder hold models that fail on a known bug the founder has not decided on; they are not
run here. Exits 1 on any failure, printing each one. A conformance that replays Postgres
statements (harness/postgres.py) needs DATABASE_URL to reach one: run under
`bash scripts/ci/test-services.sh exec --`, as the nx target does.
"""

import argparse
import asyncio
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import time
import types
from typing import Any

from harness.mutants import Mutant
from harness.tlc import PASSED, SetupError, Verdict, check_model, require_java
from harness.traces import Behaviour, leaf_behaviours
from tla_py.tlc_jar import TlcJarError, find_jar

HERE = Path(__file__).resolve().parent
API = HERE.parents[1] / "apps" / "api"
NOT_AREAS = frozenset({"harness", "awaiting_founder", "__pycache__"})
#: TLC jobs at once: each is one JVM; more than the runner's cores only queues them.
MAX_PARALLEL_MODELS = 4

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
    except (SetupError, TlcJarError) as error:
        print(f"verification-python-protocols can't run: {error}")
        sys.exit(1)

    started = time.monotonic()
    # TLC runs in JVMs while the replays mostly wait on their stores, so the two overlap.
    with ThreadPoolExecutor(1) as background:
        models = background.submit(_check_models, areas, jar)
        # The replays import the app: boot it the way the API's tests do, hermetic and vault-free.
        sys.path.insert(0, str(API))
        importlib.import_module("tests.offline_env")
        failures = [failure for area in areas for failure in _check_conformance(area)]
        failures = models.result() + failures
    print(f"\n{len(areas)} areas in {time.monotonic() - started:.1f}s.")
    if failures:
        for failure in failures:
            print(f"\nFAILED {failure.area} / {failure.check}\n{failure.detail}")
        sys.exit(1)
    print("Every model holds, every mutant is caught, and the real code conforms.")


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


def _check_conformance(area: str) -> list[Failure]:
    """Replay every leaf behaviour of the model on the real code; report the first that diverges."""
    replay: Replay = _load(area, "conformance").replay
    behaviours = leaf_behaviours(HERE / area / "model.py")
    started = time.monotonic()
    failure = asyncio.run(_replay_all(replay, behaviours))
    print(
        f"{'ok ' if failure is None else 'BAD'} {area} conformance: "
        f"{len(behaviours)} behaviours on the real code ({time.monotonic() - started:.1f}s)"
    )
    return [] if failure is None else [Failure(area, "conformance", failure)]


async def _replay_all(replay: Replay, behaviours: list[Behaviour]) -> str | None:
    for behaviour in behaviours:
        try:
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
