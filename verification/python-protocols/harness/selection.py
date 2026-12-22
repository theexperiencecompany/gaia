"""Which areas need TLC again: a verdict reads only model.py, mutants.py, the harness and TLC itself."""

import ast
from collections.abc import Iterable, Sequence
from pathlib import Path, PurePosixPath
import sys

PROTOCOLS = PurePosixPath("verification/python-protocols")
TLC_INPUTS = frozenset({"model.py", "mutants.py"})
#: Area files TLC never reads: the replay, and hand-run probes of the real code.
CODE_ONLY_PREFIXES = ("conformance", "probe")
#: Trees no model imports, so a change there cannot move a verdict (see reads_more_than_itself).
PRODUCT_ROOTS = ("apps", "libs")


def areas_to_check(changed: Sequence[str], areas: Iterable[str], here: Path) -> set[str]:
    """Return the areas whose TLC verdicts the changed repo paths could move; unknown means all."""
    known = set(areas)
    selected = {area for area in known if reads_more_than_itself(here / area)}
    for path in map(PurePosixPath, changed):
        if path.is_relative_to(PROTOCOLS):
            parts = path.relative_to(PROTOCOLS).parts
            if parts[0] == "awaiting_founder":
                continue
            if len(parts) == 2 and parts[0] in known:
                if parts[1] in TLC_INPUTS:
                    selected.add(parts[0])
                    continue
                if parts[1].startswith(CODE_ONLY_PREFIXES):
                    continue
        elif path.parts[0] in PRODUCT_ROOTS and path.suffix == ".py":
            continue
        return known
    return selected


def reads_more_than_itself(area: Path) -> bool:
    """Say whether model.py or mutants.py imports anything but the stdlib and the mutant type."""
    for name in TLC_INPUTS:
        for node in ast.walk(ast.parse((area / name).read_text())):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = ["." * node.level + (node.module or "")]
            else:
                continue
            for module in modules:
                if (
                    module != "harness.mutants"
                    and module.split(".")[0] not in sys.stdlib_module_names
                ):
                    return True
    return False
