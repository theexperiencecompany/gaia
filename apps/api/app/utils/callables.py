"""Reading what a bare Callable type does not promise."""

from collections.abc import Callable
from typing import ParamSpec, Protocol, TypeVar, runtime_checkable

P = ParamSpec("P")
R = TypeVar("R")


@runtime_checkable
class _Named(Protocol):
    __name__: str


def callable_name(func: Callable[..., object]) -> str:
    """Return the name func was defined with; a callable without one (a partial) is refused."""
    if not isinstance(func, _Named):
        raise TypeError(f"{func!r} has no name")
    return func.__name__


class SameSignature(Protocol):
    """A decorator returning a function called exactly like the one it wraps."""

    def __call__(self, func: Callable[P, R], /) -> Callable[P, R]: ...
