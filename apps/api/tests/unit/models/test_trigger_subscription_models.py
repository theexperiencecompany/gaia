"""Trigger subscription models: the stored deadline, and what survives the ARQ pickle round trip."""

from datetime import UTC, datetime, timedelta, timezone
import pickle
import time

import pytest

from app.models.trigger_subscription_models import (
    SubscriptionAction,
    SubscriptionResolution,
    TriggerOrigin,
    TriggerSubscription,
)

pytestmark = pytest.mark.unit


def _origin() -> TriggerOrigin:
    return TriggerOrigin(
        subscription_id="sub-1", trigger_name="gmail_new_message", payload={"subject": "Hi"}
    )


IST = timezone(timedelta(hours=5, minutes=30))


class TestTheStoredDeadline:
    def test_it_is_utc_to_the_second_whatever_the_host_zone(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("TZ", "Asia/Kolkata")
        time.tzset()
        try:
            watch = TriggerSubscription(
                trigger_name="gmail_new_message",
                action=SubscriptionAction.EXECUTE,
                resolution=SubscriptionResolution.ACCOUNT,
                expires_at=datetime(2026, 12, 2, 23, 0, 0, 999_999, tzinfo=IST),
            )
        finally:
            monkeypatch.undo()
            time.tzset()

        assert watch.expires_at is not None
        assert watch.expires_at.utcoffset() == timedelta(0)
        assert watch.expires_at == datetime(2026, 12, 2, 17, 30, tzinfo=UTC)


class TestTriggerOriginUnpickle:
    @pytest.mark.parametrize(
        ("missing", "default"),
        [("final_fire", False), ("payload", {}), ("quiet_hours_bypass", None)],
    )
    def test_a_job_queued_before_a_field_existed_reads_its_default(
        self, missing: str, default: object
    ) -> None:
        state = _origin().__getstate__()
        state["__dict__"] = {k: v for k, v in state["__dict__"].items() if k != missing}
        restored = TriggerOrigin.__new__(TriggerOrigin)

        restored.__setstate__(state)

        assert getattr(restored, missing) == default

    def test_a_current_job_round_trips_unchanged(self) -> None:
        origin = _origin().model_copy(update={"final_fire": True})

        assert pickle.loads(pickle.dumps(origin)) == origin
