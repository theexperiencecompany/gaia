"""Start a chat user's connector sign-in off the run that asked for it."""

from app.services.connectors.chat_connect import tell_cli_login
from app.workers.task_envelope import ArqJobContext


async def connector_chat_connect(
    _ctx: ArqJobContext, user_id: str, conversation_id: str, connector_id: str
) -> str:
    """Start the connector's sign-in and tell the conversation its link and each step after."""
    await tell_cli_login(user_id, conversation_id, connector_id)
    return f"connector_chat_connect {connector_id}"
