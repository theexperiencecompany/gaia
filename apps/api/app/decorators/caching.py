"""Redis caching decorators with type-safe model support.

Cacheable: key_pattern/key_generator/smart_hash pick how the key is built;
the function's return annotation is the type a hit is read back as; a result that
reports itself degraded is returned but never stored. ServeStale: the last result stands in
when a refresh raises. CacheInvalidator:
key_patterns/key_generator/key clear related entries once a write succeeds.
"""

import asyncio
from collections.abc import Callable, Coroutine, Mapping
import functools
import inspect
from typing import ParamSpec, Protocol, TypeVar, cast, runtime_checkable

from app.constants.cache import ONE_YEAR_TTL
from app.constants.log_tags import LogTag
from app.db.redis import delete_cache, get_cache, set_cache
from app.db.unit_of_work import AfterCommit, current_unit, unit_of_work
from app.utils.cache_utils import create_cache_key_hash
from app.utils.callables import callable_name
from shared.py.wide_events import log

P = ParamSpec("P")
R = TypeVar("R")

# A key generator receives the function's name plus its call args/kwargs and
# returns the cache key, sync or async — matching the two real key generators
# in this codebase (_recall_cache_key and CacheInvalidator's custom-key use).
_KeyGenerator = Callable[..., str] | Callable[..., Coroutine[object, object, str]]

# CacheInvalidator's generator may bust one key or several (e.g. a function
# whose invalidation needs multiple key_patterns but whose signature doesn't
# expose a flat argument per placeholder -- see install_skill).
_InvalidationKeyGenerator = (
    Callable[..., str | list[str]] | Callable[..., Coroutine[object, object, str | list[str]]]
)


@runtime_checkable
class DegradableResult(Protocol):
    """A result that can say it came from a fallback path.

    A degraded result is worse than what the full path returns once its cause
    clears, so caching it would keep serving the fallback long after that.
    """

    degraded: bool


class Cacheable:
    """Caching decorator with three key-generation strategies: smart_hash, key_pattern, or key_generator."""

    def __init__(
        self,
        key_pattern: str | None = None,
        key_generator: _KeyGenerator | None = None,
        ttl: int = ONE_YEAR_TTL,
        smart_hash: bool = False,
        namespace: str = "api",
    ) -> None:
        """Initialize the cache decorator.

        key_pattern: a literal without placeholders acts as a static key.
        """
        if not key_pattern and not key_generator and not smart_hash:
            raise ValueError("Either key_pattern, key_generator, or smart_hash must be provided.")
        self.key_pattern = key_pattern
        self.key_generator = key_generator
        self.smart_hash = smart_hash
        self.namespace = namespace
        self.ttl = ttl

    async def _cache_key(
        self,
        func_name: str,
        func: Callable[P, R],
        args: tuple[object, ...],
        kwargs: Mapping[str, object],
    ) -> str:
        """Resolve the cache key from the configured strategy."""
        if self.smart_hash:
            base_key = create_cache_key_hash(func_name, *args, **kwargs)
            return f"{self.namespace}:{base_key}"
        if self.key_generator:
            # Handle both sync and async key generators
            key = self.key_generator(func_name, *args, **kwargs)
            return key if isinstance(key, str) else await key
        if not self.key_pattern:
            raise ValueError("key_pattern must be provided if key_generator is not used.")
        bound_args = inspect.signature(func).bind(*args, **kwargs)
        bound_args.apply_defaults()
        return _pattern_to_key(self.key_pattern, arguments=bound_args.arguments)

    def __call__(
        self, func: Callable[P, Coroutine[object, object, R]]
    ) -> Callable[P, Coroutine[object, object, R]]:
        """Wrap func with caching."""
        model = _result_type(func)

        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            cache_key = await self._cache_key(callable_name(func), func, args, kwargs)

            cached_value = await get_cache(cache_key, model)
            if cached_value is not None:
                log.debug(f"{LogTag.API} Cache hit for key", cache_key=cache_key)
                return cached_value

            result = await func(*args, **kwargs)

            log.debug(f"{LogTag.API} Cache miss for key", cache_key=cache_key)
            if isinstance(result, DegradableResult) and result.degraded:
                log.debug(f"{LogTag.API} Not caching a degraded result", cache_key=cache_key)
                return result
            log.debug(f"{LogTag.API} Setting cache for key", cache_key=cache_key)

            await set_cache(key=cache_key, value=result, ttl=self.ttl, model=model)

            return result

        return wrapper


class ServeStale:
    """Keep func's last result under key and return it when func raises one of errors.

    With none kept the error propagates. Under Cacheable it runs only on a
    cache miss, so the fresh entry expiring never turns an outage into a failure.
    """

    def __init__(
        self,
        key: str,
        errors: tuple[type[Exception], ...],
        ttl: int = ONE_YEAR_TTL,
    ) -> None:
        self.key = key
        self.errors = errors
        self.ttl = ttl

    def __call__(
        self, func: Callable[P, Coroutine[object, object, R]]
    ) -> Callable[P, Coroutine[object, object, R]]:
        """Wrap func with the stale fallback; still a coroutine function, so Cacheable can wrap it."""
        model = _result_type(func)

        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            try:
                result = await func(*args, **kwargs)
            except self.errors as exc:
                stale = await get_cache(self.key, model)
                if stale is None:
                    raise
                log.warning(
                    f"{LogTag.API} Serving the last stored result after a failed refresh",
                    cache_key=self.key,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
                return stale
            await set_cache(key=self.key, value=result, ttl=self.ttl, model=model)
            return result

        return wrapper


class CacheInvalidator:
    """Clear the entries named by key_patterns, key_generator or key once func's writes commit.

    Clearing first, or inside a unit of work before its commit, would let a read during
    the write re-cache the old value.
    clear_first is for a func that runs after the write and tells another
    server to re-read: the stale entry must be gone before that server asks.

    Wildcard patterns are expensive on large Redis instances — prefer specific keys.
    """

    def __init__(
        self,
        key_patterns: list[str] | None = None,
        key_generator: _InvalidationKeyGenerator | None = None,
        key: str | None = None,
        *,
        clear_first: bool = False,
    ) -> None:
        """Initialize the cache invalidator.

        key_generator may return one key or several to invalidate.
        """
        self.key_patterns = key_patterns
        self.key_generator = key_generator
        self.key = key
        self.clear_first = clear_first
        if not key and not key_patterns and not key_generator:
            raise ValueError("Either key, key_patterns, or key_generator must be provided.")

    def __call__(
        self, func: Callable[P, Coroutine[object, object, R]]
    ) -> Callable[P, Coroutine[object, object, R]]:
        """Wrap func with cache invalidation."""

        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            cache_keys: list[str] = []
            if self.key:
                cache_keys = [self.key]
            elif self.key_generator:
                generated = self.key_generator(callable_name(func), *args, **kwargs)
                resolved = cast(
                    "str | list[str]",
                    await generated if inspect.isawaitable(generated) else generated,
                )
                cache_keys = [resolved] if isinstance(resolved, str) else resolved
            else:
                if not self.key_patterns:
                    raise ValueError("key_pattern must be provided if key_generator is not used.")

                func_signature = inspect.signature(func)
                bound_args = func_signature.bind(*args, **kwargs)
                bound_args.apply_defaults()

                cache_keys = [
                    _pattern_to_key(pattern, arguments=bound_args.arguments)
                    for pattern in self.key_patterns
                ]

            async def clear() -> None:
                log.debug(f"{LogTag.API} Cache invalidation for keys", cache_keys=cache_keys)
                await asyncio.gather(*[delete_cache(key) for key in cache_keys])

            if self.clear_first:
                await clear()
            result = await func(*args, **kwargs)
            if not self.clear_first:
                # Inside an open unit the write is not committed yet: a read between a clear
                # here and the commit would re-cache the old value.
                await _clear_after_commit(clear)
            return result

        return wrapper


def _result_type(func: Callable[P, Coroutine[object, object, R]]) -> type[R]:
    """Return the type func is annotated to return, which a stored result is read back as."""
    annotation = inspect.signature(func, eval_str=True).return_annotation
    if annotation is inspect.Signature.empty:
        raise TypeError(f"{callable_name(func)} must annotate its return type to be cached")
    return cast("type[R]", annotation)


def _pattern_to_key(pattern: str, arguments: Mapping[str, object]) -> str:
    """Fill a key pattern template's placeholders from bound function arguments.

    Raises:
        ValueError: If pattern contains placeholders not found in arguments.
    """
    try:
        return pattern.format(**arguments)
    except KeyError as e:
        raise ValueError(f"Missing key in pattern: {e}") from e
    except Exception as e:
        raise ValueError(f"Error generating key from pattern: {e}") from e


@unit_of_work
async def _clear_after_commit(clear: AfterCommit) -> None:
    """Clear once the open unit commits; with none open, the unit opened here commits at once."""
    current_unit().after_commit(clear)
