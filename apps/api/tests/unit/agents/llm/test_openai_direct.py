"""What the direct OpenAI client puts on the wire, and the reply it reads back from a Responses stream."""

from __future__ import annotations

from collections.abc import Callable
import json

import httpx
from langchain_core.messages import AIMessageChunk, HumanMessage
from pydantic import SecretStr

from app.agents.llm.openai_direct import ChatOpenAIDirect
from app.utils.multimodal import extract_text_content

_ACK = "I’m checking Gmail now and preparing whatever is missing, draft-only."


def _client(reasoning: dict[str, str] | None) -> ChatOpenAIDirect:
    return ChatOpenAIDirect(
        model="gpt-6-luna",
        reasoning_effort="none",
        reasoning=reasoning,
        temperature=0.1,
        max_completion_tokens=16_000,
        api_key=SecretStr("sk-test"),
    )


def _payload(client: ChatOpenAIDirect) -> dict[str, object]:
    return dict(client._get_request_payload([HumanMessage("hi")]))


def test_a_comms_request_goes_to_responses_with_its_chat_settings() -> None:
    payload = _payload(_client(None))

    assert "input" in payload
    assert (payload["reasoning"], payload["temperature"]) == ({"effort": "none"}, 0.1)
    assert payload["max_output_tokens"] == 16_000


def test_a_reasoning_request_goes_to_responses_without_the_chat_settings() -> None:
    payload = _payload(_client({"effort": "medium"}))

    assert "input" in payload
    assert payload["reasoning"] == {"effort": "medium"}
    assert payload["max_output_tokens"] == 64_000
    assert "temperature" not in payload
    assert "reasoning_effort" not in payload


def test_call_arguments_reach_the_request() -> None:
    payload = _client(None)._get_request_payload([HumanMessage("hi")], prompt_cache_key="thread-1")

    assert payload["prompt_cache_key"] == "thread-1"


def test_a_reasoning_client_with_no_chat_settings_still_builds_its_request() -> None:
    client = ChatOpenAIDirect(
        model="gpt-6-luna", reasoning={"effort": "medium"}, api_key=SecretStr("sk-test")
    )

    payload = _payload(client)

    assert payload["reasoning"] == {"effort": "medium"}
    assert payload["max_output_tokens"] == 64_000


# A Responses stream in the shape gpt-5.6-luna sent it (prod replay, 2026-12-03): one
# message per phase, each opened, streamed as deltas and closed, then the response.
_RESPONSE = {"id": "resp_1", "object": "response", "created_at": 1, "model": "gpt-5.6-luna"}


def _sse(event: dict[str, object]) -> bytes:
    return f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()


def _message(output_index: int, phase: str, text: str) -> tuple[list[dict[str, object]], dict]:
    item_id = f"msg_{output_index}"
    done = {
        "id": item_id,
        "type": "message",
        "role": "assistant",
        "status": "completed",
        "phase": phase,
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }
    where = {"item_id": item_id, "output_index": output_index, "content_index": 0}
    events: list[dict[str, object]] = [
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
    return events, done


def _call(output_index: int) -> tuple[list[dict[str, object]], dict]:
    done = {
        "id": f"fc_{output_index}",
        "type": "function_call",
        "status": "completed",
        "call_id": "call_1",
        "name": "call_executor",
        "arguments": '{"task": "check Gmail"}',
    }
    events: list[dict[str, object]] = [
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
    return events, done


def _stream(*outputs: tuple[list[dict[str, object]], dict]) -> list[dict[str, object]]:
    events: list[dict[str, object]] = [
        {
            "type": "response.created",
            "response": {**_RESPONSE, "status": "in_progress", "output": []},
        }
    ]
    for item_events, _done in outputs:
        events.extend(item_events)
    usage = {
        "input_tokens": 10,
        "output_tokens": 20,
        "total_tokens": 30,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens_details": {"reasoning_tokens": 0},
    }
    final = {**_RESPONSE, "status": "completed", "output": [d for _e, d in outputs], "usage": usage}
    events.append({"type": "response.completed", "response": final})
    return [{**event, "sequence_number": n} for n, event in enumerate(events)]


def _wire(events: list[dict[str, object]]) -> Callable[[httpx.Request], httpx.Response]:
    def reply(_request: httpx.Request) -> httpx.Response:
        body = b"".join(_sse(event) for event in events)
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    return reply


async def _read(events: list[dict[str, object]]) -> tuple[str, AIMessageChunk]:
    """Return the text a caller streamed and the message the chunks merge into."""
    client = ChatOpenAIDirect(
        model="gpt-5.6-luna",
        reasoning_effort="none",
        streaming=True,
        api_key=SecretStr("sk-test"),
        http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(_wire(events))),
    )
    streamed = ""
    merged: AIMessageChunk | None = None
    async for chunk in client.astream([HumanMessage("I do not see my drafts")]):
        streamed += chunk.text
        merged = chunk if merged is None else merged + chunk
    assert merged is not None
    return streamed, merged


async def test_a_preamble_the_final_answer_repeats_is_said_once_4def02d6() -> None:
    streamed, merged = await _read(
        _stream(_message(0, "commentary", _ACK), _message(1, "final_answer", _ACK))
    )

    assert streamed == _ACK
    assert extract_text_content(merged.content) == _ACK


async def test_a_final_answer_replaces_a_preamble_that_differs() -> None:
    streamed, merged = await _read(
        _stream(_message(0, "commentary", "Let me look."), _message(1, "final_answer", _ACK))
    )

    assert streamed == _ACK
    assert extract_text_content(merged.content) == _ACK


async def test_a_preamble_beside_a_call_is_said() -> None:
    streamed, merged = await _read(_stream(_message(0, "commentary", _ACK), _call(1)))

    assert streamed == _ACK
    assert extract_text_content(merged.content) == _ACK
    assert [call["name"] for call in merged.tool_calls] == ["call_executor"]


async def test_an_empty_final_answer_leaves_the_preamble_as_the_reply() -> None:
    streamed, merged = await _read(
        _stream(_message(0, "commentary", _ACK), _message(1, "final_answer", ""))
    )

    assert streamed == _ACK
    assert extract_text_content(merged.content).strip() == _ACK


async def test_an_unstreamed_reply_drops_the_preamble_its_final_answer_replaces() -> None:
    completed = _stream(_message(0, "commentary", _ACK), _message(1, "final_answer", _ACK))[-1]
    client = ChatOpenAIDirect(
        model="gpt-5.6-luna",
        reasoning_effort="none",
        api_key=SecretStr("sk-test"),
        http_async_client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(200, json=completed["response"])
            )
        ),
    )

    reply = await client.ainvoke([HumanMessage("I do not see my drafts")])

    assert extract_text_content(reply.content) == _ACK


async def test_a_lone_final_answer_streams_as_it_arrives() -> None:
    streamed, merged = await _read(_stream(_message(0, "final_answer", _ACK)))

    assert streamed == _ACK
    assert extract_text_content(merged.content) == _ACK
