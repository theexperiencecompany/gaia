"""Wraps every public repository coroutine so a driver error leaves it as a RepositoryError.

The Postgres base names its translator (SQLAlchemyError and the asyncpg errors);
the wrapping, the outermost-call rule and the wide-event stamp live here. Only the
outermost public call translates, so a repository body still sees the driver's own errors
from the repository calls it nests.
"""

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
import functools
import inspect
from typing import ParamSpec, TypeVar

from app.db.repositories.errors import RepositoryError
from app.utils.callables import callable_name
from app.utils.errors import RepositoryMisconfiguredError
from shared.py.wide_events import log

#: Returns the RepositoryError a driver error becomes, or None when the error is not the driver's.
DriverErrorTranslator = Callable[[Exception], RepositoryError | None]

_P = ParamSpec("_P")
_R = TypeVar("_R")
_TRANSLATES_DRIVER_ERRORS = "__translates_driver_errors__"
_inside_repository_call: ContextVar[bool] = ContextVar("_inside_repository_call", default=False)


def _translating(
    method: Callable[_P, Awaitable[_R]], translate: DriverErrorTranslator
) -> Callable[_P, Awaitable[_R]]:
    @functools.wraps(method)
    async def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        if _inside_repository_call.get():
            return await method(*args, **kwargs)
        token = _inside_repository_call.set(True)
        try:
            return await method(*args, **kwargs)
        except Exception as error:
            translated = translate(error)
            if translated is None:
                raise
            log.set(
                repository_error={
                    "operation": f"{type(args[0]).__name__}.{callable_name(method)}",
                    "error_type": type(translated).__name__,
                    "cause_type": type(error).__name__,
                }
            )
            raise translated from error
        finally:
            _inside_repository_call.reset(token)

    setattr(wrapper, _TRANSLATES_DRIVER_ERRORS, True)
    return wrapper


def translate_public_methods(cls: type, translate: DriverErrorTranslator) -> None:
    """Wrap every public coroutine method cls defines or inherits unwrapped.

    Refuses a public async generator or static/class coroutine: the wrapper cannot
    cover them, so a driver error would escape them untranslated.
    """
    for name in dir(cls):
        # A public API name is ASCII; mutmut adds non-ASCII twins (xǁClassǁname__mutmut_orig).
        if name.startswith("_") or not name.isascii():
            continue
        method = inspect.getattr_static(cls, name)
        target = method.__func__ if isinstance(method, (staticmethod, classmethod)) else method
        escapes = inspect.isasyncgenfunction(target) or (
            target is not method and inspect.iscoroutinefunction(target)
        )
        if escapes:
            raise RepositoryMisconfiguredError(
                message=f"{cls.__name__}.{name} would escape driver-error translation",
                why="only public async instance methods are wrapped to raise RepositoryError",
                fix=f"make {name} an async instance method returning a list, or prefix it with _",
            )
        if inspect.iscoroutinefunction(method) and not getattr(
            method, _TRANSLATES_DRIVER_ERRORS, False
        ):
            setattr(cls, name, _translating(method, translate))
