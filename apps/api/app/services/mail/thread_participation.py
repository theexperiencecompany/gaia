"""Whether the user has written in a Gmail thread, read from the thread's own labels."""

from app.models.integrations.gmail import GmailThreadData
from app.services.composio.custom_tools.gmail_constants import (
    GMAIL_API_BASE,
    GMAIL_SENT_LABEL,
    GMAIL_TOOLKIT,
)
from app.services.composio.proxy_client import ProxyRequest, proxy_request
from app.services.mail.thread_reader import gmail_account_scope

# Only each message's id and labels: a long thread costs one small read.
_THREAD_LABELS_QUERY = {"format": "minimal", "fields": "messages(id,labelIds)"}


async def user_wrote_in_thread(
    user_id: str, thread_id: str, *, message_id: str | None, account_id: str | None
) -> bool:
    """Whether a message other than message_id in the thread carries Gmail's SENT label.

    Reads the account the event arrived on, or the one a run already scoped; raises when Gmail
    cannot say.
    """
    with await gmail_account_scope(user_id, account_id):
        data = await proxy_request(
            ProxyRequest(
                user_id=user_id,
                toolkit=GMAIL_TOOLKIT,
                endpoint=f"{GMAIL_API_BASE}/users/me/threads/{thread_id}",
                method="GET",
                query=_THREAD_LABELS_QUERY,
            )
        )
    thread = GmailThreadData.model_validate(data)
    return any(
        GMAIL_SENT_LABEL in (message.label_ids or ())
        for message in thread.messages
        if message.id != message_id
    )
