"""Narrow a parsed YAML or JSON value, failing the test when the document holds another shape."""

from __future__ import annotations

from typing import Any, cast


def mapping(value: object) -> dict[str, Any]:
    """Return value as a mapping, or fail naming what the document held instead."""
    assert isinstance(value, dict), f"expected a mapping, got {value!r:.200}"
    return cast("dict[str, Any]", value)


def sequence(value: object) -> list[Any]:
    """Return value as a list, or fail naming what the document held instead."""
    assert isinstance(value, list), f"expected a list, got {value!r:.200}"
    return value


def job_steps(job: object) -> list[dict[str, Any]]:
    """Return a job's or composite's steps in file order, those inside a parallel group included."""
    return [
        mapping(step)
        for entry in sequence(mapping(job).get("steps") or [])
        for step in (sequence(entry["parallel"]) if "parallel" in mapping(entry) else [entry])
    ]
