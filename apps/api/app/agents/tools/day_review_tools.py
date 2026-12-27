"""The day review's one act outside its notes: waking a chat to do what was missed there."""

from typing import Annotated

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.constants.todos import WAKE_CHAT_TOOL
from app.models.agent_config import read_agent_configurable
from app.models.agent_models import get_user_id
from app.services.todos.day_review import is_day_review, schedule_wake


@tool(WAKE_CHAT_TOOL)
async def wake_chat(
    config: RunnableConfig,
    conversation_id: Annotated[str, "The chat to wake, by its conversation id"],
    message: Annotated[
        str,
        "What you should have done there, why, and what to do now, with every fact it needs: "
        "the chat sees nothing you read elsewhere",
    ],
) -> str:
    """Wake a past chat to do what you should have done there. Only the nightly day review can.

    It wakes in the morning, checks whether this is already done, and works in that chat with
    its usual approvals.
    """
    user_id = get_user_id(config)
    if not await is_day_review(read_agent_configurable(config).active_todo_id, user_id):
        return "Not woken: only the nightly day review wakes chats."
    if not message.strip():
        return "Not woken: say what the chat should do."
    if refusal := await schedule_wake(user_id, conversation_id, message):
        return f"Not woken: {refusal.value}."
    return "That chat wakes in the morning with your message."


tools = [wake_chat]
