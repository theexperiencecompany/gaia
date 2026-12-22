"""What the direct OpenAI client puts on the wire, and the reply it reads back from a Responses stream."""

from __future__ import annotations

from collections.abc import Callable
import json
from unittest.mock import patch

import httpx
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_openai import ChatOpenAI
from pydantic import SecretStr
import pytest

from app.agents.llm.multimodal import extract_text_content
from app.agents.llm.openai_direct import ChatOpenAIDirect
from app.models.conversation_frame_models import MessageBoundaryEvent, ResponseEvent, StreamPayload
from app.models.short_link_models import RecordTarget, ShortLinkTargetType
from app.models.stream_events import MessageBoundaryPayload
from app.patches.openai_reasoning_done_patch import apply as apply_reasoning_done
from app.services.conversation.graph_payloads import GraphStreamState, payloads_for_stream_event
from app.services.links.placeholders import link_placeholder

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


@pytest.mark.parametrize("reasoning", [None, {"effort": "medium"}])
def test_openai_stores_no_request_and_thinking_replays_without_storage(
    reasoning: dict[str, str] | None,
) -> None:
    """Comms and every agent lane: OpenAI keeps nothing, so earlier reasoning travels encrypted."""
    payload = _payload(_client(reasoning))

    assert payload["store"] is False
    assert payload["include"] == ["reasoning.encrypted_content"]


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


def _unstreamed(
    *outputs: tuple[list[dict[str, object]], dict], seen: list[httpx.Request] | None = None
) -> ChatOpenAIDirect:
    completed = _stream(*outputs)[-1]

    def reply(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(200, json=completed["response"])

    return ChatOpenAIDirect(
        model="gpt-5.6-luna",
        reasoning_effort="none",
        api_key=SecretStr("sk-test"),
        http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(reply)),
    )


async def test_an_unstreamed_reply_drops_the_preamble_its_final_answer_replaces() -> None:
    client = _unstreamed(
        _message(0, "commentary", "Let me look."), _message(1, "final_answer", _ACK)
    )

    reply = await client.ainvoke([HumanMessage("I do not see my drafts")])

    assert extract_text_content(reply.content) == _ACK


async def test_an_unstreamed_preamble_beside_a_call_is_kept() -> None:
    reply = await _unstreamed(_message(0, "commentary", _ACK), _call(1)).ainvoke(
        [HumanMessage("I do not see my drafts")]
    )

    assert extract_text_content(reply.content) == _ACK
    assert [call["name"] for call in reply.tool_calls] == ["call_executor"]


async def test_an_unstreamed_empty_final_answer_keeps_the_preamble() -> None:
    reply = await _unstreamed(
        _message(0, "commentary", _ACK), _message(1, "final_answer", "")
    ).ainvoke([HumanMessage("I do not see my drafts")])

    assert extract_text_content(reply.content).strip() == _ACK


async def test_an_unstreamed_call_sends_its_arguments() -> None:
    seen: list[httpx.Request] = []
    client = _unstreamed(_message(0, "final_answer", _ACK), seen=seen)

    await client.ainvoke([HumanMessage("hi")], prompt_cache_key="thread-1")

    assert json.loads(seen[0].content)["prompt_cache_key"] == "thread-1"


def _reasoning(output_index: int) -> tuple[list[dict[str, object]], dict]:
    done = {"id": f"rs_{output_index}", "type": "reasoning", "summary": []}
    added = {"type": "response.output_item.added", "output_index": output_index, "item": done}
    return [
        added,
        {"type": "response.output_item.done", "output_index": output_index, "item": done},
    ], done


async def test_a_thinking_lanes_reasoning_does_not_unhold_a_preamble() -> None:
    streamed, merged = await _read(
        _stream(
            _reasoning(0),
            _message(1, "commentary", "Let me look."),
            _message(2, "final_answer", _ACK),
        )
    )

    assert streamed == _ACK
    assert extract_text_content(merged.content) == _ACK


async def test_a_lone_final_answer_streams_as_it_arrives() -> None:
    streamed, merged = await _read(_stream(_message(0, "final_answer", _ACK)))

    assert streamed == _ACK
    assert extract_text_content(merged.content) == _ACK


def _streaming_client(events: list[dict[str, object]]) -> ChatOpenAIDirect:
    return ChatOpenAIDirect(
        model="gpt-5.6-luna",
        reasoning_effort="none",
        streaming=True,
        api_key=SecretStr("sk-test"),
        http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(_wire(events))),
    )


async def test_every_streamed_chunk_carries_the_id_its_message_ends_with() -> None:
    """Regression: only response.created named the response, so text held by chunk id never met its message."""
    client = _streaming_client(_stream(_message(0, "final_answer", _ACK)))
    chunks = [chunk async for chunk in client.astream([HumanMessage("hi")])]
    merged = chunks[0]
    for chunk in chunks[1:]:
        merged = merged + chunk

    assert {chunk.id for chunk in chunks} == {"resp_1"}
    assert merged.id == merged.response_metadata["id"] == "resp_1"


async def test_a_reply_ending_on_a_link_is_said_before_its_message_closes() -> None:
    placeholder = link_placeholder(
        RecordTarget(type=ShortLinkTargetType.OPENUI_ARTIFACT, id="art_1")
    )
    client = _streaming_client(_stream(_message(0, "final_answer", f"Open {placeholder}")))
    state = GraphStreamState()
    node_run = {"langgraph_checkpoint_ns": "agent:1"}
    payloads: list[StreamPayload] = []
    merged: AIMessageChunk | None = None
    async for chunk in client.astream([HumanMessage("hi")]):
        merged = chunk if merged is None else merged + chunk
        event = ((), "messages", (chunk, node_run))
        payloads += [p async for p in payloads_for_stream_event(event, state, True, None, None)]
    assert merged is not None
    closing = AIMessage(id=merged.id, content=merged.content)
    node_end = ((), "updates", {"agent": {"messages": [closing]}})
    payloads += [p async for p in payloads_for_stream_event(node_end, state, True, None, None)]

    *said, closed = payloads
    assert closed == MessageBoundaryEvent(
        message_boundary=MessageBoundaryPayload(message_id=merged.id or "")
    )
    assert "".join(p.response for p in said if isinstance(p, ResponseEvent)) == (
        f"Open {placeholder}"
    )


async def test_a_held_preamble_still_shows_the_stream_alive() -> None:
    """Regression: a long held preamble streamed nothing, so the stall deadline fired on a live stream."""
    client = _streaming_client(
        _stream(_message(0, "commentary", "Let me look."), _message(1, "final_answer", _ACK))
    )
    before_answer = 0
    ids: set[str | None] = set()
    async for chunk in client.astream([HumanMessage("hi")]):
        ids.add(chunk.id)
        if chunk.text:
            break
        before_answer += 1
    assert ids == {"resp_1"}

    # response.created, then one for each of the commentary's four events while it is held.
    assert before_answer >= 5


async def test_an_unstreamed_replaced_preamble_leaves_the_generation_text_too() -> None:
    client = _unstreamed(
        _message(0, "commentary", "Let me look."), _message(1, "final_answer", _ACK)
    )

    result = await client.agenerate([[HumanMessage("I do not see my drafts")]])

    (generation,) = result.generations[0]
    assert generation.text == _ACK


async def test_a_blank_final_answer_does_not_replace_a_worded_preamble() -> None:
    streamed, merged = await _read(
        _stream(_message(0, "commentary", "Let me look."), _message(1, "final_answer", " \n"))
    )

    assert streamed.strip() == "Let me look."
    assert extract_text_content(merged.content).strip() == "Let me look."


async def test_an_unstreamed_blank_final_answer_does_not_replace_a_worded_preamble() -> None:
    reply = await _unstreamed(
        _message(0, "commentary", "Let me look."), _message(1, "final_answer", " \n")
    ).ainvoke([HumanMessage("hi")])

    assert extract_text_content(reply.content).strip() == "Let me look."


def _reasoning_streamed(output_index: int) -> tuple[list[dict[str, object]], dict]:
    """Build a streamed reasoning item: partial encrypted content when added, whole when done."""
    item = {"id": f"rs_{output_index}", "type": "reasoning", "summary": []}
    done = {**item, "encrypted_content": "whole-reasoning"}
    events: list[dict[str, object]] = [
        {
            "type": "response.output_item.added",
            "output_index": output_index,
            "item": {**item, "encrypted_content": "partial"},
        },
        {"type": "response.output_item.done", "output_index": output_index, "item": done},
    ]
    return events, done


async def test_a_thinking_lane_replays_its_reasoning_as_completed_not_as_first_sent() -> None:
    """Regression: with store off, replay carried the reasoning item's partial encrypted content."""
    apply_reasoning_done()
    _streamed, merged = await _read(_stream(_reasoning_streamed(0), _call(1)))

    (reasoning,) = [
        b for b in merged.content if isinstance(b, dict) and b.get("type") == "reasoning"
    ]
    assert reasoning["encrypted_content"] == "whole-reasoning"
    replay = _client({"effort": "medium"})._get_request_payload(
        [HumanMessage("hi"), AIMessage(content=merged.content, tool_calls=merged.tool_calls)]
    )
    assert "whole-reasoning" in str(replay["input"])
    assert "partial" not in str(replay["input"])


def test_stop_sequences_are_handed_to_the_request_builder() -> None:
    client = _client(None)
    with patch.object(ChatOpenAI, "_get_request_payload", autospec=True, return_value={}) as build:
        client._get_request_payload([HumanMessage("hi")], stop=["END"])

    assert build.call_args.kwargs["stop"] == ["END"]
