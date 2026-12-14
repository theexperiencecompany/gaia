"""Count every outbox attempt by effect and how it ended, the signal the outbox alert reads.

failed is a row given up on after its last attempt: an email never sent, a billing follow-up
never applied. Every series is created at zero when the API and the worker start serving
metrics, so the first failure after a restart is an increase increase() can see.
"""

from prometheus_client import Counter

from app.constants.outbox import OutboxEffect, OutboxOutcome
from app.utils.prometheus_registry import register_once

OUTBOX_EFFECT_TOTAL = register_once(
    "gaia_outbox_effect_total",
    lambda: Counter(
        name="gaia_outbox_effect_total",
        documentation="Outbox effect attempts by effect and outcome; failed is a row given up on for good",
        labelnames=("effect", "outcome"),
    ),
)


def create_outbox_series() -> None:
    """Create every outbox series at zero, so its first increment is visible."""
    for effect in OutboxEffect:
        for outcome in OutboxOutcome:
            OUTBOX_EFFECT_TOTAL.labels(effect.value, outcome.value)
