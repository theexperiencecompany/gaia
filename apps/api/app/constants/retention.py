"""Retention periods with no domain constants module of their own; app/db/retention.py enforces them."""

from datetime import timedelta
from typing import Final

#: A bot thread quiet this long starts a fresh conversation when its user writes again.
BOT_SESSION_RETENTION: Final = timedelta(days=30)
#: Hourly usage snapshots; the llm_calls ledger, the durable money history, never expires.
USAGE_RECORD_RETENTION: Final = timedelta(days=90)
