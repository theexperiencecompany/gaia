"""A trigger batch's window and buffer lifetime: apps/api/app/services/triggers/batching.py:81,98.

Rule: a poll trigger's batch window is its interval in seconds, and the buffer outlives the job
that drains it: its TTL is at least four windows and never under an hour.
Why: a buffer that expires before its drain job runs loses the batch silently (a 1-minute window's
4x TTL once lost a batch to a 268 s worker outage). Callers pass GmailPollInboxConfig.interval
(minutes, validated 1 to 1440) and the window of a held drain (seconds until the quiet hours end).
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before the app imports

from app.models.trigger_configs import GmailPollInboxConfig
from app.models.workflow_models import TriggerConfig, TriggerType
from app.services.trigger_batch_window import _batch_ttl_seconds, coalesce_window_seconds


def buffer_outlives_its_drain_job(window_seconds: int) -> None:
    """Check the buffer's TTL covers four windows and at least an hour."""
    assert 0 <= window_seconds <= 90_000
    ttl = _batch_ttl_seconds(window_seconds)
    assert ttl >= 4 * window_seconds
    assert ttl >= 3600


def a_poll_window_is_its_interval(interval_minutes: int) -> None:
    """Check a poll trigger batches over exactly its configured interval."""
    assert 1 <= interval_minutes <= 1440
    config = TriggerConfig.model_construct(
        type=TriggerType.INTEGRATION,
        trigger_name="gmail_poll_inbox",
        trigger_data=GmailPollInboxConfig.model_construct(interval=interval_minutes),
    )
    assert coalesce_window_seconds(config) == interval_minutes * 60
