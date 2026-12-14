"""The comms agent's one way to answer what waits on the user: an approval, a workflow draft or a question."""

from collections.abc import Sequence
import re
from typing import Annotated

from langchain_core.messages import AnyMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ToolException, tool
from langgraph.prebuilt import InjectedState

from app.agents.llm.multimodal import extract_text_content
from app.constants.conversation import MESSAGE_HANDLE
from app.constants.hil import ANSWER_OPEN_ITEM_TOOL_NAME, ApprovalDecision
from app.models.agent_models import get_user_id, read_agent_configurable
from app.services.hil.open_items import ItemAnswer, answer_open_item as answer_item
from shared.py.wide_events import log

# A user's message opens with its handle, "[#7] "; GAIA's own notes in the thread do not.
_USER_MESSAGE = re.compile(re.escape(MESSAGE_HANDLE).replace(r"\{seq\}", r"\d+"))
_APOSTROPHES = str.maketrans({"\u2019": "'", "\u2018": "'"})
OWN_WORDS_REFUSAL = (
    "A question is answered only in the user's own words, copied from their message. "
    "Their message did not answer this one: leave it waiting, and make no call for it."
)


@tool(ANSWER_OPEN_ITEM_TOOL_NAME)
async def answer_open_item(
    config: RunnableConfig,
    messages: Annotated[list[AnyMessage], InjectedState("messages")],
    item_id: Annotated[str, "The id of the open item the user answered, from the open items list."],
    decision: Annotated[
        ApprovalDecision | None,
        "For an approval or a workflow draft: approve or deny, as the user said. None for a question.",
    ] = None,
    change: Annotated[
        str | None,
        "For an approval or a draft: only what the user asked to be different, such as 'make it "
        "9am' with a yes or 'send it to Sam instead' with a no. None when they just decided: "
        "'yes', 'create', 'go ahead' and 'do it' are a decision with no change.",
    ] = None,
    answer: Annotated[
        str | None,
        "For a question: the user's words that answer what it asked. None for an approval, and "
        "never words that ask for something else.",
    ] = None,
) -> str:
    """Record the user's answer to one item waiting on them, so the work it holds carries on.

    Call it only for a message that is clearly a reply to that item, once per item it
    answered. A new request answers nothing, even right after an item was asked.
    """
    conversation_id = read_agent_configurable(config).thread_id
    if conversation_id is None:
        raise ToolException("This run has no chat, so there is no item to answer here.")
    if answer is not None and not said_by_user(messages, answer):
        raise ToolException(OWN_WORDS_REFUSAL)
    user_id = get_user_id(config)
    taken = await answer_item(
        user_id, conversation_id, item_id, ItemAnswer(decision, change, answer)
    )
    log.set(tool={"name": "answer_open_item", "decision": decision, "taken": taken})
    if not taken:
        return (
            f"Item {item_id} was already decided or answered before this reply, so nothing "
            "changed. Tell the user only if it matters to what they said."
        )
    return f"Recorded the user's answer to {item_id}; the work it held carries on from here."


# An answer the item cannot take (not open here, wrong shape, a consent) is the model's to correct.
answer_open_item.handle_tool_error = True


def said_by_user(messages: Sequence[AnyMessage], words: str) -> bool:
    """Return whether words were written by the user in one of their messages in this chat."""
    wanted = _plain(words)
    return bool(wanted) and any(
        wanted in _plain(_USER_MESSAGE.sub("", text, count=1))
        for message in messages
        if isinstance(message, HumanMessage)
        and _USER_MESSAGE.match(text := extract_text_content(message.content))
    )


def _plain(text: str) -> str:
    return " ".join(text.translate(_APOSTROPHES).casefold().split())
