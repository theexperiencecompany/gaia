"""Allow mutmut to mutate decorated functions (FastAPI endpoints, @Cacheable, ...).

mutmut 3.7.0 skips EVERY FunctionDef with decorators (file_mutation.py
``_skip_node_and_children``). The stated reasons:

1. "copying them for the trampoline setup can cause side effects" — the
   mutants file re-executes decorators at import (e.g. ``@router.get``
   registers the trampoline on the router). That registration is exactly
   what the mutation run needs: the module under test IS the mutants file,
   and its own decorator stack wraps the trampoline (the trampoline
   decorator is inserted BELOW the existing decorators), so calls flow
   router -> Cacheable -> trampoline -> original/mutant. Verified: the
   trampoline wrapper is decorator-agnostic (handles sync/async/generator).
2. "decorators are executed when the function is defined, so we don't want
   to mutate their arguments" — REAL: mutating ``@Cacheable(ttl=...)`` args
   could raise at import. Fixed here by skipping ``cst.Decorator`` nodes
   entirely: the function body mutates, the decorator expressions never do.
3. "@property decorators break the trampoline signature assignment" — REAL:
   kept — functions whose first decorator is ``property`` are still skipped.

This module monkeypatches the visitor; mutation.py loads it into the mutmut
process via PYTHONPATH before ``mutmut run``. The reimplementation makes
mutmut 3.7.0's checks (pinned in uv.lock) in the same order, with only the
decorated-function branch changed.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TypeGuard

import libcst as cst
from libcst.metadata import PositionProvider
from mutmut.mutation.file_mutation import (
    MODULE_STATEMENT,
    NEVER_MUTATE_FUNCTION_CALLS,
    NEVER_MUTATE_FUNCTION_NAMES,
    Mutation,
    MutationVisitor,
)


def _ignored_by_pragma(self: MutationVisitor, node: cst.CSTNode) -> bool:
    """Apply mutmut's `# pragma: no mutate` lines, recording ignored classes and functions."""
    position = self.get_metadata(PositionProvider, node, None)
    if not position:
        return False
    line = position.start.line
    if line in self._ignored_node_lines:
        if isinstance(node, cst.ClassDef):
            self.ignored_classes.add(node.name.value)
            return True
        if isinstance(node, cst.FunctionDef):
            self.ignored_functions.add(node.name.value)
            return True
        # other types of nodes (if, elif, for, while, ...) get treated on a line-by-line basis
    return line in self._ignored_pattern_lines and isinstance(node, cst.BaseExpression)


def _never_mutated(node: cst.CSTNode) -> bool:
    """Say whether mutmut never mutates this node, whatever the pragma lines say."""
    if isinstance(node, cst.Call) and isinstance(node.func, cst.Name):
        if node.func.value in NEVER_MUTATE_FUNCTION_CALLS:
            return True
    if isinstance(node, cst.FunctionDef) and node.name.value in NEVER_MUTATE_FUNCTION_NAMES:
        return True
    # Type annotations never run; decorator expressions run at import, so a
    # mutated argument (e.g. @Cacheable(ttl=...)) could raise before any test.
    if isinstance(node, (cst.Annotation, cst.Decorator)):
        return True
    # Default args run at definition time too: only simple ones are safe to mutate.
    return (
        isinstance(node, cst.Param)
        and bool(node.default)
        and not isinstance(node.default, (cst.Name, cst.BaseNumber, cst.BaseString))
    )


def _decorator_name(decorator: cst.BaseExpression) -> str | None:
    if isinstance(decorator, cst.Name):
        return decorator.value
    if isinstance(decorator, cst.Call) and isinstance(decorator.func, cst.Name):
        return decorator.func.value
    return None


def _note_sqlalchemy_cast(node: cst.CSTNode) -> None:
    """Stop treating cast as typing's in a module that imports SQLAlchemy's cast(expression, type)."""
    if (
        isinstance(node, cst.ImportFrom)
        and isinstance(node.module, cst.Name)
        and node.module.value == "sqlalchemy"
        and not isinstance(node.names, cst.ImportStar)
        and any(alias.name.value == "cast" and alias.asname is None for alias in node.names)
    ):
        _typing_cast_names.discard("cast")


def _is_cast(node: cst.CSTNode) -> TypeGuard[cst.Call]:
    return (
        isinstance(node, cst.Call)
        and isinstance(node.func, cst.Name)
        and node.func.value in _typing_cast_names
        and len(node.args) > 1
    )


def _skip_node_and_children(self: MutationVisitor, node: cst.CSTNode) -> bool:
    _note_sqlalchemy_cast(node)
    if _is_cast(node):
        _cast_types.add(node.args[0])
    if _ignored_by_pragma(self, node) or _never_mutated(node) or node in _cast_types:
        return True
    if isinstance(node, cst.FunctionDef) and node.decorators:
        # The patched branch: a decorated function is a mutation target, except
        # @property, which breaks the trampoline's signature assignment.
        return _decorator_name(node.decorators[0].decorator) == "property"
    return isinstance(node, cst.ClassDef) and bool(node.decorators)


MutationVisitor._skip_node_and_children = _skip_node_and_children


# cast(T, x) returns x whatever T is, so no test can catch a mutant of T, and one that nothing
# catches runs every mapped test to the end (postgres_base.py spent its whole 720 s cap on seven).
_cast_types: set[cst.CSTNode] = set()
# typing_cast is what the SQLAlchemy modules import typing's as.
_TYPING_CASTS = frozenset({"cast", "typing_cast"})
_typing_cast_names = set(_TYPING_CASTS)
_create_all_mutations = MutationVisitor._create_mutations


def start_module() -> None:
    """Forget what the last module imported: whether cast is typing's is one module's own fact."""
    _typing_cast_names.update(_TYPING_CASTS)


def _create_mutations(self: MutationVisitor, node: cst.CSTNode) -> None:
    """Create the node's mutants, less the one that only replaces a cast's type with None."""
    before = len(self.mutations)
    _create_all_mutations(self, node)
    if _is_cast(node):
        self.mutations[before:] = [
            mutation
            for mutation in self.mutations[before:]
            if not (
                _is_cast(mutation.mutated_node)
                and [*mutation.mutated_node.args[1:]] == [*node.args[1:]]
            )
        ]


MutationVisitor._create_mutations = _create_mutations


# Decorated functions: mutmut copies the function's decorators onto the
# mangled ORIGINAL and every MUTANT too (function_trampoline_arrangement
# reuses the full FunctionDef node). Re-executing decorators there is
# harmful — @lazy_provider REBINDS the mangled name to its register_provider
# closure (so the trampoline's dict picks up the wrong orig), and
# @lru_cache creates a second cache layer the tests cannot clear. The
# trampoline is the only entry point that should wear the decorators.
#
# Exception: @classmethod and @staticmethod MUST stay on the copies.
# mutmut's own trampoline handles them specially (is_classmethod=True:
# getattr(cls, mangled_orig) must return the class-BOUND method, and the
# trampoline slices args[1:] because cls arrives bound). Stripping the
# decorator leaves a plain function in the class dict, getattr returns it
# UNBOUND, and every call through the trampoline dies with "missing
# positional argument" (observed on composio_schemas.github_tools). They
# are also harmless to re-execute — which is why mutmut's original skip
# logic (`len(decorators) == 1 and name in ("staticmethod", "classmethod")`)
# allows them as mutation targets in the first place.
import libcst as _cst
from mutmut.mutation import file_mutation as _file_mutation

_orig_arrange = _file_mutation.function_trampoline_arrangement

_REEXECUTE_SAFE_DECORATORS = ("classmethod", "staticmethod")


def _patched_arrange(
    function: cst.FunctionDef, mutants: Iterable[Mutation], class_name: str | None
) -> tuple[
    Sequence[MODULE_STATEMENT],
    Sequence[MODULE_STATEMENT],
    Sequence[MODULE_STATEMENT],
    Sequence[str],
]:
    decls, method_nodes, assignments, names = _orig_arrange(function, mutants, class_name)
    fixed = [method_nodes[0]]
    for node in method_nodes[1:]:
        if isinstance(node, _cst.FunctionDef):
            keep = []
            if len(node.decorators) == 1:
                decorator = node.decorators[0].decorator
                if (
                    isinstance(decorator, _cst.Name)
                    and decorator.value in _REEXECUTE_SAFE_DECORATORS
                ):
                    keep = list(node.decorators)
            node = node.with_changes(decorators=keep)
        fixed.append(node)
    return decls, fixed, assignments, names


vars(_file_mutation)["function_trampoline_arrangement"] = _patched_arrange


# The covered-lines coverage pass unloads EVERY module imported during the
# stats run (mutmut.code_coverage._unload_modules_not_in), so the mutant
# runs re-import them. C extensions (numpy, PyO3) cannot be re-imported in
# one process, and pydantic/mcp_use class registries break on re-definition
# (KeyError: 'pydantic.root_model'). The unload only needs to drop the
# modules the mutants file REPLACES — those live in the mutants tree.
# Site-packages modules never change between phases, so skipping them is
# safe and fixes the whole class.
import importlib as _importlib
import sys as _sys
from types import ModuleType

from mutmut import code_coverage as _code_coverage

_orig_unload = _code_coverage._unload_modules_not_in


def _patched_unload(modules: dict[str, ModuleType]) -> None:
    for name in list(_sys.modules):
        if name == "mutmut.code_coverage":
            continue
        if name not in modules:
            module = _sys.modules[name]
            module_file = getattr(module, "__file__", "")
            if module_file and "/mutants/" in module_file:
                _sys.modules.pop(name, None)
    _importlib.invalidate_caches()


vars(_code_coverage)["_unload_modules_not_in"] = _patched_unload


# mutmut's stack walk resolves every caller frame with
# `Path(filename).resolve(strict=True)` to decide whether the frame is user
# code. CPython synthesises frames whose `co_filename` is a bracketed
# pseudo-path — `<frozen importlib._bootstrap>` for the import machinery,
# `<string>` for exec'd code — and strict resolution raises FileNotFoundError
# on those. A module that calls one of its own mutated functions at IMPORT
# time is entered from exactly such a frame: `app/decorators/rate_limiting.py`
# is imported by `bash_tool.py`, which applies `@with_rate_limiting(...)` at
# module level. The stats phase then dies before a single test runs and the
# whole module goes unmeasured.
#
# A pseudo-frame is by definition not user code, and user-code frames are the
# only thing the walk counts — so skipping it is the semantics mutmut already
# wants, minus the crash. The body below mirrors mutmut 3.7.0's
# `record_trampoline_hit` exactly (pinned in uv.lock) with only that guard
# added; `trampoline.py` binds the name at import, so both bindings are
# rebound.
import inspect as _inspect
from pathlib import Path as _Path

import mutmut as _mutmut
from mutmut import __main__ as _mutmut_main
from mutmut.configuration import Config as _Config
from mutmut.mutation import trampoline as _trampoline_mod
from mutmut.state import state as _state

# filename -> "is this frame inside a mutated source path". Keyed on the raw
# co_filename, so it also short-circuits the resolve() itself.
_USER_CODE_CACHE: dict[str, bool] = {}


def _patched_record_trampoline_hit(name: str, caller: str | None = None) -> None:
    assert not name.startswith("src."), (
        "Failed trampoline hit. Module name starts with `src.`, which is invalid"
    )

    mutated_source_paths = _Config.get().resolved_mutated_source_paths

    if _Config.get().max_stack_depth != -1:
        f = _inspect.currentframe()
        c = _Config.get().max_stack_depth
        while c and f:
            filename = f.f_code.co_filename
            f = f.f_back
            if "pytest" in filename or "hammett" in filename or "unittest" in filename:
                break
            # --- patched guard: synthetic frames are not user code ---
            if filename.startswith("<") and filename.endswith(">"):
                continue
            # --- patched: memoise the answer per filename ---
            # Upstream calls Path(filename).resolve(strict=True) here, which is
            # a SYSCALL, and this runs for every stack frame of every
            # trampolined call — millions of times in a test that exercises a
            # mutated function in a loop. The set of filenames is tiny and
            # mutated_source_paths is fixed for the run, so the whole question
            # is answerable once per file. On a laptop with a warm page cache
            # the difference hides; on a CI runner it is the difference between
            # app/decorators/rate_limiting.py taking 18 seconds and being
            # killed at a 35-minute cap.
            is_user_code = _USER_CODE_CACHE.get(filename)
            if is_user_code is None:
                file_path = _Path(filename).resolve(strict=True)
                is_user_code = any(path in file_path.parents for path in mutated_source_paths)
                _USER_CODE_CACHE[filename] = is_user_code
            if is_user_code:
                # only include stack frames of user-code; exclude mutmut and 3rd library stack frames
                c -= 1

        if not c:
            return

    _mutmut._stats.add(name)
    if caller is not None and _Config.get().track_dependencies:
        _state().function_dependencies[name].add(caller)


vars(_mutmut_main)["record_trampoline_hit"] = _patched_record_trampoline_hit
vars(_trampoline_mod)["record_trampoline_hit"] = _patched_record_trampoline_hit
