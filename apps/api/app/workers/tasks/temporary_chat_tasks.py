"""The cron that ends temporary chats left idle and deletes the ones that are over."""

from datetime import UTC, datetime

from app.services.conversation.temporary import delete_over_temporary_chats
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def delete_temporary_chats(_ctx: ArqJobContext) -> str:
    """Delete every temporary chat that is over, and report how many went."""
    deleted = await delete_over_temporary_chats(datetime.now(UTC))
    log.set(temporary_chats={"deleted": deleted})
    return f"deleted={deleted}"
