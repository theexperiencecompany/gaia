"""Driver-error translation wraps a repository's public coroutines, and only its outermost call translates."""

from __future__ import annotations

from collections.abc import AsyncIterator
import inspect
from unittest.mock import patch

import pytest

from app.db.repositories.errors import RepositoryError
from app.db.repositories.translation import (
    _TRANSLATES_DRIVER_ERRORS,
    _inside_repository_call,
    translate_public_methods,
)
from app.utils.errors import RepositoryMisconfiguredError

NON_ASCII_NAME = "café"


class DriverError(Exception):
    """Stands in for the driver's own failure."""


class Translated(RepositoryError):
    """What a driver failure becomes."""


def _translate(error: Exception) -> RepositoryError | None:
    return Translated("driver failed") if isinstance(error, DriverError) else None


class _Methods:
    async def echo(self, first: int, second: int = 0) -> tuple[int, int]:
        return first, second

    async def fail(self) -> None:
        raise DriverError("down")

    async def fail_otherwise(self) -> None:
        raise KeyError("not the driver's")

    async def nested_sees(self) -> type[Exception]:
        try:
            await self.fail()
        except Exception as error:
            return type(error)
        raise AssertionError("the nested call did not fail")

    async def nested_echo(self) -> tuple[int, int]:
        return await self.echo(1, second=2)

    async def _private(self) -> str:
        return "untouched"

    def plain(self) -> str:
        return "untouched"


@pytest.fixture
def repo() -> _Methods:
    """Return a repository wrapped inside the test, so each test runs the wrapping it checks."""

    class Repo(_Methods):
        pass

    translate_public_methods(Repo, _translate)
    return Repo()


class TestWhatIsWrapped:
    async def test_arguments_reach_the_method_by_position_and_by_name(self, repo: _Methods) -> None:
        assert await repo.echo(3, second=4) == (3, 4)
        assert await repo.echo(5) == (5, 0)
        assert await repo.nested_echo() == (1, 2)

    def test_a_public_coroutine_is_marked_and_a_private_or_plain_method_is_left_alone(
        self, repo: _Methods
    ) -> None:
        wrapped = type(repo)

        assert getattr(wrapped.echo, _TRANSLATES_DRIVER_ERRORS) is True
        assert wrapped._private is _Methods._private
        assert wrapped.plain is _Methods.plain
        assert inspect.iscoroutinefunction(wrapped.echo)

    def test_wrapping_twice_wraps_once(self, repo: _Methods) -> None:
        wrapped = type(repo)
        before = wrapped.echo

        translate_public_methods(wrapped, _translate)

        assert wrapped.echo is before

    def test_a_name_with_non_ascii_letters_is_not_a_public_api_name(self) -> None:
        class Twinned:
            async def visible(self) -> None: ...

        async def twin(self: Twinned) -> None: ...

        setattr(Twinned, NON_ASCII_NAME, twin)

        translate_public_methods(Twinned, _translate)

        assert getattr(Twinned, NON_ASCII_NAME) is twin
        assert hasattr(Twinned.visible, _TRANSLATES_DRIVER_ERRORS)

    def test_a_subclass_wraps_what_it_inherits_unwrapped(self) -> None:
        class Base:
            async def inherited(self) -> None: ...

        class Child(Base):
            async def own(self) -> None: ...

        translate_public_methods(Child, _translate)

        assert hasattr(Child.inherited, _TRANSLATES_DRIVER_ERRORS)
        assert hasattr(Child.own, _TRANSLATES_DRIVER_ERRORS)
        assert not hasattr(Base.inherited, _TRANSLATES_DRIVER_ERRORS)


class TestATranslatedCall:
    async def test_a_driver_error_leaves_as_the_repository_error_it_became(
        self, repo: _Methods
    ) -> None:
        with pytest.raises(Translated) as raised:
            await repo.fail()

        assert isinstance(raised.value.__cause__, DriverError)

    async def test_an_error_that_is_not_the_drivers_leaves_as_it_was(self, repo: _Methods) -> None:
        with pytest.raises(KeyError, match="not the driver's"):
            await repo.fail_otherwise()

    async def test_the_failed_operation_and_its_cause_are_stamped_on_the_wide_event(
        self, repo: _Methods
    ) -> None:
        with patch("app.db.repositories.translation.log") as log, pytest.raises(Translated):
            await repo.fail()

        log.set.assert_called_once_with(
            repository_error={
                "operation": "Repo.fail",
                "error_type": "Translated",
                "cause_type": "DriverError",
            }
        )

    async def test_an_error_that_is_not_the_drivers_stamps_nothing(self, repo: _Methods) -> None:
        with patch("app.db.repositories.translation.log") as log, pytest.raises(KeyError):
            await repo.fail_otherwise()

        log.set.assert_not_called()

    async def test_only_the_outermost_call_translates(self, repo: _Methods) -> None:
        assert await repo.nested_sees() is DriverError

    async def test_a_call_leaves_no_call_open_behind_it_even_when_it_fails(
        self, repo: _Methods
    ) -> None:
        await repo.echo(1)
        with pytest.raises(Translated):
            await repo.fail()

        assert _inside_repository_call.get() is False
        with pytest.raises(Translated):
            await repo.fail()


class TestAMethodThatEscapesTranslation:
    def test_a_public_async_generator_is_refused_with_how_to_fix_it(self) -> None:
        class Streams:
            async def stream(self) -> AsyncIterator[int]:
                yield 1

        with pytest.raises(RepositoryMisconfiguredError) as refused:
            translate_public_methods(Streams, _translate)

        assert refused.value.to_dict() == {
            "message": "Streams.stream would escape driver-error translation",
            "why": "only public async instance methods are wrapped to raise RepositoryError",
            "fix": "make stream an async instance method returning a list, or prefix it with _",
        }

    def test_a_public_static_or_class_coroutine_is_refused(self) -> None:
        class Static:
            @staticmethod
            async def find() -> None: ...

        class Klass:
            @classmethod
            async def find(cls) -> None: ...

        for cls in (Static, Klass):
            with pytest.raises(RepositoryMisconfiguredError, match=f"{cls.__name__}.find"):
                translate_public_methods(cls, _translate)

    def test_a_public_static_or_class_function_that_is_not_a_coroutine_is_fine(self) -> None:
        class Helpers:
            @staticmethod
            def name() -> str:
                return "n"

            @classmethod
            def make(cls) -> Helpers:
                return cls()

        translate_public_methods(Helpers, _translate)

        assert Helpers.name() == "n"
        assert isinstance(Helpers.make(), Helpers)

    def test_a_private_async_generator_is_not_the_wrappers_concern(self) -> None:
        class Streams:
            async def _stream(self) -> AsyncIterator[int]:
                yield 1

            async def listed(self) -> list[int]:
                return []

        translate_public_methods(Streams, _translate)

        assert hasattr(Streams.listed, _TRANSLATES_DRIVER_ERRORS)
