"""Count how each account erasure ended, the signal the account-erasure alert reads.

stuck is an account whose erasure failed ERASE_ALERT_ATTEMPTS times or more: personal data is
being kept past the date its owner was given. Every series is created at zero when the API starts
serving metrics, so the first stuck account after a restart is an increase increase() can see.
"""

from enum import StrEnum

from prometheus_client import Counter

from app.utils.prometheus_registry import register_once


class ErasureOutcome(StrEnum):
    """How one run on one account ended."""

    ERASED = "erased"
    RETRYING = "retrying"
    STUCK = "stuck"


ACCOUNT_ERASURE_TOTAL = register_once(
    "gaia_account_erasure_total",
    lambda: Counter(
        name="gaia_account_erasure_total",
        documentation="Account erasure runs by outcome; stuck has failed three times or more",
        labelnames=("outcome",),
    ),
)


def create_erasure_series() -> None:
    """Create every erasure series at zero, so its first increment is visible."""
    for outcome in ErasureOutcome:
        ACCOUNT_ERASURE_TOTAL.labels(outcome.value)
