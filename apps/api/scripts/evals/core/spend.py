"""Two builds on the same cases: did it still work, and what did it cost.

Success decides first. A build that passes less often than the one before it is refused
whatever it saves, so a cheaper failure can never read as an improvement.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from statistics import mean
from typing import Any

from .journal import RunJournal
from .types import written_as
from .wire_meter import UnpricedModelError

#: A case's outcomes on one side, one record per time it ran, repeats within a run included.
Side = Mapping[str, list[dict[str, Any]]]


class NothingToCompareError(ValueError):
    """The two sides share no case that both metered."""


def load_side(run_dirs: Sequence[Path]) -> Side:
    """Read every run of one build; an errored case measured the outage, not the build."""
    side: dict[str, list[dict[str, Any]]] = {}
    for run_dir in run_dirs:
        if not (run_dir / "journal.jsonl").exists():
            raise FileNotFoundError(f"no eval run at {run_dir}")
        for case_id, record in RunJournal(run_dir.parent, run_dir.name).latest_per_case().items():
            wire = record.get("wire")
            if wire is None or record.get("status") not in ("passed", "failed"):
                continue
            if unpriced := wire.get("unpriced"):
                raise UnpricedModelError(
                    f"{run_dir.name}: {case_id} called {', '.join(unpriced)}, which has no "
                    "[wire_prices] entry in config.toml, so its cost is unknown"
                )
            side.setdefault(written_as(case_id), []).append(record)
    return side


@dataclass(frozen=True)
class CaseSpend:
    """One case on one build, averaged over its runs."""

    #: Exact, so two builds that pass equally often always compare equal.
    passed: Fraction
    usd: float
    calls: float
    cached: float
    seconds: float

    @classmethod
    def of(cls, records: Sequence[Mapping[str, Any]]) -> CaseSpend:
        wires = [r["wire"] for r in records]
        read = sum(w["input"] for w in wires)
        return cls(
            passed=Fraction(sum(r["status"] == "passed" for r in records), len(records)),
            usd=mean(w["usd"] for w in wires),
            calls=mean(w["calls"] for w in wires),
            cached=sum(w["cached"] for w in wires) / read if read else 0.0,
            seconds=mean(r["duration_s"] for r in records),
        )


@dataclass(frozen=True)
class SpendComparison:
    """Every shared case before and after, and the verdict over all of them."""

    cases: Mapping[str, tuple[CaseSpend, CaseSpend]]
    unshared: tuple[str, ...]

    def _total(self, side: int, field: str) -> float:
        return sum(getattr(pair[side], field) for pair in self.cases.values())

    def _passes(self, side: int) -> Fraction:
        return sum((pair[side].passed for pair in self.cases.values()), Fraction(0))

    @property
    def broke(self) -> list[str]:
        """The cases that pass less often than before."""
        return [case for case, (old, new) in self.cases.items() if new.passed < old.passed]

    @property
    def ok(self) -> bool:
        """Whether the new build passes at least as often overall."""
        return self._passes(1) >= self._passes(0)

    def render(self) -> str:
        rows = [f"{'case':<42}{'pass':>11}{'cost':>21}{'calls':>13}{'cached':>13}{'secs':>11}"]
        rows += [
            f"{case[:41]:<42}{_pair(float(old.passed), float(new.passed), '.0%'):>11}"
            f"{_pair(old.usd, new.usd, '.5f'):>21}{_pair(old.calls, new.calls, '.0f'):>13}"
            f"{_pair(old.cached, new.cached, '.0%'):>13}{_pair(old.seconds, new.seconds, '.0f'):>11}"
            for case, (old, new) in sorted(self.cases.items())
        ]
        count = len(self.cases)
        old_usd, new_usd = self._total(0, "usd"), self._total(1, "usd")
        rows += [
            "",
            f"passes: {float(self._passes(0)):.1f} -> {float(self._passes(1)):.1f} of {count}",
            f"cost:   ${old_usd:.4f} -> ${new_usd:.4f} ({_change(old_usd, new_usd)})",
            f"calls:  {self._total(0, 'calls'):.0f} -> {self._total(1, 'calls'):.0f}",
        ]
        if self.broke:
            rows.append(f"pass less often now: {', '.join(self.broke)}")
        if self.unshared:
            rows.append(f"left out, on one side only: {', '.join(self.unshared)}")
        rows.append("VERDICT: ok" if self.ok else "VERDICT: refused, it succeeds less often")
        return "\n".join(rows)


def _pair(old: float, new: float, spec: str) -> str:
    return f"{old:{spec}}>{new:{spec}}"


def _change(old: float, new: float) -> str:
    return f"{(new - old) / old:+.0%}" if old else "no cost before"


def compare(before: Side, after: Side) -> SpendComparison:
    """Compare the cases both sides ran and metered."""
    shared = sorted(before.keys() & after.keys())
    if not shared:
        raise NothingToCompareError("the two sides share no metered case")
    return SpendComparison(
        cases={c: (CaseSpend.of(before[c]), CaseSpend.of(after[c])) for c in shared},
        unshared=tuple(sorted(before.keys() ^ after.keys())),
    )
