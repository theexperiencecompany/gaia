#!/usr/bin/env python3
"""vulture, keeping what it read in each file: only a changed file is parsed again.

vulture collects every file's definitions and used names, then reports the definitions no file
uses. The collecting is 20 s of CPU for the repo and one file's part of it depends on that file
alone; the report is vulture's own. Reads vulture's own configuration, [tool.vulture] in the
pyproject.toml of the working directory. scripts/dead-code-check.sh runs it.
"""

from __future__ import annotations

import hashlib
from os import PathLike
from pathlib import Path
from typing import TypedDict, cast, override

from _file_facts import FactStore, lint_version
from vulture import __version__, core
from vulture.config import make_config
from vulture.utils import ExitCode

_COLLECTIONS = (
    "defined_attrs",
    "defined_classes",
    "defined_funcs",
    "defined_imports",
    "defined_methods",
    "defined_props",
    "defined_vars",
    "unreachable_code",
)
_Item = tuple[str, str, int, int, str, int]


class _Fact(TypedDict):
    #: Each collection's items: name, type, first and last line, message, confidence.
    defined: dict[str, list[_Item]]
    used: list[str]


class CachedVulture(core.Vulture):
    """Vulture whose scan of one file is read back when the file and the ignore lists are the same."""

    def __init__(self, *, ignore_names: list[str], ignore_decorators: list[str]) -> None:
        super().__init__(ignore_names=ignore_names, ignore_decorators=ignore_decorators)
        self._store = FactStore(
            "vulture", f"{__version__}-{lint_version(Path(__file__).resolve().parent)}"
        )
        self._context = repr((ignore_names, ignore_decorators))
        self._used: list[str] = []

    @override
    def scan(self, code: str, filename: str | PathLike[str] = "") -> None:
        named = f"{self._context}\0{filename}\0{code}"
        key = hashlib.sha256(named.encode()).hexdigest()
        fact = cast("_Fact | None", self._store.facts.get(key))
        if fact is None:
            alone = core.Vulture(
                ignore_names=self.ignore_names, ignore_decorators=self.ignore_decorators
            )
            alone.scan(code, filename=filename)
            if alone.exit_code != ExitCode.NoDeadCode:
                # It would not parse, which vulture has printed: nothing worth keeping.
                self.exit_code = alone.exit_code
                return
            fact = _fact(alone)
            self._store.facts[key] = fact
        self._used.append(key)
        path = Path(filename)
        for name, items in fact["defined"].items():
            getattr(self, name).extend(
                core.Item(defined, typ, path, first, last, message, confidence)
                for defined, typ, first, last, message, confidence in items
            )
        self.used_names.update(fact["used"])

    def save(self) -> None:
        self._store.save(self._used)


def _fact(scanned: core.Vulture) -> _Fact:
    return {
        "defined": {
            name: [
                (i.name, i.typ, i.first_lineno, i.last_lineno, i.message, i.confidence)
                for i in getattr(scanned, name)
            ]
            for name in _COLLECTIONS
        },
        "used": sorted(scanned.used_names),
    }


def main() -> int:
    """Run vulture as its own command does, from the configuration in the working directory."""
    config = make_config()
    scanner = CachedVulture(
        ignore_names=config["ignore_names"], ignore_decorators=config["ignore_decorators"]
    )
    scanner.scavenge(config["paths"], exclude=config["exclude"])
    scanner.save()
    return int(
        scanner.report(min_confidence=config["min_confidence"], sort_by_size=config["sort_by_size"])
    )


if __name__ == "__main__":
    raise SystemExit(main())
