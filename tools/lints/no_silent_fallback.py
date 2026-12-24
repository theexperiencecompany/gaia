"""A broad ``except`` may not swallow the failure and substitute an empty value.

``CLAUDE.md`` -> "Fail loud — never swallow errors or add silent fallbacks": a
masked error is a bug that resurfaces somewhere worse, later. The shape this
catches is the one that has actually shipped here more than once:

    except Exception:
        return []          # caller cannot tell "none found" from "search died"

Notification search returned an empty list for a total backend failure and
rendered as an empty inbox; a swallowed ``AttributeError`` did the same thing
one layer down. Both looked exactly like "no results" to every caller.

Scope is deliberately narrower than ruff's BLE001 (1001 findings, mostly benign
top-level safety nets). A handler is only reported when *all* of these hold:

1. it catches ``Exception``/``BaseException``/bare — a targeted ``except
   KeyError`` is a decision, not a blanket;
2. nothing in it logs, re-raises, or otherwise reports — that is what makes it
   *silent*;
3. it returns a falsy stand-in (``None``/``False``/``0``/``""``/``[]``/``{}``)
   or falls out of the handler, so the caller receives "nothing" and cannot
   distinguish it from a real empty result.

A handler that logs is fine. A handler that re-raises is fine. A handler that
returns a real value is fine. Only silence plus a fake answer is banned.
"""

from __future__ import annotations

import ast
from pathlib import Path

from _common import Violation, parse_module

RULE = "no-silent-fallback"
WHY = (
    "a broad except that logs nothing and returns an empty value makes a total failure "
    "indistinguishable from 'no results' at every call site"
)
DOC = "tools/lints/README.md#no-silent-fallback"

#: Names that mean "the failure was reported". Includes the stdlib/loguru levels
#: and the wide-events methods, plus reporting wrappers this codebase defines
#: (``self._fail`` on the model catalog is a real one — matching only on level
#: names produced a false positive there).
_REPORTING_NAMES = frozenset(
    {
        "debug",
        "info",
        "warning",
        "warn",
        "error",
        "exception",
        "critical",
        "log",
        "set",
        "set_ns",
        "print",
        "capture_exception",
        "capture_message",
    }
)

#: Substring test for project-defined reporting helpers (``_fail``, ``_report_error``).
_REPORTING_SUBSTRINGS = ("fail", "report", "notify", "alert", "track", "record")


def _is_broad(handler: ast.ExceptHandler) -> bool:
    node = handler.type
    if node is None:
        return True
    if isinstance(node, ast.Name):
        return node.id in {"Exception", "BaseException"}
    if isinstance(node, ast.Tuple):
        return any(
            isinstance(e, ast.Name) and e.id in {"Exception", "BaseException"} for e in node.elts
        )
    return False


def _reports_or_reraises(handler: ast.ExceptHandler) -> bool:
    """Return True when the handler makes the failure observable to someone."""
    for node in ast.walk(handler):
        if isinstance(node, ast.Raise):
            return True
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if not name:
                continue
            lowered = name.lower()
            if name in _REPORTING_NAMES or any(s in lowered for s in _REPORTING_SUBSTRINGS):
                return True
    return False


def _empty_substitute(handler: ast.ExceptHandler) -> str | None:
    """Describe the falsy stand-in this handler hands back, if any."""
    for node in ast.walk(handler):
        if isinstance(node, ast.Return):
            value = node.value
            if value is None:
                return "returns None implicitly"
            if isinstance(value, ast.Constant) and (
                value.value is None or value.value is False or value.value in ("", 0)
            ):
                return f"returns {value.value!r}"
            if isinstance(value, ast.List | ast.Tuple) and not value.elts:
                return "returns an empty sequence"
            if isinstance(value, ast.Dict) and not value.keys:
                return "returns an empty dict"
            if isinstance(value, ast.Call):
                func = value.func
                if isinstance(func, ast.Name) and func.id in {"list", "dict", "set", "tuple"}:
                    if not value.args:
                        return f"returns an empty {func.id}()"
    return None


def check(files: list[Path]) -> list[Violation]:
    violations: list[Violation] = []
    for path in files:
        tree = parse_module(path)
        for node in ast.walk(tree):
            if (
                not isinstance(node, ast.ExceptHandler)
                or not _is_broad(node)
                or _reports_or_reraises(node)
            ):
                continue
            substitute = _empty_substitute(node)
            if substitute is None:
                continue
            violations.append(
                Violation(
                    path=path,
                    line=node.lineno,
                    detail=f"broad except logs nothing and {substitute}",
                    fix=(
                        "log why it failed before returning the fallback, or let the "
                        "exception propagate. If the empty value is genuinely the right "
                        "answer, catch the specific exception that means that instead of "
                        "Exception."
                    ),
                )
            )
    return violations
