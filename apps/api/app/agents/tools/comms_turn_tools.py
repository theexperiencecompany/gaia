"""How comms says which of the user's messages it dealt with, and ends a turn not worth a message.

Each is a tool call, so the choice arrives as arguments its schema validated, never inside
reply text. Every one names the messages it closes by their [#n] handle; a message stays open
until one does. The comms graph ends the turn after a step whose calls are all of these
(turn_ending), so no model call follows. A hand-off to the executor ends it too: the call carries
the acknowledgement the user reads.
"""

from collections.abc import Sequence
from typing import Annotated

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolCall
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ToolException, tool
from langgraph.prebuilt import InjectedState
from pydantic import BaseModel, Field, StringConstraints, ValidationError, model_validator

from app.agents.core.comms_ledger import Closing, attach_files, close
from app.agents.llm.multimodal import extract_text_content
from app.constants.chat import ConversationSource
from app.constants.comms import ANSWERED_TOOL_NAME, REACT_TOOL_NAME, STAY_SILENT_TOOL_NAME
from app.constants.conversation import LOG_SEQ
from app.constants.general import CALL_EXECUTOR_NAME
from app.constants.reactions import (
    EMOJI_PRESENTATION_SELECTOR,
    OFFENSIVE_REACTION_EMOJI,
    REACTION_PALETTE_BY_SURFACE,
)
from app.models.agent_config import read_agent_configurable
from shared.py.analytics.catalog.properties import Emoji

_HANDLES = "The [#n] handles of the user's messages, as numbers (#7 is 7)."
_ATTACH = "Paths of the files your work wrote that this reply sends the user. Only these go; empty sends none."


class AnsweredArgs(BaseModel):
    message_ids: list[int] | None = Field(default=None, description=_HANDLES)
    attach: list[str] | None = Field(default=None, description=_ATTACH)

    @model_validator(mode="after")
    def _names_or_attaches(self) -> "AnsweredArgs":
        if not self.message_ids and not self.attach:
            raise ValueError("name the messages answered, attach files, or both")
        return self


class ReactArgs(BaseModel):
    emoji: Emoji = Field(description="Exactly one emoji, nothing else.")
    message_id: int = Field(description="The [#n] handle of the message to react to, as a number.")


class StaySilentArgs(BaseModel):
    reason: str = Field(description="Why nothing is worth saying. For the logs, never shown.")
    message_ids: list[int] = Field(
        default_factory=list,
        description=f"{_HANDLES} Empty when no message is open (a background result, a hand-off).",
    )


def reaction_refusal(emoji: str, config: RunnableConfig) -> str | None:
    """Return why emoji cannot be this run's reaction, for the model to pick again; None when it can."""
    if emoji in OFFENSIVE_REACTION_EMOJI:
        return f"{emoji} is not a reaction GAIA uses. Pick another emoji, or reply in words."
    surface = ConversationSource.coerce(read_agent_configurable(config).conversation_source)
    if surface is None:
        return None
    allowed = REACTION_PALETTE_BY_SURFACE.get(surface)
    if allowed is None or emoji.replace(EMOJI_PRESENTATION_SELECTOR, "") in allowed:
        return None
    return (
        f"{surface.display_name} does not accept {emoji} as a reaction. "
        f"Pick exactly one of: {' '.join(allowed)}"
    )


@tool(ANSWERED_TOOL_NAME)
async def answered(
    config: RunnableConfig,
    messages: Annotated[list[AnyMessage], InjectedState("messages")],
    message_ids: Annotated[list[int] | None, _HANDLES] = None,
    attach: Annotated[list[str] | None, _ATTACH] = None,
) -> str:
    """Name the user's messages your reply answers, and attach the files it sends.

    Name them when two or more are open; with one open, your reply answers it, and you call
    this only to attach files. A file your work wrote goes to the user only when you list its
    path in attach; with no message open (a finished task's result), list no handles.

    Write the reply's words in this same message first: this only names them. Alone, it ends
    your turn; beside other calls (a lookup, a hand-off), the turn goes on. Example: "36" with
    answered([6]) beside the next lookup, while #4 stays open for the research.
    """
    if not message_ids and not attach:
        raise ToolException("Name the messages you answered, attach files, or both.")
    if message_ids:
        unworded = unanswered_in_words(messages, message_ids)
        if unworded:
            raise ToolException(
                f"Nothing you wrote answers {', '.join(f'#{seq}' for seq in unworded)} yet. "
                "Write the answer in your reply, then name it."
            )
        close(config, Closing.ANSWERED, message_ids)
    if attach:
        attach_files(config, attach)
    return "Noted."


def unanswered_in_words(messages: Sequence[AnyMessage], seqs: Sequence[int]) -> list[int]:
    """Return the seqs no reply text written after that message could answer."""
    arrived = {
        seq: index
        for index, message in enumerate(messages)
        if isinstance(message, HumanMessage)
        and isinstance(seq := message.additional_kwargs.get(LOG_SEQ), int)
    }
    worded = [
        index
        for index, message in enumerate(messages)
        if isinstance(message, AIMessage) and extract_text_content(message.content).strip()
    ]
    since = {seq: arrived.get(seq, len(messages)) for seq in seqs}
    # `>=` reads the same: a reply's index is never a user message's, nor len(messages).
    return [seq for seq in seqs if not any(i > since[seq] for i in worded)]  # pragma: no mutate


@tool(REACT_TOOL_NAME, args_schema=ReactArgs)
async def react(emoji: str, message_id: int, config: RunnableConfig) -> str:
    """Answer one message with a tap-back reaction instead of words; ends your turn.

    It shows as a reaction on that message, or as the bare emoji where the platform has
    none. Write no text beside it.
    """
    refusal = reaction_refusal(emoji, config)
    if refusal is not None:
        return refusal
    close(config, Closing.REACTED, [message_id], emoji)
    return f"Reacted {emoji}."


@tool(STAY_SILENT_TOOL_NAME, args_schema=StaySilentArgs)
async def stay_silent(
    reason: str, config: RunnableConfig, message_ids: list[int] | None = None
) -> str:
    """Send the user nothing for these messages; ends your turn. Write no text beside it."""
    del reason
    if message_ids:
        close(config, Closing.SILENT, message_ids)
    return "Sent nothing."


# A refusal (a message not open, a reply with no words) is the model's to correct: a result, not a raise.
for _closer in (answered, react, stay_silent):
    _closer.handle_tool_error = True


class HandedArgs(BaseModel):
    """A hand-off to the executor; its acknowledgement is the reply."""

    acknowledgement: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


TurnEnding = AnsweredArgs | ReactArgs | StaySilentArgs | HandedArgs

_ENDINGS: dict[str, type[TurnEnding]] = {
    ANSWERED_TOOL_NAME: AnsweredArgs,
    REACT_TOOL_NAME: ReactArgs,
    STAY_SILENT_TOOL_NAME: StaySilentArgs,
    CALL_EXECUTOR_NAME: HandedArgs,
}
#: Which ending decides a turn that makes several; the first of these wins.
_DECIDING_ORDER = (HandedArgs, ReactArgs, StaySilentArgs, AnsweredArgs)


def turn_ending(message: AIMessage, config: RunnableConfig) -> TurnEnding | None:
    """Return how a model message ends the turn; None when it calls work, or calls nothing.

    Only a message whose every call is a turn ending, each valid by its schema and a reaction
    the run's surface accepts, ends the turn: an invalid one goes back to the model as a failed call.
    A hand-off without its acknowledgement does not end it: the user is owed one. It wins over
    every other ending of its step, since its words are the reply; then a reaction or silence does.
    """
    calls: list[ToolCall] = message.tool_calls
    if not calls or any(call["name"] not in _ENDINGS for call in calls):
        return None
    try:
        endings = [_ENDINGS[call["name"]].model_validate(call["args"]) for call in calls]
    except ValidationError:
        return None
    if any(
        isinstance(ending, ReactArgs) and reaction_refusal(ending.emoji, config)
        for ending in endings
    ):
        return None
    return min(endings, key=lambda ending: _DECIDING_ORDER.index(type(ending)))
