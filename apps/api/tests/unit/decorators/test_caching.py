"""Unit tests for the Redis caching decorators (app/decorators/caching.py)."""

import asyncio
import re
from typing import Any
from unittest.mock import AsyncMock, patch

import fakeredis.aioredis
from pydantic import BaseModel
import pytest

from app.constants.cache import ONE_YEAR_TTL
from app.decorators.caching import Cacheable, CacheInvalidator, ServeStale, _pattern_to_key
from app.utils.cache_utils import create_cache_key_hash
from tests.helpers import last_await

pytestmark = pytest.mark.unit


class _Recall(BaseModel):
    """A result shaped like one that can come from a fallback path."""

    answer: str
    degraded: bool


class _Base(BaseModel):
    answer: str


class _Extended(_Base):
    detail: str


class TestPatternToKeyErrors:
    async def test_missing_placeholder_raises_with_exact_message_and_cause(self):
        with pytest.raises(ValueError) as exc_info:
            _pattern_to_key("user:{user_id}:profile", arguments={"other": 1})

        assert str(exc_info.value) == "Missing key in pattern: 'user_id'"
        assert isinstance(exc_info.value.__cause__, KeyError)
        assert exc_info.value.__cause__.args == ("user_id",)

    async def test_format_failure_raises_with_exact_message_and_cause(self):
        class BadFormat:
            def __format__(self, format_spec: str) -> str:
                raise RuntimeError("boom")

        with pytest.raises(ValueError) as exc_info:
            _pattern_to_key("value:{val}", arguments={"val": BadFormat()})

        assert str(exc_info.value) == "Error generating key from pattern: boom"
        assert isinstance(exc_info.value.__cause__, RuntimeError)
        assert str(exc_info.value.__cause__) == "boom"


class TestPatternToKeyFormatting:
    def test_multiple_placeholders_are_filled_in_order_and_extra_args_ignored(self):
        assert (
            _pattern_to_key(
                "user:{user_id}:data:{type}",
                arguments={"user_id": 123, "type": "summary", "extra": "ignored"},
            )
            == "user:123:data:summary"
        )

    def test_literal_pattern_without_placeholders_is_returned_verbatim(self):
        assert _pattern_to_key("static:key:v2", arguments={}) == "static:key:v2"


class TestCacheableSmartHash:
    async def test_smart_hash_key_is_namespace_function_and_full_sha256(self):
        @Cacheable(smart_hash=True, ttl=300)
        async def get_live_metrics() -> str:
            return "value"

        with (
            patch(
                "app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None
            ) as mock_get,
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock),
        ):
            await get_live_metrics()

        cache_key = last_await(mock_get).args[0]
        # The key is namespace + function name + full sha256 over the args.
        assert re.fullmatch(r"api:get_live_metrics:[0-9a-f]{64}", cache_key)

    async def test_smart_hash_covers_positional_and_keyword_args_exactly(self):
        @Cacheable(smart_hash=True, ttl=300)
        async def fetch(item_id: str, limit: int = 5) -> str:
            return "value"

        with (
            patch(
                "app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None
            ) as mock_get,
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock),
        ):
            await fetch("item-1", limit=7)

        expected = f"api:{create_cache_key_hash('fetch', 'item-1', limit=7)}"
        assert last_await(mock_get).args[0] == expected


class TestCacheableKeyPattern:
    async def test_pattern_resolves_against_bound_args_including_defaults(self):
        @Cacheable(key_pattern="user:{user_id}:profile:{version}", ttl=60)
        async def get_user(user_id: int, version: str = "v1") -> str:
            return "fresh"

        with (
            patch(
                "app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None
            ) as mock_get,
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock),
        ):
            result = await get_user(7)

        assert last_await(mock_get).args[0] == "user:7:profile:v1"
        assert result == "fresh"

    async def test_kwargs_bind_by_name_into_the_pattern(self):
        @Cacheable(key_pattern="search:{query}:page:{page}", ttl=30)
        async def search(query: str, page: int = 0) -> str:
            return "results"

        with (
            patch(
                "app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None
            ) as mock_get,
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock),
        ):
            await search("weather", page=3)

        assert last_await(mock_get).args[0] == "search:weather:page:3"


class TestCacheableHitMissFlow:
    async def test_cache_hit_returns_cached_value_without_calling_the_function(self):
        calls: list[Any] = []

        @Cacheable(key_pattern="static-key", ttl=120)
        async def compute(value: str) -> str:
            calls.append(value)
            return "computed"

        with (
            patch(
                "app.decorators.caching.get_cache",
                new_callable=AsyncMock,
                return_value="cached",
            ) as mock_get,
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock) as mock_set,
        ):
            result = await compute("input")

        assert last_await(mock_get).args[0] == "static-key"
        assert result == "cached"
        assert calls == []
        mock_set.assert_not_called()

    async def test_cache_miss_calls_the_function_then_stores_with_ttl(self):
        calls: list[str] = []

        @Cacheable(key_pattern="static-key", ttl=120)
        async def compute(value: str) -> str:
            calls.append(value)
            return "computed"

        with (
            patch("app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None),
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock) as mock_set,
        ):
            result = await compute("input")

        assert result == "computed"
        assert calls == ["input"]
        mock_set.assert_awaited_once_with(key="static-key", value="computed", ttl=120, model=str)

    async def test_a_degraded_result_is_returned_but_not_stored(self):
        @Cacheable(key_pattern="static-key", ttl=120)
        async def compute() -> _Recall:
            return _Recall(answer="partial", degraded=True)

        with (
            patch("app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None),
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock) as mock_set,
        ):
            result = await compute()

        assert result == _Recall(answer="partial", degraded=True)
        mock_set.assert_not_called()

    async def test_a_full_result_that_can_degrade_is_stored(self):
        @Cacheable(key_pattern="static-key", ttl=120)
        async def compute() -> _Recall:
            return _Recall(answer="complete", degraded=False)

        with (
            patch("app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None),
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock) as mock_set,
        ):
            await compute()

        mock_set.assert_awaited_once_with(
            key="static-key",
            value=_Recall(answer="complete", degraded=False),
            ttl=120,
            model=_Recall,
        )


class TestCacheableValidation:
    def test_no_key_strategy_raises_at_construction(self):
        with pytest.raises(
            ValueError,
            match=r"^Either key_pattern, key_generator, or smart_hash must be provided\.$",
        ):
            Cacheable()


class TestCacheableKeyGeneratorArgs:
    """The generator is called with (func_name, *args, **kwargs) — every part load-bearing, since two call sites share the helper."""

    async def test_sync_generator_receives_func_name_args_and_kwargs(self):
        seen: dict[str, Any] = {}

        def key_gen(func_name: str, *args: Any, **kwargs: Any) -> str:
            seen["call"] = (func_name, args, kwargs)
            return f"gen:{func_name}:{args[0]}:{kwargs['page']}"

        @Cacheable(key_generator=key_gen, ttl=60)
        async def fetch(item_id: str, page: int = 0) -> str:
            return "fresh"

        with (
            patch(
                "app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None
            ) as mock_get,
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock),
        ):
            await fetch("item-1", page=2)

        assert seen["call"] == ("fetch", ("item-1",), {"page": 2})
        assert last_await(mock_get).args[0] == "gen:fetch:item-1:2"

    async def test_async_generator_receives_func_name_args_and_kwargs(self):
        seen: dict[str, Any] = {}

        async def key_gen(func_name: str, *args: Any, **kwargs: Any) -> str:
            seen["call"] = (func_name, args, kwargs)
            return f"agen:{func_name}:{args[0]}:{kwargs['page']}"

        @Cacheable(key_generator=key_gen, ttl=60)
        async def fetch(item_id: str, page: int = 0) -> str:
            return "fresh"

        with (
            patch(
                "app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None
            ) as mock_get,
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock),
        ):
            await fetch("item-1", page=3)

        assert seen["call"] == ("fetch", ("item-1",), {"page": 3})
        assert last_await(mock_get).args[0] == "agen:fetch:item-1:3"


class TestCacheableModelSerialization:
    async def test_a_miss_stores_as_the_type_the_function_returns(self):
        class CachedUser(BaseModel):
            name: str

        @Cacheable(key_pattern="u:{user_id}", ttl=60)
        async def get_user(user_id: int) -> CachedUser:
            return CachedUser(name="n")

        with (
            patch(
                "app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None
            ) as mock_get,
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock) as mock_set,
        ):
            result = await get_user(1)

        assert result == CachedUser(name="n")
        assert last_await(mock_get).args[1] is CachedUser
        mock_set.assert_awaited_once()
        assert last_await(mock_set).kwargs["model"] is CachedUser

    async def test_a_hit_returns_the_models_a_miss_returned(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        """Regression: cached skills came back as dicts and every agent lost its skills list."""

        @Cacheable(key_pattern="bases", ttl=60)
        async def bases() -> list[_Base]:
            return [_Base(answer="a")]

        assert await bases() == [_Base(answer="a")]
        assert await bases() == [_Base(answer="a")]

    async def test_a_return_type_written_as_a_string_is_resolved(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        """A module with postponed annotations hands the decorator every type as a string."""
        calls: list[str] = []

        async def base():
            calls.append("ran")
            return _Base(answer="a")

        base.__annotations__["return"] = "_Base"
        cached = Cacheable(key_pattern="base", ttl=60)(base)

        assert await cached() == _Base(answer="a")
        assert await cached() == _Base(answer="a")
        # A type that cannot be read back is a miss every time, not an error.
        assert calls == ["ran"]

    def test_a_function_without_a_return_type_cannot_be_cached(self) -> None:
        async def untyped():
            return 1

        with pytest.raises(
            TypeError, match=r"^untyped must annotate its return type to be cached$"
        ):
            Cacheable(key_pattern="k")(untyped)


class TestCacheableKeyGenerator:
    async def test_a_sync_key_generators_return_becomes_the_cache_key(self):
        @Cacheable(key_generator=lambda func_name, *args, **kwargs: f"gen:{args[0]}", ttl=60)
        async def fetch(item_id: str) -> str:
            return "fresh"

        with (
            patch(
                "app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None
            ) as mock_get,
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock),
        ):
            assert await fetch("item-1") == "fresh"

        assert last_await(mock_get).args[0] == "gen:item-1"

    async def test_an_async_key_generator_is_awaited(self):
        async def key_gen(func_name: str, *args: Any, **kwargs: Any) -> str:
            return f"agen:{args[0]}"

        @Cacheable(key_generator=key_gen, ttl=60)
        async def fetch(item_id: str) -> str:
            return "fresh"

        with (
            patch(
                "app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None
            ) as mock_get,
            patch("app.decorators.caching.set_cache", new_callable=AsyncMock),
        ):
            await fetch("item-1")

        assert last_await(mock_get).args[0] == "agen:item-1"


class TestCacheableUnresolvedKeyGuard:
    async def test_no_resolvable_strategy_at_call_time_raises(self):
        cacheable = Cacheable(smart_hash=True)
        cacheable.smart_hash = False

        with pytest.raises(
            ValueError, match=r"^key_pattern must be provided if key_generator is not used\.$"
        ):
            await cacheable._cache_key("func_name", lambda: None, (), {})


class TestCacheInvalidatorKeyGeneratorArgs:
    """Both generator flavours receive (func.__name__, *args, **kwargs) and their return decides exactly which keys get busted."""

    async def test_async_generator_receives_func_name_args_and_kwargs(self):
        seen: dict[str, Any] = {}

        async def key_gen(func_name: str, *args: Any, **kwargs: Any) -> str:
            seen["call"] = (func_name, args, kwargs)
            return f"bust:{func_name}:{args[0]}:{kwargs['page']}"

        @CacheInvalidator(key_generator=key_gen)
        async def mutate(item_id: str, page: int = 0) -> str:
            return "done"

        with patch("app.decorators.caching.delete_cache", new_callable=AsyncMock) as mock_delete:
            assert await mutate("x", page=2) == "done"

        assert seen["call"] == ("mutate", ("x",), {"page": 2})
        assert [c.args[0] for c in mock_delete.await_args_list] == ["bust:mutate:x:2"]

    async def test_sync_generator_receives_func_name_args_and_kwargs(self):
        seen: dict[str, Any] = {}

        def key_gen(func_name: str, *args: Any, **kwargs: Any) -> list[str]:
            seen["call"] = (func_name, args, kwargs)
            return [f"bust:{func_name}:{kwargs['page']}", f"extra:{args[0]}"]

        @CacheInvalidator(key_generator=key_gen)
        async def mutate(item_id: str, page: int = 0) -> str:
            return "done"

        with patch("app.decorators.caching.delete_cache", new_callable=AsyncMock) as mock_delete:
            assert await mutate("y", page=4) == "done"

        assert seen["call"] == ("mutate", ("y",), {"page": 4})
        assert [c.args[0] for c in mock_delete.await_args_list] == [
            "bust:mutate:4",
            "extra:y",
        ]


class TestCacheInvalidatorAsyncKeyGenerator:
    async def test_an_async_generator_can_bust_multiple_keys(self):
        async def key_gen(func_name: str, *args: Any, **kwargs: Any) -> list[str]:
            return ["bust:a", "bust:b"]

        @CacheInvalidator(key_generator=key_gen)
        async def mutate(item_id: str) -> str:
            return "done"

        with patch("app.decorators.caching.delete_cache", new_callable=AsyncMock) as mock_delete:
            assert await mutate("x") == "done"

        assert [c.args[0] for c in mock_delete.await_args_list] == ["bust:a", "bust:b"]


class TestCacheInvalidatorCallsThrough:
    """The wrapped write runs with every argument it was given and its result comes back."""

    async def test_an_async_write_gets_its_positional_and_keyword_args(self):
        @CacheInvalidator(key_patterns=["profile:{user_id}"])
        async def rename(user_id: str, name: str = "unset") -> str:
            return f"{user_id}={name}"

        with patch("app.decorators.caching.delete_cache", new_callable=AsyncMock) as mock_delete:
            assert await rename("u1", name="ada") == "u1=ada"

        mock_delete.assert_awaited_once_with("profile:u1")


class TestCacheInvalidatorOrdering:
    """The invalidation lands after the write, or a read during the write re-caches the old value."""

    async def test_a_read_interleaved_with_the_write_does_not_leave_stale_data_cached(self):
        db = {"name": "old"}
        store: dict[str, object] = {"profile:u1": "old"}
        write_started = asyncio.Event()
        read_done = asyncio.Event()

        async def get_cache(key: str, model: object = None) -> object:
            return store.get(key)

        async def set_cache(key: str, value: object, ttl: int, model: object = None) -> bool:
            store[key] = value
            return True

        async def delete_cache(key: str) -> None:
            store.pop(key, None)

        @Cacheable(key_pattern="profile:{user_id}")
        async def read_profile(user_id: str) -> str:
            return db["name"]

        @CacheInvalidator(key_patterns=["profile:{user_id}"])
        async def rename(user_id: str, name: str) -> None:
            write_started.set()
            await read_done.wait()
            db["name"] = name

        async def read_during_write() -> None:
            await write_started.wait()
            await read_profile("u1")
            read_done.set()

        with (
            patch("app.decorators.caching.get_cache", get_cache),
            patch("app.decorators.caching.set_cache", set_cache),
            patch("app.decorators.caching.delete_cache", delete_cache),
        ):
            await asyncio.gather(rename("u1", "new"), read_during_write())
            assert await read_profile("u1") == "new"

    async def test_a_failed_write_leaves_the_cache_untouched(self):
        @CacheInvalidator(key="profile:u1")
        async def rename() -> None:
            raise RuntimeError("write failed")

        with (
            patch("app.decorators.caching.delete_cache", new_callable=AsyncMock) as mock_delete,
            pytest.raises(RuntimeError, match="write failed"),
        ):
            await rename()

        mock_delete.assert_not_called()


class TestCacheInvalidatorClearFirst:
    """clear_first is for a function that tells readers to re-read, not one that writes."""

    @staticmethod
    async def _order(*, clear_first: bool | None) -> list[str]:
        events: list[str] = []
        invalidator = (
            CacheInvalidator(key="list:*")
            if clear_first is None
            else CacheInvalidator(key="list:*", clear_first=clear_first)
        )

        @invalidator
        async def notify() -> str:
            events.append("func")
            return "done"

        async def record(key: str) -> None:
            events.append(f"clear {key}")

        with patch("app.decorators.caching.delete_cache", side_effect=record):
            assert await notify() == "done"
        return events

    async def test_the_keys_are_cleared_before_the_function_runs(self):
        assert await self._order(clear_first=True) == ["clear list:*", "func"]

    async def test_without_it_the_keys_are_cleared_once_the_function_succeeds(self):
        assert await self._order(clear_first=None) == ["func", "clear list:*"]
        assert await self._order(clear_first=False) == ["func", "clear list:*"]

    async def test_the_keys_stay_cleared_when_the_function_then_fails(self):
        @CacheInvalidator(key="list:*", clear_first=True)
        async def notify() -> None:
            raise RuntimeError("unreachable")

        with (
            patch("app.decorators.caching.delete_cache", new_callable=AsyncMock) as mock_delete,
            pytest.raises(RuntimeError, match="unreachable"),
        ):
            await notify()

        mock_delete.assert_awaited_once_with("list:*")


class TestServeStale:
    async def test_a_failed_refresh_returns_the_last_result(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        answers = iter([_Recall(answer="first", degraded=False)])

        @ServeStale(key="recall:stale", errors=(ConnectionError,))
        async def recall() -> _Recall:
            try:
                return next(answers)
            except StopIteration:
                raise ConnectionError("down") from None

        assert (await recall()).answer == "first"
        assert (await recall()).answer == "first"

    async def test_a_failed_refresh_with_nothing_kept_raises(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        @ServeStale(key="recall:stale", errors=(ConnectionError,))
        async def recall() -> _Recall:
            raise ConnectionError("down")

        with pytest.raises(ConnectionError, match="down"):
            await recall()

    async def test_an_error_it_does_not_name_is_never_masked(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        calls = 0

        @ServeStale(key="recall:stale", errors=(ConnectionError,))
        async def recall() -> _Recall:
            nonlocal calls
            calls += 1
            if calls > 1:
                raise ValueError("bad payload")
            return _Recall(answer="first", degraded=False)

        await recall()
        with pytest.raises(ValueError, match="bad payload"):
            await recall()

    async def test_the_kept_result_is_stored_with_the_ttl_it_was_given(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        @ServeStale(key="recall:stale", errors=(ConnectionError,), ttl=1234)
        async def recall() -> _Recall:
            return _Recall(answer="first", degraded=False)

        await recall()

        assert 1200 < await fake_redis.ttl("recall:stale") <= 1234

    async def test_the_kept_result_lasts_a_year_unless_told_otherwise(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        @ServeStale(key="recall:stale", errors=(ConnectionError,))
        async def recall() -> _Recall:
            return _Recall(answer="first", degraded=False)

        await recall()

        assert await fake_redis.ttl("recall:stale") > ONE_YEAR_TTL - 60

    async def test_the_kept_result_is_stored_in_the_shape_of_its_model(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        @ServeStale(key="recall:stale", errors=(ConnectionError,))
        async def recall() -> _Base:
            return _Extended(answer="first", detail="not part of the model")

        await recall()

        assert await fake_redis.get("recall:stale") == '{"answer":"first"}'

    async def test_the_wrapped_function_gets_the_arguments_it_was_called_with(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        @ServeStale(key="recall:stale", errors=(ConnectionError,))
        async def recall(answer: str, *, degraded: bool) -> _Recall:
            return _Recall(answer=answer, degraded=degraded)

        assert await recall("second", degraded=True) == _Recall(answer="second", degraded=True)


async def test_a_cache_miss_calls_the_function_with_its_keyword_arguments() -> None:
    @Cacheable(key_pattern="greet:{name}")
    async def greet(name: str, punctuation: str = ".") -> str:
        return f"hi {name}{punctuation}"

    with (
        patch("app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None),
        patch("app.decorators.caching.set_cache", new_callable=AsyncMock),
    ):
        assert await greet("ada", punctuation="!") == "hi ada!"
