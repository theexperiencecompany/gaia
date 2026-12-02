"""Trigger subscription models: what survives the ARQ pickle round trip across a deploy."""

import pickle

import pytest

from app.models.trigger_subscription_models import TriggerOrigin

pytestmark = pytest.mark.unit


def _origin() -> TriggerOrigin:
    return TriggerOrigin(
        subscription_id="sub-1", trigger_name="gmail_new_message", payload={"subject": "Hi"}
    )


class TestTriggerOriginUnpickle:
    def test_a_job_queued_before_a_field_existed_reads_its_default(self) -> None:
        state = _origin().__getstate__()
        state["__dict__"] = {k: v for k, v in state["__dict__"].items() if k != "final_fire"}
        restored = TriggerOrigin.__new__(TriggerOrigin)

        restored.__setstate__(state)

        assert restored.final_fire is False
        assert restored == _origin()

    def test_a_current_job_round_trips_unchanged(self) -> None:
        origin = _origin().model_copy(update={"final_fire": True})

        assert pickle.loads(pickle.dumps(origin)) == origin
