"""Daily catch-up on App Store notifications that never reached GAIA."""

from datetime import UTC, datetime

from app.services.payments.apple.missed_notifications import replay_missed_notifications
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def replay_missed_apple_notifications(_ctx: ArqJobContext) -> str:
    """Process what Apple gave up delivering, so a renewal or refund sent during an outage still lands."""
    outcomes = await replay_missed_notifications(datetime.now(UTC))
    summary = {status.value: count for status, count in outcomes.items()}
    log.set(apple_missed_notifications=summary)
    return f"replayed={outcomes.total()}"
