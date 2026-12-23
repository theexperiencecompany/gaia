"""A trigger gate as its owner stores it: GAIA's or the user's condition, or a code preset."""

import pytest

from app.constants.trigger_gates import GateAuthor, SystemGatePreset
from app.models.trigger_gate_models import AuthoredGate, SystemGate

_GATES = "app.models.trigger_gate_models"
pytestmark = pytest.mark.unit

AUTHORED = AuthoredGate(
    condition="the email is from a customer about billing", author=GateAuthor.GAIA
)
DESK = SystemGate(preset=SystemGatePreset.INBOX_DESK)


class TestStoredGates:
    def test_a_system_gate_reads_its_condition_from_the_preset(self) -> None:
        assert DESK.display_condition == "a real person or a real obligation is waiting on you"
