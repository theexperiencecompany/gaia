"""What scout memory holds about an item."""

from pydantic import ValidationError
import pytest

from app.models.scout_models import Signal, SignalMemoryDocument
from tests.factories import make_user_id
from tests.helpers import value_error_match


class TestSignalMemoryLastState:
    def test_an_item_no_integration_owns_holds_an_item_state(self) -> None:
        with pytest.raises(
            ValidationError,
            match=value_error_match("an item no integration owns holds an ItemState"),
        ):
            SignalMemoryDocument(
                user_id=make_user_id(), integration_id=None, external_id="t1", last_state="nonsense"
            )

    def test_an_integrations_item_may_hold_any_state_text(self) -> None:
        memory = SignalMemoryDocument(
            user_id=make_user_id(), integration_id="github", external_id="t1", last_state="open"
        )

        assert memory.last_state == "open"


class TestAFigureIsFinite:
    """Found by the repository round-trip property test: a NaN amount reads back unequal to itself."""

    @pytest.mark.parametrize("figure", [float("nan"), float("inf"), float("-inf")])
    def test_memory_refuses_a_figure_that_is_no_number(self, figure: float) -> None:
        with pytest.raises(ValidationError, match="finite"):
            SignalMemoryDocument(
                user_id=make_user_id(),
                integration_id="github",
                external_id="t1",
                last_amount=figure,
            )

    @pytest.mark.parametrize("figure", [float("nan"), float("inf")])
    def test_a_signal_refuses_an_amount_that_is_no_number(self, figure: float) -> None:
        with pytest.raises(ValidationError, match="finite"):
            Signal(
                integration_id="github",
                app="GitHub",
                external_id="t1",
                kind="invoice",
                title="Invoice",
                amount=figure,
            )
