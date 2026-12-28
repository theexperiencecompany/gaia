"""A docstring states the contract; it does not narrate, decorate, or repeat.

Ruff's ``D``/``DOC`` rules check a docstring's shape. This rule checks what is
inside it — the eight patterns that made 900+ docstrings in ``app/`` read like
pasted PR descriptions:

  DS1  longer than 6 lines (function) / 12 (class) / 15 (module)
  DS2  backticks — Google style is plain text; nothing here renders markup
  DS3  RST/Sphinx markup: ``x``, :param, :returns:, :raises:, .. note::, >>>
  DS4  a ``test_*`` docstring longer than one line — the test name is the doc
  DS5  a summary that only restates the function name
  DS6  an Args entry that only restates the argument name
  DS7  a type inside an Args entry — the signature already carries it
  DS8  an Examples section — prose code rots; the call sites are the examples

Docstrings that are runtime data are skipped, never rewritten. Two sources,
never duplicated against each other:

- The ONE source of truth for "this whole file's docstrings are runtime
  data, not prose" is root pyproject.toml's own
  ``[tool.ruff.lint.per-file-ignores]`` -- whichever globs already carry
  ``"D"`` (route handlers feeding OpenAPI, ``@tool`` bodies, pydantic
  models/schemas, argparse ``--help`` scripts, …). A file matched by one of
  those globs is skipped entirely here too, so the two never drift.
- What ruff's per-file config cannot see, because it is not file-shaped:
  ``@tool`` / ``@custom_tool`` / ``@with_doc``-decorated functions,
  ``@router.*`` handlers, ``BaseModel``/``BaseSettings``/``BaseTool``
  subclasses anywhere, and a ``BaseModel``/``TypedDict`` whose name is
  passed to ``with_structured_output``/``bind_tools`` anywhere in the tree
  (a literal class name only -- a schema threaded through a variable or a
  wrapper function is invisible to this).

No allowlist and no ``noqa`` — the cleanup that introduced this rule brought
``app/`` and ``tests/`` to zero, and a finding is fixed by shortening.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterator
from pathlib import Path
import re
from typing import NamedTuple, TypedDict, cast

from _common import Violation, find_repo_root, read_module, ruff_exempt_files, walk
from _file_facts import Extraction, file_facts

Documented = ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef

RULE = "docstring-content"
WHY = (
    "a docstring that narrates, decorates or restates the signature costs every "
    "reader time and tells them nothing the code does not"
)
DOC = "tools/lints/README.md#docstring-content"

#: Runs on ``tests/`` too — DS4 lives there, and a backtick is a backtick.
INCLUDES_TESTS = True

FUNCTION_MAX_LINES = 6
CLASS_MAX_LINES = 12
MODULE_MAX_LINES = 15

#: Decorators whose docstring is consumed at runtime as a tool description;
#: bare (``@tool``) or dotted (``@composio.tools.custom_tool(...)``).
_RUNTIME_DECORATORS = frozenset({"tool", "custom_tool", "with_doc"})
#: Route registrations feed OpenAPI. Only the dotted form (``@router.patch``)
#: counts — a bare ``@patch`` is ``unittest.mock.patch``.
_ROUTE_METHODS = frozenset({"get", "post", "put", "patch", "delete", "api_route", "websocket"})
#: Base classes whose class docstring becomes a schema description. Subclasses
#: of these defined anywhere in the app (CamelModel, StoredDocument, …) count too.
_RUNTIME_BASES = frozenset({"BaseModel", "BaseSettings", "BaseTool", "BaseToolkit"})
#: Calls whose argument is a structured-output/tool schema, not app logic.
_STRUCTURED_OUTPUT_CALLS = frozenset({"with_structured_output", "bind_tools"})
#: Base classes a structured-output schema is allowed to be.
_STRUCTURED_OUTPUT_BASES = frozenset({"BaseModel", "TypedDict"})
#: Used only when no pyproject.toml is found above the scanned files (e.g. an
#: isolated tmp_path test tree) -- this file's own repo, not a hardcoded fact
#: about whichever tree is actually being scanned.
_DEFAULT_APP_ROOT = Path(__file__).resolve().parents[2] / "apps" / "api" / "app"
#: Set by run.py's ``--repo-root`` when auto-detection (walking up from the
#: scanned files to a pyproject.toml) can't find the right tree.
_REPO_ROOT_OVERRIDE: Path | None = None


def set_repo_root(path: Path | None) -> None:
    """Override repo-root auto-detection, for scanning a tree other than this file's own."""
    global _REPO_ROOT_OVERRIDE
    _REPO_ROOT_OVERRIDE = path


def _repo_root_for(files: list[Path]) -> Path | None:
    return _REPO_ROOT_OVERRIDE or find_repo_root(files)


def _app_root_for(files: list[Path]) -> Path:
    repo_root = _repo_root_for(files)
    return (repo_root / "apps" / "api" / "app") if repo_root else _DEFAULT_APP_ROOT


_RST = re.compile(r"``|:param\b|:returns?:|:raises?:|:type\b|:rtype:|\.\. \w+::|^\s*>>>", re.M)
_EXAMPLES = re.compile(r"^\s*Examples?\s*:\s*$", re.M)
_ARGS_SECTION = re.compile(r"^\s*(?:Args|Arguments)\s*:\s*\n((?:[ \t]+\S.*\n?)+)", re.M)
_ARGS_ENTRY = re.compile(r"\s*(\*{0,2}\w+)\s*(\([^)]*\))?\s*:\s*(.*)")

#: Words that carry no information on their own; a description made only of
#: these plus the name's own tokens is a restatement.
_FILLER = frozenset(
    (
        "the",
        "a",
        "an",
        "of",
        "to",
        "for",
        "and",
        "or",
        "in",
        "on",
        "is",
        "this",
        "that",
        "with",
        "from",
        "if",
        "by",
        "its",
        "it",
        "given",
        "value",
        "values",
        "object",
        "instance",
        "string",
        "list",
        "dict",
        "id",
        "name",
        "return",
        "returns",
        "get",
        "gets",
        "set",
        "sets",
        "check",
        "checks",
        "whether",
        "current",
        "specified",
        "provided",
        "new",
        "all",
        "data",
        "info",
        "information",
    )
)


def _words(text: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", text.lower()) if w and w not in _FILLER}


def _base_ref(node: ast.expr) -> str:
    """Return a base class as written, dotted (``memory_models.MemoryDocument``), or empty."""
    if isinstance(node, ast.Call | ast.Subscript):
        node = node.func if isinstance(node, ast.Call) else node.value
    if isinstance(node, ast.Attribute):
        qualifier = _base_ref(node.value)
        return f"{qualifier}.{node.attr}" if qualifier else node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _is_runtime_decorator(decorator: ast.expr) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    if isinstance(target, ast.Attribute):
        return target.attr in _RUNTIME_DECORATORS or target.attr in _ROUTE_METHODS
    return isinstance(target, ast.Name) and target.id in _RUNTIME_DECORATORS


class _Module(NamedTuple):
    classes: dict[str, list[str]]
    #: ``from x import y [as z]`` -> {z or y: (x, y)}; y may be a class or a submodule.
    imports: dict[str, tuple[str, str]]
    #: ``import a.b [as c]`` -> {c: "a.b"}, or {"a": "a"} without an alias.
    module_aliases: dict[str, str]


#: Answers "is this base, as written in this module, one of these target bases?".
RuntimeBase = Callable[[str, str, frozenset[str]], bool]


def _module_name(path: Path) -> str:
    parts = path.with_suffix("").parts
    start = len(parts) - 1 - parts[::-1].index("app") if "app" in parts else len(parts) - 1
    return ".".join(parts[start:])


def _scan(tree: ast.Module) -> _Module:
    classes: dict[str, list[str]] = {}
    imports: dict[str, tuple[str, str]] = {}
    module_aliases: dict[str, str] = {}
    for node in walk(tree):
        if isinstance(node, ast.ClassDef):
            classes[node.name] = [_base_ref(base) for base in node.bases]
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                imports[alias.asname or alias.name] = (node.module, alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                head = alias.name.partition(".")[0]
                module_aliases[alias.asname or head] = alias.name if alias.asname else head
    return _Module(classes, imports, module_aliases)


def _runtime_base_resolver(modules: dict[str, _Module]) -> RuntimeBase:
    """Resolve each base through its own module's classes and imports, then walk its chain.

    A bare name falls back to the one repo class of that name, and to nothing when two share it.
    Built once per run and queried against different target-base sets (see ``RuntimeBase``).
    """
    owners: dict[str, list[str]] = {}
    for module, scanned in modules.items():
        for name in scanned.classes:
            owners.setdefault(name, []).append(module)
    memo: dict[tuple[frozenset[str], str, str], bool] = {}

    def module_path(module: str, qualifier: str) -> str | None:
        scanned = modules.get(module)
        head, _, rest = qualifier.partition(".")
        if scanned is None:
            return None
        if head in scanned.module_aliases:
            base = scanned.module_aliases[head]
        elif head in scanned.imports:
            base = ".".join(scanned.imports[head])
        else:
            return None
        return f"{base}.{rest}" if rest else base

    def resolve(module: str, ref: str) -> tuple[str, str] | None:
        qualifier, _, name = ref.rpartition(".")
        if qualifier:
            target_module = module_path(module, qualifier)
            source = modules.get(target_module) if target_module else None
            return (
                (target_module, name)
                if target_module and source and name in source.classes
                else None
            )
        scanned = modules.get(module)
        if scanned and name in scanned.classes:
            return module, name
        if scanned and name in scanned.imports:
            source_module, source_name = scanned.imports[name]
            source = modules.get(source_module)
            return (
                (source_module, source_name) if source and source_name in source.classes else None
            )
        defined_in = owners.get(name, [])
        return (defined_in[0], name) if len(defined_in) == 1 else None

    def is_runtime_base(
        module: str,
        ref: str,
        target_bases: frozenset[str],
        seen: frozenset[tuple[str, str]] = frozenset(),
    ) -> bool:
        target = resolve(module, ref)
        if target is None:
            scanned = modules.get(module)
            name = ref.rpartition(".")[2]
            if "." not in ref and scanned and name in scanned.imports:
                name = scanned.imports[name][1]
            return name in target_bases
        key = (target_bases, *target)
        if key in memo:
            return memo[key]
        if target in seen:
            return False
        target_module, target_name = target
        reached = any(
            is_runtime_base(target_module, base, target_bases, seen | {target})
            for base in modules[target_module].classes[target_name]
        )
        memo[key] = reached
        return reached

    return is_runtime_base


class _Suspect(TypedDict):
    """A docstring with findings, and what decides whether the runtime reads it."""

    #: The class it documents, None for a function or a module.
    class_name: str | None
    bases: list[str]
    #: Settled by the file alone: a runtime decorator, or a module that reads its own __doc__.
    runtime: bool
    line: int
    #: (detail, fix) of each finding.
    findings: list[tuple[str, str]]


class _FileFacts(TypedDict):
    """All the rule reads from one file; which docstrings are runtime data needs every file's."""

    classes: dict[str, list[str]]
    imports: dict[str, tuple[str, str]]
    module_aliases: dict[str, str]
    #: Bare class names written as an argument to with_structured_output/bind_tools.
    structured_refs: list[str]
    suspects: list[_Suspect]


def _structured_refs(call: ast.Call) -> list[str]:
    """Return the class names a structured-output call is handed, as literal names only.

    A schema threaded through a variable or a wrapper function (this repo's own
    ainvoke_structured included) is invisible to this, same limit as the base-class resolver.
    """
    if not isinstance(call.func, ast.Attribute) or call.func.attr not in _STRUCTURED_OUTPUT_CALLS:
        return []
    handed = (*call.args, *(kw.value for kw in call.keywords))
    return [arg.id for arg in handed if isinstance(arg, ast.Name)]


def _extract(path: Path) -> _FileFacts:
    tree = read_module(path)
    refs: set[str] = set()
    documents: list[Documented] = []
    reads_own_doc = False
    for node in walk(tree):
        if isinstance(node, Documented):
            documents.append(node)
        elif isinstance(node, ast.Call):
            refs.update(_structured_refs(node))
        elif isinstance(node, ast.Name) and node.id == "__doc__" and isinstance(node.ctx, ast.Load):
            reads_own_doc = True
    is_test_file = "tests" in path.parts or path.name.startswith("test_")
    scanned = _scan(tree)
    return {
        "classes": scanned.classes,
        "imports": scanned.imports,
        "module_aliases": scanned.module_aliases,
        "structured_refs": sorted(refs),
        "suspects": [
            suspect
            for node in documents
            if (suspect := _suspect(path, node, is_test_file, reads_own_doc)) is not None
        ],
    }


def _suspect(
    path: Path, node: Documented, is_test_file: bool, reads_own_doc: bool
) -> _Suspect | None:
    doc = ast.get_docstring(node, clean=True)
    if not doc:
        return None
    name = getattr(node, "name", path.stem)
    findings = [*_shape_findings(doc, node, name, is_test_file), *_restatement_findings(doc, name)]
    if not findings:
        return None
    is_class = isinstance(node, ast.ClassDef)
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        runtime = any(_is_runtime_decorator(d) for d in node.decorator_list)
    else:
        runtime = isinstance(node, ast.Module) and reads_own_doc
    return {
        "class_name": node.name if is_class else None,
        "bases": [_base_ref(base) for base in node.bases] if is_class else [],
        "runtime": runtime,
        "line": 1 if isinstance(node, ast.Module) else node.body[0].lineno,
        "findings": [(f"{code}: {detail}", fix) for code, detail, fix in findings],
    }


def _is_runtime_docstring(
    suspect: _Suspect, module: str, runtime_base: RuntimeBase, structured_names: frozenset[str]
) -> bool:
    if suspect["runtime"]:
        return True
    if any(runtime_base(module, base, _RUNTIME_BASES) for base in suspect["bases"]):
        return True
    return suspect["class_name"] in structured_names and any(
        runtime_base(module, base, _STRUCTURED_OUTPUT_BASES) for base in suspect["bases"]
    )


def _args_entries(doc: str) -> Iterator[tuple[str, str | None, str]]:
    section = _ARGS_SECTION.search(doc + "\n")
    if not section:
        return
    for line in section.group(1).splitlines():
        entry = _ARGS_ENTRY.match(line)
        if entry:
            yield (
                cast("str", entry.group(1)).lstrip("*"),
                cast("str | None", entry.group(2)),
                cast("str", entry.group(3)),
            )


Finding = tuple[str, str, str]


def _shape_findings(doc: str, node: Documented, name: str, is_test_file: bool) -> list[Finding]:
    n_lines = doc.count("\n") + 1
    if isinstance(node, ast.Module):
        cap = MODULE_MAX_LINES
    elif isinstance(node, ast.ClassDef):
        cap = CLASS_MAX_LINES
    else:
        cap = FUNCTION_MAX_LINES
    is_test_function = isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and name.startswith(
        "test_"
    )
    checks: list[tuple[bool, Finding]] = [
        (
            n_lines > cap,
            (
                "DS1",
                f"docstring of `{name}` is {n_lines} lines (max {cap})",
                "keep the summary and the one non-obvious constraint; the why belongs in the PR",
            ),
        ),
        (
            "`" in doc,
            (
                "DS2",
                f"backticks in the docstring of `{name}`",
                "plain text — nothing renders markup here",
            ),
        ),
        (
            bool(_RST.search(doc)),
            ("DS3", f"RST/Sphinx markup in the docstring of `{name}`", "Google style, plain text"),
        ),
        (
            is_test_file and is_test_function and n_lines > 1,
            (
                "DS4",
                f"test docstring of `{name}` is {n_lines} lines",
                "one line or none — the test name is the doc",
            ),
        ),
        (
            bool(_EXAMPLES.search(doc)),
            (
                "DS8",
                f"Examples section in the docstring of `{name}`",
                "delete it — the call sites are the examples",
            ),
        ),
    ]
    return [finding for failed, finding in checks if failed]


def _restatement_findings(doc: str, name: str) -> list[Finding]:
    findings: list[Finding] = []
    summary_words = _words(doc.split("\n", 1)[0])
    if summary_words and summary_words <= _words(name):
        findings.append(
            (
                "DS5",
                f"summary of `{name}` only restates its name",
                "delete it, or say what the name does not",
            )
        )
    for arg, typ, desc in _args_entries(doc):
        desc_words = _words(desc)
        if desc_words and desc_words <= _words(arg):
            findings.append(
                ("DS6", f"Args entry `{arg}` in `{name}` only restates its name", "drop the entry")
            )
        if typ:
            findings.append(
                (
                    "DS7",
                    f"type written in Args entry `{arg}` of `{name}`",
                    "the signature carries the type",
                )
            )
    return findings


def check(files: list[Path]) -> list[Violation]:
    """Return docstring-content violations across files, judged against the whole app's classes."""
    repo_root = _repo_root_for(files)
    app_root = _app_root_for(files)
    app_files = sorted(app_root.rglob("*.py")) if app_root.is_dir() else []
    root = repo_root or Path(app_root.anchor)
    facts = file_facts(
        # A checkout under a directory named tests reads every file as a test: not the same facts.
        Extraction("docstring-content", _extract, context=str("tests" in root.parts)),
        [*app_files, *files],
        root,
    )
    runtime_base = _runtime_base_resolver(
        {
            _module_name(path): _Module(
                fact["classes"],
                {name: (source, taken) for name, (source, taken) in fact["imports"].items()},
                fact["module_aliases"],
            )
            for path, fact in facts.items()
        }
    )
    structured_names = frozenset(ref for fact in facts.values() for ref in fact["structured_refs"])
    suspected = [path for path in files if facts[path]["suspects"]]
    pyproject_exempt = ruff_exempt_files(suspected, "D", repo_root)
    return [
        Violation(path=path, line=suspect["line"], detail=detail, fix=fix)
        for path in suspected
        if path not in pyproject_exempt
        for suspect in facts[path]["suspects"]
        if not _is_runtime_docstring(suspect, _module_name(path), runtime_base, structured_names)
        for detail, fix in suspect["findings"]
    ]
