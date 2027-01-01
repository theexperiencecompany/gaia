"""The comms agent's one way to answer what waits on the user: an approval, a workflow draft or a question."""

from collections.abc import Sequence
from typing import Annotated, Literal

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import InjectedToolCallId, ToolException, tool
from langgraph.prebuilt import InjectedState
from pydantic import BaseModel, ConfigDict, Field

from app.agents.core.agent_utils import ToolCallView
from app.agents.llm.multimodal import extract_text_content
from app.constants.conversation import LOG_SEQ, USER_MESSAGE_OPENING
from app.constants.general import CALL_EXECUTOR_NAME
from app.constants.hil import ANSWER_OPEN_ITEM_TOOL_NAME, ApprovalDecision
from app.models.agent_models import get_user_id, read_agent_configurable
from app.services.hil.answer_check import Anchor, Justification, load_said_turn
from app.services.hil.open_items import (
    AnswerOutcome,
    ItemAnswer,
    answer_open_item as answer_item,
)
from shared.py.wide_events import log

# A user's message opens with its handle, "[#7] "; GAIA's own notes in the thread do not.
#: What the agent is told after an answer, by its outcome; {summary} is the item as the user saw it.
TAKEN_RESULT = (
    "Recorded their answer to “{summary}”. Say back in a few words what you took it as (like "
    "“Reconnecting WHOOP”), so they can correct you."
)
UNSURE_RESULT = (
    "Nothing recorded. Ask them in one short line whether they meant “{summary}”, like “Did "
    "you mean the WHOOP reconnect?”"
)
TAKEN_FOR_CHAT_RESULT = (
    "That is their answer to “{summary}”, but the work that asked it is paused until you hand "
    "the answer on: call call_executor now with the answer as the task, the answer's words in "
    "answer_words alone (and choice, when they picked one of the options offered; requests only "
    "for separate new asks in the same message, left out when there are none), then say back in "
    "a few words what you took it as."
)
#: Ends every refusal: nothing changed, so the reply may not say it did.
NOTHING_RECORDED = "Nothing changed, so never tell the user it was done, skipped or approved."
ALREADY_RESULT = (
    "“{summary}” was already decided or answered before this reply, so nothing changed. Tell "
    "the user only if it matters to what they said."
)


@tool(ANSWER_OPEN_ITEM_TOOL_NAME)
async def answer_open_item(
    config: RunnableConfig,
    messages: Annotated[list[AnyMessage], InjectedState("messages")],
    tool_call_id: Annotated[str, InjectedToolCallId],
    item_id: Annotated[str, "The id of the open item the user answered, from the open items list."],
    user_words: Annotated[
        str,
        "Only the words in the user's newest message that answer this item, copied exactly as "
        "they wrote them: 'yeah reconnect it', 'the work one', 'yes but make it 9am'. Never "
        "the words of a request in the same message.",
    ],
    anchor: Annotated[
        Anchor,
        "Why the words are this item's. follows: the item was the last thing GAIA sent before "
        "their message, so a reply like 'yeah do it' is to it. named: the quote itself contains "
        "the name shown as 'about' on the item ('it' names nothing). reply_to: their message is "
        "a reply to its message. several: their message decides numbered items together by count or "
        "place, like 'send all but the second' or 'yes to everything': call once for each item it "
        "decides, each with the whole phrase as user_words and its item_name.",
    ],
    sure: Annotated[
        Literal["yes", "unsure"],
        "unsure when the message could mean this item or something else: nothing is recorded, "
        "and you ask them which they meant.",
    ],
    requests: Annotated[
        list[str] | None,
        "Every part of the same message that asks for something new, copied exactly, such as "
        "'add Dune 3 to my calendar'. Those words never answer an item.",
    ] = None,
    item_name: Annotated[
        str | None,
        "With anchor=several: this item's own name, copied from the line its id is on (its "
        "'about', or its summary when others share that). Code checks it belongs to item_id.",
    ] = None,
    message: Annotated[
        int | None,
        "The [#n] of the user's message the words come from, when this turn holds more than "
        "one; leave it out for their newest.",
    ] = None,
    choice: Annotated[
        str | None, "When the item offered choices: the one they picked, as it was offered."
    ] = None,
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
) -> str:
    """Record the user's answer to one item waiting on them, so the work it holds carries on.

    Call it only for a message that replies to that item, once per item it answered; a new
    request answers nothing. Code checks the quote, the requests and the reason before it stands.
    """
    conversation_id = read_agent_configurable(config).thread_id
    if conversation_id is None:
        raise ToolException("This run has no chat, so there is no item to answer here.")
    sent = _user_seqs(messages)
    if message is not None and message not in sent:
        named = " or ".join(f"#{seq}" for seq in sent)
        raise ToolException(
            f"#{message} isn't one of the user's messages in this turn: name {named}."
        )
    latest = sent[-1] if sent else None
    seq = message if message is not None else latest
    said = None if seq is None else await load_said_turn(conversation_id, get_user_id(config), seq)
    if seq is None or said is None:
        raise ToolException("There's no message from the user in this turn to read an answer from.")
    why = Justification(
        user_words=user_words,
        anchor=anchor,
        requests=tuple(requests or ()),
        choice=choice,
        item_name=item_name,
        handing_off=_hands_off_beside(messages, tool_call_id, seq),
    )
    answered = await answer_item(
        get_user_id(config),
        conversation_id,
        item_id,
        ItemAnswer(why=why, sure=sure == "yes", decision=decision, change=change),
        said,
    )
    log.set(tool={"name": "answer_open_item", "decision": decision, "outcome": answered.outcome})
    match answered.outcome:
        case AnswerOutcome.UNSURE:
            return UNSURE_RESULT.format(summary=answered.summary)
        case AnswerOutcome.ALREADY:
            return ALREADY_RESULT.format(summary=answered.summary)
        case AnswerOutcome.TAKEN:
            return TAKEN_RESULT.format(summary=answered.summary)
        case AnswerOutcome.TAKEN_FOR_CHAT:
            return TAKEN_FOR_CHAT_RESULT.format(summary=answered.summary)


def _refused(error: ToolException) -> str:
    """Return a refusal for the model to correct, saying nothing changed so the reply claims nothing."""
    return f"{error} {NOTHING_RECORDED}"


# An answer the item cannot take (not open here, reasons that don't hold, a consent) is the model's to correct.
answer_open_item.handle_tool_error = _refused


def _user_seqs(messages: Sequence[AnyMessage]) -> list[int]:
    """Return the log seqs of the user's messages in the turn, oldest first; GAIA's own notes carry no handle."""
    return [
        seq
        for message in messages
        if isinstance(message, HumanMessage)
        and isinstance(seq := message.additional_kwargs.get(LOG_SEQ), int)
        and USER_MESSAGE_OPENING.match(extract_text_content(message.content))
    ]


class _HandOff(BaseModel):
    """The part of a call_executor call that says which of the user's messages it handles."""

    model_config = ConfigDict(extra="ignore")

    for_messages: list[int] = Field(default_factory=list)


def _hands_off_beside(messages: Sequence[AnyMessage], tool_call_id: str, seq: int) -> bool:
    """Return whether the step making this call also hands off work for the message at seq."""
    for message in reversed(messages):
        if not isinstance(message, AIMessage):
            continue
        calls = [ToolCallView.model_validate(call) for call in message.tool_calls]
        if any(call.id == tool_call_id for call in calls):
            return any(
                call.name == CALL_EXECUTOR_NAME
                and seq in _HandOff.model_validate(call.args).for_messages
                for call in calls
            )
    return False
