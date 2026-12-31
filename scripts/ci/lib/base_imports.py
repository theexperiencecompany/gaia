"""Which test files of a PR can load on its base, read off their imports and nothing run.

The regression proof runs the PR's tests against the base's product code. A test module that needs
product code the PR adds cannot run there because the fix is missing. A conftest or a factory that
does says nothing of the tests around it, so for those the base's own version stands in.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass, field
import functools
from pathlib import Path
import re
import tomllib
from typing import cast

#: The package of the tests and of their support (factories, fakes): none of it is product code.
TESTS = "tests"
_MISSING_NAMES = (
    re.compile(r"cannot import name '(?P<name>\w+)' from '(?P<module>[\w.]+)'"),
    re.compile(r"module '(?P<module>[\w.]+)' has no attribute '(?P<name>\w+)'"),
    # mock's and monkeypatch's word for a name a test replaces in a module that lacks it.
    re.compile(
        r"<module '(?P<module>[\w.]+)' from '[^']*'> (?:does not have the|has no) attribute '(?P<name>\w+)'"
    ),
)
_MISSING_MODULE = re.compile(r"No module named '(?P<module>[\w.]+)'")


def _importable_roots(repo: Path) -> list[Path]:
    """Return the directories ``repo``'s uv workspace members install packages from.

    A member's roots are its setuptools ``packages.find.where`` (default ``.``), so a new
    workspace member or a moved package dir is picked up without touching this file.
    """
    workspace = tomllib.loads((repo / "pyproject.toml").read_text())["tool"]["uv"]["workspace"]
    roots: list[Path] = []
    for pattern in workspace["members"]:
        for member in sorted(repo.glob(pattern)):
            config = tomllib.loads((member / "pyproject.toml").read_text())
            find = config.get("tool", {}).get("setuptools", {}).get("packages", {}).get("find", {})
            roots += [member / where for where in find.get("where", ["."])]
    return roots


@functools.cache
def _names_and_imports(source: Path) -> tuple[frozenset[str], tuple[tuple[int, str, str], ...]]:
    """Return what ``source`` binds at module level, and each import there as (level, module, name)."""
    names: set[str] = set()
    imports: list[tuple[int, str, str]] = []
    for node in ast.parse(source.read_text()).body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(n.id for t in node.targets for n in ast.walk(t) if isinstance(n, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.TypeAlias):
            names.add(node.name.id)
        elif isinstance(node, ast.Import | ast.ImportFrom):
            names.update(a.asname or a.name.split(".")[0] for a in node.names)
            if isinstance(node, ast.ImportFrom):
                imports += [(node.level, node.module or "", a.name) for a in node.names]
            else:
                imports += [(0, a.name, "") for a in node.names]
    return frozenset(names), tuple(imports)


@dataclass(frozen=True)
class Tree:
    """One checkout's importable packages."""

    repo: Path
    roots: list[Path] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "roots", _importable_roots(self.repo))

    def source_of(self, module: str) -> Path | None:
        """Return the file that defines dotted ``module``, if there is one."""
        for root in self.roots:
            stem = root.joinpath(*module.split("."))
            for candidate in (stem.with_suffix(".py"), stem / "__init__.py"):
                if candidate.is_file():
                    return candidate
        return None

    def _has(self, module: str) -> bool:
        """Whether ``module`` can be imported: a file, or a folder of them with no __init__.py."""
        folders = (root.joinpath(*module.split(".")) for root in self.roots)
        return self.source_of(module) is not None or any(
            next(folder.glob("*.py"), None) is not None for folder in folders
        )

    def provides(self, module: str, name: str) -> bool:
        """Whether ``from module import name`` resolves: a bound name or a submodule; without a name, the module."""
        source = self.source_of(module)
        if not name or name == "*":
            return self._has(module)
        bound = source is not None and name in _names_and_imports(source)[0]
        return bound or self._has(f"{module}.{name}")

    def imports_of(self, module: str) -> Iterator[tuple[str, str]]:
        """Yield what ``module`` imports as it loads, as (module, name), relative ones made whole."""
        source = self.source_of(module)
        if source is None:
            return
        package = module if source.name == "__init__.py" else module.rpartition(".")[0]
        for level, imported, name in _names_and_imports(source)[1]:
            if not level:
                yield imported, name
                continue
            above = package.split(".")[: len(package.split(".")) - level + 1]
            yield ".".join([*above, *([imported] if imported else [])]), name


def _loads(module: str, name: str) -> list[tuple[str, str]]:
    """Return what ``from module import name`` may load, each with the name taken from it: name may be a submodule."""
    return [(module, name), (f"{module}.{name}", "")] if name else [(module, "")]


def _is_tests(module: str) -> bool:
    return module.split(".")[0] == TESTS


@dataclass(frozen=True)
class Imports:
    """What the PR's checkout and its base's can each import."""

    head: Tree
    base: Tree

    def adds(self, module: str, name: str) -> bool:
        """Whether the PR's source defines this and the base's does not."""
        return self.head.provides(module, name) and not self.base.provides(module, name)

    def product_behind(self, module: str, seen: frozenset[str] = frozenset()) -> str | None:
        """Name the product code the PR adds that its test file ``module`` needs to load, itself or by more test files."""
        if module in seen:
            return None
        for imported, name in self.head.imports_of(module):
            if not _is_tests(imported):
                if self.adds(imported, name):
                    return name or imported
                continue
            for behind, _ in _loads(imported, name):
                found = self.product_behind(behind, seen | {module})
                if found is not None:
                    return found
        return None

    def missing_in(self, error: str) -> str | None:
        """Name the product code ``error`` says base lacks when the PR adds it, else None.

        New test support is no such code: what counts is the product code behind it.
        """
        named = next(filter(None, (pattern.search(error) for pattern in _MISSING_NAMES)), None)
        missing = named or _MISSING_MODULE.search(error)
        if missing is None:
            return None
        module = cast("str", missing["module"])
        name = cast("str", named["name"]) if named else ""
        if not self.adds(module, name):
            return None
        return self.product_behind(module) if _is_tests(module) else name or module

    def bases_own(self, support: set[str], proved: set[str]) -> set[str]:
        """Return which test files are the base's own version in its run; ``proved`` are never among them.

        That is the PR's support that needs product code the PR adds, and whatever a stand-in
        imports in turn that the PR no longer has, or has in a version that would not do for it.
        """
        own = {each for each in support - proved if self.product_behind(each) is not None}
        unread = list(own)
        while unread:
            for imported, name in self.base.imports_of(unread.pop()):
                for module, taken in _loads(imported, name):
                    is_ours = _is_tests(module) and self.base.source_of(module) is not None
                    if not is_ours or module in own | proved:
                        continue
                    if not self.head.provides(module, taken) or self.product_behind(module):
                        own.add(module)
                        unread.append(module)
        return own
