"""Typed entry point for LangSmith tracing decorators.

`langsmith.traceable` returns `SupportsLangsmithExtra`, whose `__call__` declares
`*args: P.args, langsmith_extra: ..., **kwargs: P.kwargs`. PEP 612 permits no
parameter between `P.args` and `P.kwargs`, so that protocol is invalid and a
checker cannot recover the wrapped signature from it: every call to a decorated
function reads as a mismatch.

At runtime the decorator returns the original callable with `functools.wraps`
and forwards `*args`/`**kwargs` unchanged, so the callable it produces has the
same shape it was given. The cast states that runtime contract once, here, at
the library boundary, instead of at every call site. `langsmith_extra` is not
part of this codebase's call convention.
"""

from collections.abc import Callable
from typing import Any, cast

from langsmith import traceable as _traceable
from typing_extensions import ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")


def traceable(
    func: Callable[P, R] | None = None,
    **options: Any,
) -> Callable[P, R] | Callable[[Callable[P, R]], Callable[P, R]]:
    """Trace a function with LangSmith, preserving its signature and return type.

    Supports both `@traceable` and `@traceable(name=..., run_type=...)`.
    """
    decorator = cast("Callable[[Callable[P, R]], Callable[P, R]]", _traceable(**options))
    return decorator if func is None else decorator(func)
