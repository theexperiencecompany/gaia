"""What scout memory holds about an item."""

from pydantic import ValidationError
import pytest

from app.models.scout_models import SignalMemoryDocument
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
