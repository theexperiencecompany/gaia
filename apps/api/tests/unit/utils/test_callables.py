"""callable_name reads a real name and refuses a callable that has none."""

from functools import partial

import pytest

from app.utils.callables import callable_name


def test_a_function_gives_its_own_name() -> None:
    assert callable_name(callable_name) == "callable_name"


def test_a_partial_has_no_name_and_is_refused() -> None:
    nameless = partial(callable_name)

    with pytest.raises(TypeError) as refused:
        callable_name(nameless)

    assert str(refused.value) == f"{nameless!r} has no name"
