"""Pure coalescing-window and buffer-TTL math for integration triggers (outside triggers/__init__)."""

from app.constants.triggers import PER_EMAIL_TRIGGER_NAMES
from app.models.trigger_configs import GmailPollInboxConfig
from app.models.workflow_models import TriggerConfig

# The buffer must outlive its own deferred job even when the worker lags — a
# 1-minute window's 4x TTL still lost a batch to a 268s worker outage. The
# floor keeps short windows restart-proof; the multiplier bounds long ones.
TRIGGER_BATCH_TTL_MULTIPLIER = 4
TRIGGER_BATCH_TTL_FLOOR_SECONDS = 60 * 60

# Window for per-email triggers with no declared interval. Daily, deliberately:
# everything built on them is digest-shaped, and one free-tier run costs the
# whole free daily budget.
PER_EMAIL_FALLBACK_WINDOW_SECONDS = 24 * 60 * 60


def coalesce_window_seconds(trigger_config: TriggerConfig) -> int:
    """Seconds to batch this trigger's events over, or 0 to fire immediately.

    A poll trigger's window IS its configured interval, so "polls your inbox
    every N minutes" finally describes what the workflow does. The account-level
    per-email triggers declare no interval at all, so they get the daily fallback
    — they fire once per email, which is never a cadence anyone chose.
    """
    trigger_data = trigger_config.trigger_data
    if isinstance(trigger_data, GmailPollInboxConfig):
        return trigger_data.interval * 60
    if trigger_config.trigger_name in PER_EMAIL_TRIGGER_NAMES:
        return PER_EMAIL_FALLBACK_WINDOW_SECONDS
    return 0


def _batch_ttl_seconds(window_seconds: int) -> int:
    return max(window_seconds * TRIGGER_BATCH_TTL_MULTIPLIER, TRIGGER_BATCH_TTL_FLOOR_SECONDS)
