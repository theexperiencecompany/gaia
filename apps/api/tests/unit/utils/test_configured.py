"""An unset setting fails by name; an empty one is still a value."""

import pytest

from app.utils.configured import configured


@pytest.mark.parametrize("value", ["https://example.test", ""])
def test_a_set_value_is_returned_as_is(value: str) -> None:
    assert configured(value, "HOST") == value


def test_an_unset_value_names_the_setting() -> None:
    with pytest.raises(RuntimeError, match=r"^HOST is not set$"):
        configured(None, "HOST")
