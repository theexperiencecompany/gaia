"""The repo files a properties file imports, transitively, read from the AST."""

import ast
from collections.abc import Iterator
from pathlib import Path
import re

#: Where each first-party package is imported from.
ROOTS = ("apps/api", "apps/voice-agent", "libs")
FIRST_PARTY = frozenset({"app", "tests", "shared", "src"})
#: A dotted first-party name in a string is one patch() or import_module can import.
_NAMED_IN_A_STRING = re.compile(rf"(?:{'|'.join(sorted(FIRST_PARTY))})(?:\.\w+)+")
#: The calls that import a module by a name only known when they run.
_DYNAMIC_IMPORTS = frozenset({"__import__", "import_module"})


#: Each file's imported files, so closures that share most of the app read it once.
Parsed = dict[Path, frozenset[Path]]


class UnknownImportError(Exception):
    """An import this walk can't follow, so the closure would be incomplete."""


def import_closure(source: Path, repo: Path, parsed: Parsed | None = None) -> frozenset[str]:
    """Return the repo paths source imports, directly or not, source included."""
    parsed = {} if parsed is None else parsed
    seen: set[Path] = set()
    queue = [source]
    while queue:
        path = queue.pop()
        if path in seen:
            continue
        seen.add(path)
        if path not in parsed:
            parsed[path] = _imported_files(path, repo)
        queue.extend(parsed[path])
    return frozenset(path.relative_to(repo).as_posix() for path in seen)


def _imported_files(path: Path, repo: Path) -> frozenset[Path]:
    files: set[Path] = set()
    for name, is_required in _imports(path, repo):
        found = _resolve(name, repo)
        if found is None and is_required and name.split(".")[0] in FIRST_PARTY:
            raise UnknownImportError(f"{path.relative_to(repo)} imports {name}: no such module")
        files.update(found or [])
    return frozenset(files)


def _imports(path: Path, repo: Path) -> Iterator[tuple[str, bool]]:
    """Yield each dotted name the file imports, and whether it has to be a module."""
    for node in ast.walk(ast.parse(path.read_text(), str(path))):
        if isinstance(node, ast.Import):
            yield from ((alias.name, True) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                package = _package_of(path, repo)[: len(_package_of(path, repo)) - node.level + 1]
                base = ".".join([*package, *base.split(".")]).strip(".")
            yield base, True
            # A name imported from a package may be its submodule or just an attribute.
            yield from ((f"{base}.{alias.name}", False) for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if _NAMED_IN_A_STRING.fullmatch(node.value):
                parts = node.value.split(".")
                yield from ((".".join(parts[:end]), False) for end in range(2, len(parts) + 1))
        elif isinstance(node, ast.Call) and _is_computed_import(node):
            raise UnknownImportError(
                f"{path.relative_to(repo)}:{node.lineno} imports a module by a computed name"
            )


def _is_computed_import(call: ast.Call) -> bool:
    called = call.func
    name = called.attr if isinstance(called, ast.Attribute) else getattr(called, "id", None)
    return name in _DYNAMIC_IMPORTS and not (call.args and isinstance(call.args[0], ast.Constant))


def _package_of(path: Path, repo: Path) -> tuple[str, ...]:
    for root in ROOTS:
        if path.is_relative_to(repo / root):
            return path.parent.relative_to(repo / root).parts
    raise UnknownImportError(f"{path.relative_to(repo)} has a relative import outside a root")


def _resolve(name: str, repo: Path) -> list[Path] | None:
    """Return the files importing name runs (its own and each parent package's), else None."""
    parts = name.split(".")
    for root in ROOTS:
        here = repo / root
        files: list[Path] = []
        for index, part in enumerate(parts):
            here = here / part
            if here.is_dir():
                files += [init for init in [here / "__init__.py"] if init.is_file()]
            elif index == len(parts) - 1 and here.with_suffix(".py").is_file():
                files.append(here.with_suffix(".py"))
            else:
                break
        else:
            return files
    return None
