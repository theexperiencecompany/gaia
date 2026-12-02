"""Log a connect message in a chat conversation, which the conversation's bot delivers like any Notice."""

from app.constants.vault import SECRET_REQUEST_TTL_SECONDS
from app.models.conversation_log_models import Notice
from app.services.conversation.log import accept
from app.services.conversation.runtime import runtime_ports

NOTICE_ORIGIN = "connector_connect"
_SECONDS_PER_MINUTE = 60


async def log_notice(conversation_id: str, user_id: str, notice_id: str, text: str) -> int:
    """Log text as a Notice, once per notice_id, and return its seq."""
    accepted = await accept(
        runtime_ports(),
        conversation_id,
        user_id,
        Notice(id=notice_id, text=text, origin=NOTICE_ORIGIN),
    )
    return accepted.appended.logged.seq


async def tell_secret_link(
    conversation_id: str, user_id: str, label: str, ask_id: str, url: str
) -> None:
    """Send the short link to a secret request's page, once per ask_id; the secret never goes in the chat."""
    minutes = SECRET_REQUEST_TTL_SECONDS // _SECONDS_PER_MINUTE
    await log_notice(
        conversation_id,
        user_id,
        f"secret-request:{ask_id}",
        f"[{label}]({url}) to carry on.\nIt opens a GAIA page, signed in as you; enter it "
        f"there, never in this chat. The link opens once, within {minutes} minutes.",
    )
