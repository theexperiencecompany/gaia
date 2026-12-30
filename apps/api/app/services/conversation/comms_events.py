"""Turn one comms run's raw graph stream events into the events the conversation step consumes.

The visible payloads come from the one graph translator (payloads_for_stream_event); this
module adds what the step needs beside them: when the model node returned, when the silent
summarization call ran, and how the run ended.
"""

from collections.abc import Mapping
from typing import cast

from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError

from app.agents.core.agent_utils import NodeMessagesUpdate
from app.agents.core.comms_ledger import has_open_work
from app.agents.core.held_replies import last_ai_message
from app.agents.core.subagents.call_record import tool_call_failed
from app.agents.llm.multimodal import extract_text_content
from app.agents.tools.comms_turn_tools import (
    AnsweredArgs,
    HandedOffArgs,
    ReactArgs,
    StaySilentArgs,
    turn_ending,
)
from app.constants.general import CALL_EXECUTOR_NAME
from app.models.agent_models import StreamChunkMetadata
from app.models.conversation_frame_models import (
    FollowUpActionsEvent,
    ResponseEvent,
    StreamPayload,
    ToolDataEvent,
)
from app.models.stream_events import MainResponseCompleteFrame
from app.services.conversation.graph_payloads import (
    GraphStreamState,
    flush_held_payloads,
    payloads_for_stream_event,
)
from app.services.conversation.ports import (
    Answered,
    Finished,
    ModelOutput,
    Reacted,
    Replied,
    RunEvent,
    RunOutcome,
    Silent,
    Streamed,
    Summarized,
)
from app.utils.message_breaks import strip_partial_message_break
from app.utils.narrowing import is_str_mapping
from shared.py.conversation_wire import ToolDataEntry

#: The comms graph node that runs the model.
_MODEL_NODE = "agent"
#: The comms graph node that runs tools.
_TOOLS_NODE = "tools"
GraphEvent = tuple[tuple[str, ...], str, object]


def _written_by_model(event: GraphEvent) -> bool:
    """Return whether the event is the comms model's own output rather than a running tool's."""
    namespace, mode, payload = event
    if namespace:
        return False
    if mode == "updates":
        # Only the model node's update streams anything (payloads_for_stream_event reads no other).
        return True
    if mode == "messages":
        # LangGraph's messages mode yields (chunk, metadata) pairs (Type Safety item 12).
        chunk, _metadata = cast(tuple[object, StreamChunkMetadata], payload)
        return not isinstance(chunk, ToolMessage)
    return False


def _marks_answer_complete(payload: object) -> bool:
    """Return whether a custom event is the follow-up pass announcing the main answer is complete."""
    try:
        return MainResponseCompleteFrame.model_validate(payload).main_response_complete
    except ValidationError:
        return False


class CommsEventMapper:
    """The per-run state of the translation: held text, cards shown, and the model's last answer."""

    def __init__(self, user_id: str, config: RunnableConfig) -> None:
        self._user_id = user_id
        self._config = config
        self._graph = GraphStreamState()
        self._summarized = False  # pragma: no mutate — only read as truthiness
        self._answered = False  # pragma: no mutate — only read as truthiness
        self._cards: list[ToolDataEntry] = []
        self._follow_ups: tuple[str, ...] = ()
        self._answer = ""
        self._ack_to_stream = ""
        # pragma: no mutate start — before a model update only isinstance reads it
        self._ending: AnsweredArgs | ReactArgs | StaySilentArgs | HandedOffArgs | None = None
        # pragma: no mutate end
        self._final_reported = False  # pragma: no mutate — only read as truthiness

    @property
    def answer_text(self) -> str:
        """Return the model's current final answer text for parking approval work."""
        return self._answer

    async def map(self, event: GraphEvent) -> list[RunEvent]:
        """Return the step events one graph stream event produces, in the order the step must see them."""
        namespace, mode, payload = event
        top_level = not namespace
        out: list[RunEvent] = []
        if top_level and mode == "messages" and self._is_summary_call(payload):
            self._summarized = True
            out.append(Summarized())
        by_model = _written_by_model(event)
        async for streamed in payloads_for_stream_event(
            event, self._graph, True, None, self._user_id
        ):
            out.append(self._streamed(streamed, by_model=by_model))
        if top_level and mode == "updates":
            out.extend(self._model_output(payload))
            out.extend(self._tools_output(payload))
        if top_level and mode == "custom" and _marks_answer_complete(payload):
            out.extend(self._answer_final())
        return out

    def _emit_pending_ack(self) -> list[RunEvent]:
        if not self._ack_to_stream:
            return []
        ack = self._ack_to_stream
        self._ack_to_stream = ""
        # by_model=False keeps the ack inside the current hand-off segment instead of settling empty first.
        return [self._streamed(ResponseEvent(response=ack), by_model=False)]

    def _tools_output(self, payload: object) -> list[RunEvent]:
        if not is_str_mapping(payload) or _TOOLS_NODE not in payload or not self._ack_to_stream:
            return []
        update = payload[_TOOLS_NODE]
        if not isinstance(update, Mapping):
            return []
        calls = [
            msg
            for msg in NodeMessagesUpdate.model_validate(update).messages
            if isinstance(msg, ToolMessage) and msg.name == CALL_EXECUTOR_NAME
        ]
        if not calls:
            return []
        if any(tool_call_failed(msg) for msg in calls) or has_open_work(self._config):
            self._ack_to_stream = ""
            self._answer = ""
            self._answered = False
            return []
        return self._emit_pending_ack()

    def _answer_final(self) -> list[RunEvent]:
        """Return the held tail and the answer as final: what follows is only follow-up suggestions."""
        if self._final_reported:
            return []
        self._final_reported = True
        owed = flush_held_payloads(self._graph)
        tail = [self._streamed(payload) for payload in owed]
        tail.extend(self._emit_pending_ack())
        return [*tail, Answered(outcome=self._outcome())]

    def finish(self) -> list[RunEvent]:
        """Return the frames still owed once the stream ended, then the run's outcome."""
        owed = flush_held_payloads(self._graph)
        tail = [self._streamed(payload) for payload in owed]
        tail.extend(self._emit_pending_ack())
        return [*tail, Finished(outcome=self._outcome())]

    def _is_summary_call(self, payload: object) -> bool:
        """Return True for the summarization pass: a silent model call before the final answer, not follow-up work after it."""
        if self._summarized or self._answered:
            return False
        # LangGraph's messages mode yields (chunk, metadata) pairs (Type Safety item 12).
        metadata: StreamChunkMetadata
        _chunk, metadata = cast(tuple[object, StreamChunkMetadata], payload)
        return bool(metadata.get("silent"))

    def _streamed(self, payload: StreamPayload, *, by_model: bool = True) -> RunEvent:
        if isinstance(payload, ToolDataEvent):
            self._cards.append(payload.tool_data)
        elif isinstance(payload, FollowUpActionsEvent):
            self._follow_ups = tuple(payload.follow_up_actions)
        return Streamed(payload=payload, by_model=by_model)

    def _model_output(self, payload: object) -> list[RunEvent]:
        if not is_str_mapping(payload) or _MODEL_NODE not in payload:
            return []
        update = payload[_MODEL_NODE]
        if not isinstance(update, Mapping):
            return []
        answer = last_ai_message(NodeMessagesUpdate.model_validate(update).messages)
        if answer is None:
            return []
        self._ending = turn_ending(answer, self._config)
        # A call that ends the turn is the answer: no model call follows it.
        has_tool_calls = bool(answer.tool_calls) and self._ending is None
        if not has_tool_calls:
            text = extract_text_content(answer.content)
            self._ack_to_stream = ""
            if (
                not text.strip()
                and isinstance(self._ending, HandedOffArgs)
                and self._ending.ack.strip()
            ):
                text = self._ending.ack.strip()
                self._ack_to_stream = text
            self._answered = True
            self._answer = text
        else:
            self._answered = False
            self._answer = ""
            self._ack_to_stream = ""
        return [ModelOutput(has_tool_calls=has_tool_calls)]

    def _outcome(self) -> RunOutcome:
        text = strip_partial_message_break(self._answer)
        # Words written beside a turn ending were shown, so they are the reply.
        if text.strip() or self._cards:
            return Replied(
                text=text if text.strip() else "",
                tool_data=tuple(self._cards),
                follow_up_actions=self._follow_ups,
            )
        if isinstance(self._ending, ReactArgs):
            return Reacted(emoji=self._ending.emoji)
        return Silent()
