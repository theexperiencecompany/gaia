"""The comms agent's one way to answer what waits on the user: an approval, a workflow draft or a question."""

from typing import Annotated

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ToolException, tool

from app.constants.hil import ANSWER_OPEN_ITEM_TOOL_NAME, ApprovalDecision
from app.models.agent_models import get_user_id, read_agent_configurable
from app.services.hil.open_items import ItemAnswer, answer_open_item as answer_item
from shared.py.wide_events import log


@tool(ANSWER_OPEN_ITEM_TOOL_NAME)
async def answer_open_item(
    config: RunnableConfig,
    item_id: Annotated[str, "The id of the open item the user answered, from the open items list."],
    decision: Annotated[
        ApprovalDecision | None,
        "For an approval or a workflow draft: approve or deny, as the user said. None for a question.",
    ] = None,
    text: Annotated[
        str | None,
        "For a question: the user's answer in their words. For an approval or a draft: the change "
        "they asked for with a yes, or the reason they gave with a no; None when they gave none.",
    ] = None,
) -> str:
    """Record the user's answer to one item waiting on them, so the work it holds carries on.

    Call it once per item the user's message answered, with that item's id. Never answer an
    item the user did not answer, and never guess a decision they did not give.
    """
    conversation_id = read_agent_configurable(config).thread_id
    if conversation_id is None:
        raise ToolException("This run has no chat, so there is no item to answer here.")
    user_id = get_user_id(config)
    taken = await answer_item(user_id, conversation_id, item_id, ItemAnswer(decision, text))
    log.set(tool={"name": "answer_open_item", "decision": decision, "taken": taken})
    if not taken:
        return (
            f"Item {item_id} was already decided or answered before this reply, so nothing "
            "changed. Tell the user only if it matters to what they said."
        )
    return f"Recorded the user's answer to {item_id}; the work it held carries on from here."


# An answer the item cannot take (not open here, wrong shape, a consent) is the model's to correct.
answer_open_item.handle_tool_error = True
