"""The checks a run was told to run alone, named as GitHub shows them.

The merge queue asks for this after a batch fails: it reruns the check that failed on each PR
by itself (ci.yml's `only` input), so it can tell which PR broke it.
"""

from __future__ import annotations

import json
import os
import re

ONLY_ENV = "ONLY_CHECKS"
# Jobs whose `name:` in ci.yml is not their id.
JOB_IDS = {"mutation": "test-mutation"}
# They run on every run, and the gate only repeats what another job found.
ALWAYS_RUN = frozenset({"detect", "quality-gate"})
PYTHON_JOB = "test-python"
# `test-python (unit-a)`, `web-build / cf-build`, `web-e2e-screen (1/5)`.
CHECK_NAME = re.compile(r"(?P<job>[\w-]+)(?: \((?P<member>.+)\)| / .+)?")


class UnknownCheckError(ValueError):
    """A name no job of ci.yml answers to: running nothing would read as a pass."""


def _parsed(names: list[str]) -> list[tuple[str, str | None]]:
    parsed: list[tuple[str, str | None]] = []
    for name in names:
        match = CHECK_NAME.fullmatch(name)
        if match is None:
            raise UnknownCheckError(f"not a ci.yml check: {name!r}")
        parsed.append((JOB_IDS.get(match["job"], match["job"]), match["member"]))
    return parsed


def requested() -> list[str]:
    """Return the check names this run is limited to; empty means every check."""
    raw: object = json.loads(os.environ.get(ONLY_ENV) or "[]")
    names = [name for name in raw if isinstance(name, str)] if isinstance(raw, list) else None
    if names is None or names != raw:
        raise UnknownCheckError(f"{ONLY_ENV} is not a JSON list of check names: {raw!r}")
    return names


def jobs(names: list[str], known: set[str]) -> frozenset[str]:
    """Return the ci.yml jobs these checks belong to, each one of `known`."""
    wanted = {job for job, _ in _parsed(names)}
    unknown = wanted - known - ALWAYS_RUN
    if unknown:
        raise UnknownCheckError(f"no job of ci.yml runs alone as: {', '.join(sorted(unknown))}")
    if wanted <= ALWAYS_RUN - {"detect"}:
        raise UnknownCheckError("quality-gate only repeats other jobs: name the job that failed")
    return frozenset(wanted - ALWAYS_RUN)


def python_slices(names: list[str]) -> frozenset[str]:
    """Return the test-python slices these checks name."""
    return frozenset(member for job, member in _parsed(names) if job == PYTHON_JOB and member)
