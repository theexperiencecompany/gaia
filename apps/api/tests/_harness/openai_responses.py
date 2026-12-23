"""OpenAI's Responses API as the direct client meets it: scripted replies back, every request body kept.

The requests are what the prompt cache matches on, so a test about the cache reads
the recorded bodies: the real client built them, only the network is replaced.
"""

from collections.abc import Mapping, Sequence
import json
from typing import Any, NamedTuple, cast

import httpx
from langchain_core.language_models import LanguageModelLike
from pydantic import SecretStr

from app.agents.llm.openai_direct import ChatOpenAIDirect
from app.constants.llm import AGENT_REASONING, DEFAULT_MAX_TOKENS, OPENAI_AGENT_MODEL_NAME

Event = dict[str, object]
#: One scripted reply: its text, or the (name, args) calls it makes.
Turn = str | Sequence[tuple[str, Mapping[str, object]]]


class OutputItem(NamedTuple):
    """One item of a response: the events that stream it, and the item as the response ends with it."""

    events: list[Event]
    done: dict[str, object]


# A Responses stream in the shape gpt-5.6-luna sent it (prod replay, 2026-12-03): one
# message per phase, each opened, streamed as deltas and closed, then the response.
RESPONSE: dict[str, object] = {
    "id": "resp_1",
    "object": "response",
    "created_at": 1,
    "model": "gpt-5.6-luna",
}


def sse(event: Event) -> bytes:
    return f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()


def message_item(output_index: int, phase: str, text: str) -> OutputItem:
    item_id = f"msg_{output_index}"
    done: dict[str, object] = {
        "id": item_id,
        "type": "message",
        "role": "assistant",
        "status": "completed",
        "phase": phase,
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }
    where = {"item_id": item_id, "output_index": output_index, "content_index": 0}
    events: list[Event] = [
        {
            "type": "response.output_item.added",
            "output_index": output_index,
            "item": {**done, "status": "in_progress", "content": []},
        },
        *[
            {"type": "response.output_text.delta", "delta": delta, "logprobs": [], **where}
            for delta in (text[:4], text[4:])
            if delta
        ],
        {"type": "response.output_text.done", "text": text, "logprobs": [], **where},
        {"type": "response.output_item.done", "output_index": output_index, "item": done},
    ]
    return OutputItem(events, done)


def call_item(
    output_index: int,
    name: str = "call_executor",
    args: Mapping[str, object] | None = None,
    call_id: str = "call_1",
) -> OutputItem:
    done: dict[str, object] = {
        "id": f"fc_{output_index}",
        "type": "function_call",
        "status": "completed",
        "call_id": call_id,
        "name": name,
        "arguments": json.dumps({"task": "check Gmail"} if args is None else args),
    }
    events: list[Event] = [
        {
            "type": "response.output_item.added",
            "output_index": output_index,
            "item": {**done, "status": "in_progress", "arguments": ""},
        },
        {
            "type": "response.function_call_arguments.delta",
            "item_id": done["id"],
            "output_index": output_index,
            "delta": done["arguments"],
        },
        {"type": "response.output_item.done", "output_index": output_index, "item": done},
    ]
    return OutputItem(events, done)


def stream_events(*outputs: OutputItem) -> list[Event]:
    """Return the whole stream of a response made of outputs, closing with its usage."""
    events: list[Event] = [
        {
            "type": "response.created",
            "response": {**RESPONSE, "status": "in_progress", "output": []},
        }
    ]
    for item in outputs:
        events.extend(item.events)
    usage = {
        "input_tokens": 10,
        "output_tokens": 20,
        "total_tokens": 30,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens_details": {"reasoning_tokens": 0},
    }
    final = {
        **RESPONSE,
        "status": "completed",
        "output": [item.done for item in outputs],
        "usage": usage,
    }
    events.append({"type": "response.completed", "response": final})
    return [{**event, "sequence_number": n} for n, event in enumerate(events)]


class RecordedResponsesApi:
    """Answers each request with the next scripted turn, and keeps the body that asked for it.

    Past the script the last turn repeats, so a run that asks once too often is seen in
    bodies, not as a crash.
    """

    def __init__(self, script: Sequence[Turn]) -> None:
        self._script = list(script)
        self.bodies: list[dict[str, Any]] = []

    def _reply(self, request: httpx.Request) -> httpx.Response:
        place = len(self.bodies)
        self.bodies.append(cast("dict[str, Any]", json.loads(request.content)))
        turn = self._script[min(place, len(self._script) - 1)]
        if isinstance(turn, str):
            items = [message_item(0, "final_answer", turn)]
        else:
            items = [
                call_item(index, name, args, call_id=f"call_{place}_{index}")
                for index, (name, args) in enumerate(turn)
            ]
        events = stream_events(*items)
        for event in events:
            if isinstance(response := event.get("response"), dict):
                event["response"] = {**response, "id": f"resp_{place}"}
        return httpx.Response(
            200,
            content=b"".join(sse(event) for event in events),
            headers={"content-type": "text/event-stream"},
        )

    def model(self, name: str = OPENAI_AGENT_MODEL_NAME) -> LanguageModelLike:
        """Return the direct client as the agent lanes run it, wired to this API."""
        llm = ChatOpenAIDirect(
            model=name,
            reasoning=dict(AGENT_REASONING),
            streaming=True,
            stream_usage=True,
            max_retries=0,
            api_key=SecretStr("sk-test"),
            http_client=httpx.Client(transport=httpx.MockTransport(self._reply)),
            http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(self._reply)),
        )
        llm.profile = {"max_input_tokens": DEFAULT_MAX_TOKENS}
        return llm
