"""Retention periods with no domain constants module of their own; app/db/retention.py enforces them."""

from datetime import timedelta
from typing import Final

#: A bot thread quiet this long starts a fresh conversation when its user writes again.
BOT_SESSION_RETENTION: Final = timedelta(days=30)
#: Per-call LLM records and usage snapshots; usage_daily, the durable money history, never expires.
USAGE_RECORD_RETENTION: Final = timedelta(days=90)
