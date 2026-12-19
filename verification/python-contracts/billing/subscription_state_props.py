"""Subscription event rules: apps/api/app/services/payments/subscription_events.py:149-205,173,376.

Rules: (1) a cancel scheduled for period end never changes the status, whatever status the payload
reports, and an immediate cancel sets CANCELLED; (2) an event stamped the same instant as the row's
last event is applied, only a strictly older one is stale, and a row with no last event is never
stale; (3) a plan change owes no workflow pause/resume and no paid-state sync.
Why: Terms promise Pro until the period ends (an early downgrade is a refund complaint); two Dodo
events in one second must not lose the second; a plan change that pauses automation silently
costs a paying user their workflows.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys
from types import SimpleNamespace

from crosshair.core import realize

# subscription_events imports the repositories, which boot settings: hermetic env first,
# as the protocol checks do (verification/python-protocols/check.py).
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps" / "api"))
import tests.offline_env  # noqa: F401  # isort: skip

from app.models.payment_models import SubscriptionStatus, SubscriptionUpdate
from app.services.payments.subscription_events import (
    SubscriptionEvent,
    SubscriptionEventKind,
    _cancelled_state,
    _is_stale,
    _owed_by_transition,
    _plan_changed_state,
)

_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)
_PAYLOAD_STATUSES = tuple(status.value for status in SubscriptionStatus)


def _data(*, scheduled: bool, payload_status: str) -> SimpleNamespace:
    return SimpleNamespace(
        cancel_at_next_billing_date=scheduled,
        status=payload_status,
        customer=SimpleNamespace(customer_id="cus_1"),
        cancelled_at=None,
        next_billing_date=None,
        subscription_id="sub_1",
        product_id="pdt_pro",
        quantity=1,
        recurring_pre_tax_amount=3000,
    )


def cancel_keeps_pro_until_expiry(scheduled: bool, payload_status_index: int) -> None:
    """Check a scheduled cancel leaves the status alone and an immediate one cancels it."""
    assert 0 <= payload_status_index < len(_PAYLOAD_STATUSES)
    scheduled = realize(scheduled)
    data = _data(scheduled=scheduled, payload_status=_PAYLOAD_STATUSES[payload_status_index])
    desired = _cancelled_state(data)  # type: ignore[arg-type]
    assert desired.cancel_at_next_billing_date is scheduled
    if scheduled:
        assert "status" not in desired.model_fields_set
    else:
        assert desired.status == SubscriptionStatus.CANCELLED


def equal_timestamp_is_not_stale(row_seconds: int, event_seconds: int, has_last: bool) -> None:
    """Check only a strictly older event is stale, and a row with no last event never is."""
    assert 0 <= row_seconds <= 10**6
    assert 0 <= event_seconds <= 10**6
    last = _EPOCH + timedelta(seconds=row_seconds) if has_last else None
    row = SimpleNamespace(last_event_at=last)
    event = SimpleNamespace(occurred_at=_EPOCH + timedelta(seconds=event_seconds))
    stale = _is_stale(row, event)  # type: ignore[arg-type]
    assert stale == (has_last and event_seconds < row_seconds)


def plan_change_owes_nothing(quantity: int, amount: int) -> None:
    """Check a plan change sets no status or cancel flag, so it owes no pause, resume or sync."""
    assert 0 <= quantity <= 10**3
    assert 0 <= amount <= 10**9
    data = _data(scheduled=False, payload_status="active")
    data.quantity, data.recurring_pre_tax_amount = realize(quantity), realize(amount)
    changes: SubscriptionUpdate = _plan_changed_state(data)  # type: ignore[arg-type]
    assert not {"status", "cancel_at_next_billing_date"} & changes.model_fields_set
    event = SubscriptionEvent(
        kind=SubscriptionEventKind.PLAN_CHANGED,
        occurred_at=_EPOCH,
        data=data,  # type: ignore[arg-type]
    )
    assert _owed_by_transition(event, "user_1", changes) == []
