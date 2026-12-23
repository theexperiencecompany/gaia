"""Bring back what GAIA switched off while a user was away, once they return."""

from app.services.tasks.engine.circumstances import user_returned
from shared.py.wide_events import log


async def reactivate_user(user_id: str) -> int:
    """Switch the tasks paused for the user's absence back on; return how many."""
    resumed = await user_returned(user_id)
    log.set_ns("reactivation", tasks_resumed=resumed)
    return resumed
