"""The Inbox desk's one write outside its notes: the account cursors and the questions it asked."""

from datetime import UTC, datetime
import re
from typing import Annotated

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.constants.task_work import RECORD_INBOX_DESK_PROGRESS_TOOL, InboxDeskAsk
from app.db.repositories.tasks import task_repository
from app.models.agent_models import get_user_id
from app.models.external_ref_models import ExternalRefSource
from app.models.task_models import DeskProgress

# what a Gmail account id looks like: a mail address or a name is not one
_ACCOUNT_ID = re.compile(r"^[A-Za-z0-9_-]+$")


@tool(RECORD_INBOX_DESK_PROGRESS_TOOL)
async def record_inbox_desk_progress(
    config: RunnableConfig,
    task_id: Annotated[str, "The Inbox desk's task id"],
    processed_at: Annotated[
        dict[str, int] | None,
        "Each Gmail account id this run processed, to the fetched_at its mail subagent "
        "returned, in Unix seconds",
    ] = None,
    asked: Annotated[InboxDeskAsk | None, "The Asking once question this run asked"] = None,
) -> str:
    """Record an Inbox desk run's progress: each account's last processed time and a question asked once.

    Only the Inbox desk keeps this state, and only through this tool: a cursor never moves
    back and an asked question stays asked, whatever else is written to the desk's files.
    """
    accounts = processed_at or {}
    if bad := [account for account in accounts if not _ACCOUNT_ID.match(account)]:
        return f"Not recorded: {', '.join(bad)} is not a Gmail account id."
    if not accounts and asked is None:
        return "Not recorded: give processed_at, asked or both."
    now = datetime.now(UTC)
    # A cursor only moves forward, so one past now (milliseconds, say) would freeze the account.
    if bad_times := [
        f"{account}: {seconds}"
        for account, seconds in accounts.items()
        if not 0 <= seconds <= now.timestamp()
    ]:
        return f"Not recorded: {', '.join(bad_times)} is not a past time in Unix seconds."
    desk = await task_repository.get(task_id, user_id=get_user_id(config))
    if desk is None or desk.external_ref_source is not ExternalRefSource.INBOX_DESK:
        return f"Not recorded: {task_id} is not your Inbox desk."
    await task_repository.note_desk_progress(
        desk.id,
        DeskProgress(processed_at=accounts, asked={asked: now.date()} if asked is not None else {}),
    )
    return f"Recorded the Inbox desk's progress on {task_id}."


tools = [record_inbox_desk_progress]
