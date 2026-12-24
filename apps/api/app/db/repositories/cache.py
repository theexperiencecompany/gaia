"""Generation-based cache policy for the repository layer.

Each cache-enabled repository declares a CachePolicy. Four key families per
scope (user_id for user-scoped repos, else "global"):

    {prefix}:{scope}:{id}            entity cache
    {prefix}:{scope}:ver:{id}        entity version, bumped by every write of that entity
    {prefix}:{scope}:gen             generation counter (Redis INCR)
    {prefix}:{scope}:q:{gen}:{hash}  query cache, keyed under the current generation

Every write bumps the generation, which orphans all query caches for that scope
at once — they still carry the old generation in their key. No pattern scans, no
manual invalidation. A read publishes its entity only if no write bumped the version since
it read the row. Redis being down degrades to "skip the cache", never "serve stale".
Serialization rides the model= TypeAdapter path in app/db/redis.py.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import functools
import hashlib
import inspect
import json
from typing import Any, Protocol, TypeVar, cast

from app.constants.cache import REPO_ENTITY_TTL, REPO_GLOBAL_SCOPE, REPO_QUERY_TTL
from app.constants.log_tags import LogTag
from app.db.redis import get_cache, redis_cache, serialize_any, set_cache
from app.db.unit_of_work import written_in_open_unit
from app.utils.callables import callable_name
from shared.py.wide_events import log

# Bound to the decorated finder itself so cached_query preserves its exact
# signature — parameter list and return type, | None included.
_TFinder = TypeVar("_TFinder", bound=Callable[..., Awaitable[Any]])


@dataclass(frozen=True)
class CachePolicy:
    """Prefix + TTLs for one repository's four cache key families."""

    prefix: str
    entity_ttl: int = REPO_ENTITY_TTL
    query_ttl: int = REPO_QUERY_TTL

    def scope_key(self, scope: str) -> str:
        return f"{self.prefix}:{scope}"

    def entity_key(self, scope: str, doc_id: str) -> str:
        return f"{self.prefix}:{scope}:{doc_id}"

    def version_key(self, scope: str, doc_id: str) -> str:
        return f"{self.prefix}:{scope}:ver:{doc_id}"

    def generation_key(self, scope: str) -> str:
        return f"{self.prefix}:{scope}:gen"

    def query_key(self, scope: str, generation: int, method: str, arg_hash: str) -> str:
        return f"{self.prefix}:{scope}:q:{generation}:{method}:{arg_hash}"


_FORGET_ENTITY_LUA = """
redis.call('INCR', KEYS[1])
redis.call('EXPIRE', KEYS[1], ARGV[1])
redis.call('DEL', KEYS[2])
return 1
"""

_PUBLISH_IF_VERSION_LUA = """
local current = redis.call('GET', KEYS[2])
if current == false then current = '0' end
if current ~= ARGV[1] then return 0 end
redis.call('SETEX', KEYS[1], ARGV[2], ARGV[3])
return 1
"""


def query_arg_hash(arguments: dict[str, object]) -> str:
    """Stable short hash of a finder's bound arguments (order-independent)."""
    payload = json.dumps(arguments, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


async def read_generation(policy: CachePolicy, scope: str) -> int | None:
    """Return the current generation for a scope.

    None means Redis is unavailable (skip the query cache); a missing key is generation 0,
    distinct from None so a never-written scope still caches instead of skipping forever.
    """
    client = redis_cache.redis
    if client is None:
        return None
    try:
        raw = await client.get(policy.generation_key(scope))
    except Exception as exc:  # Redis hiccup → degrade to no query cache, not an error
        log.warning(
            f"{LogTag.STORAGE} repo generation read failed for",
            scope=scope,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return None
    return int(raw) if raw is not None else 0


async def bump_generation(policy: CachePolicy, scope: str) -> None:
    """INCR the scope's generation, orphaning every query cache under it."""
    client = redis_cache.redis
    if client is None:
        return
    try:
        await client.incr(policy.generation_key(scope))
    except Exception as exc:
        log.warning(
            f"{LogTag.STORAGE} repo generation bump failed for",
            scope=scope,
            error=str(exc),
            error_type=type(exc).__name__,
        )


async def read_entity_version(policy: CachePolicy, scope: str, doc_id: str) -> int | None:
    """Return the entity's write version, 0 if never written; None when Redis is unavailable."""
    client = redis_cache.redis
    if client is None:
        return None
    try:
        raw = await client.get(policy.version_key(scope, doc_id))
    except Exception as exc:
        log.warning(
            f"{LogTag.STORAGE} repo entity version read failed for",
            scope=scope,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return None
    return int(raw) if raw is not None else 0


async def forget_entity(policy: CachePolicy, scope: str, doc_id: str) -> None:
    """Drop the entity's cached copy and bump its version, so a read that started earlier cannot publish its snapshot.

    The writer stores no copy of its own: of two commits, the first may get here last, and
    would leave its older row cached for the whole TTL.
    """
    client = redis_cache.redis
    if client is None:
        return
    try:
        await client.eval(
            _FORGET_ENTITY_LUA,
            2,
            policy.version_key(scope, doc_id),
            policy.entity_key(scope, doc_id),
            str(policy.entity_ttl),
        )
    except Exception as exc:
        log.warning(
            f"{LogTag.STORAGE} repo entity could not be dropped from the cache for",
            scope=scope,
            error=str(exc),
            error_type=type(exc).__name__,
        )


async def publish_entity_if_unwritten(
    policy: CachePolicy, scope: str, doc_id: str, doc: object, version: int
) -> None:
    """Cache doc only if no write bumped the entity past version; one atomic Redis step."""
    client = redis_cache.redis
    if client is None:
        return
    try:
        await client.eval(
            _PUBLISH_IF_VERSION_LUA,
            2,
            policy.entity_key(scope, doc_id),
            policy.version_key(scope, doc_id),
            str(version),
            str(policy.entity_ttl),
            serialize_any(doc),
        )
    except Exception as exc:
        log.warning(
            f"{LogTag.STORAGE} repo entity publish failed for",
            scope=scope,
            error=str(exc),
            error_type=type(exc).__name__,
        )


#: The finder argument that names the scope a cached result lives under.
_SCOPE_ARGUMENT = "user_id"


class _CachedFinderOwner(Protocol):
    cache_policy: CachePolicy


async def read_through_query_cache(
    result_model: type[object],
    fn: Callable[..., Awaitable[object]],
    owner: _CachedFinderOwner,
    call_args: dict[str, object],
    args: tuple[object, ...],
    kwargs: dict[str, object],
) -> object:
    """Serve one finder call from its scope's query cache, running the finder on a miss."""
    policy = owner.cache_policy
    scope = str(call_args.get(_SCOPE_ARGUMENT, REPO_GLOBAL_SCOPE))
    if written_in_open_unit(policy.scope_key(scope)):
        return await fn(owner, *args, **kwargs)
    generation = await read_generation(policy, scope)
    if generation is None:
        return await fn(owner, *args, **kwargs)
    key = policy.query_key(scope, generation, callable_name(fn), query_arg_hash(call_args))
    cached = await get_cache(key, model=result_model)
    if cached is not None:
        return cached
    result = await fn(owner, *args, **kwargs)
    if result is not None:
        await set_cache(key, result, ttl=policy.query_ttl)
    return result


def cached_query(result_model: type[object]) -> Callable[[_TFinder], _TFinder]:
    """Cache a named finder's result under its scope's current generation.

    Key is {method}:{hash(args)} under the scope (user_id, or "global"); a write to that
    scope bumps the generation and orphans the entry. result_model is the finder's return
    type, or its non-None part if it may return None, since None is never cached. A unit of
    work that wrote the scope reads past the cache until it commits.
    """

    # pragma: no mutate start — the decorator runs once at import, before mutmut picks a mutant
    def decorator(fn: _TFinder) -> _TFinder:
        finder_params = list(inspect.signature(fn).parameters.values())[1:]
        signature = inspect.Signature(finder_params)

        @functools.wraps(fn)
        async def wrapper(self: _CachedFinderOwner, *args: object, **kwargs: object) -> object:
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            return await read_through_query_cache(
                result_model, fn, self, dict(bound.arguments), args, kwargs
            )

        return cast(_TFinder, wrapper)

    return decorator
    # pragma: no mutate end
