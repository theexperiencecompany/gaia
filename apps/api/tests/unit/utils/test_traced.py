"""traced records a chain run under the given name and leaves the call alone."""

from unittest.mock import MagicMock, patch

from app.utils.traced import traced


def test_a_traced_function_is_recorded_as_a_named_chain() -> None:
    decorator = MagicMock()

    with patch("app.utils.traced.traceable", return_value=decorator) as traceable:
        assert traced("briefing") is decorator

    traceable.assert_called_once_with(name="briefing", run_type="chain")


def test_a_traced_function_still_returns_its_result() -> None:
    @traced("double")
    def double(value: int) -> int:
        return value * 2

    assert double(21) == 42
