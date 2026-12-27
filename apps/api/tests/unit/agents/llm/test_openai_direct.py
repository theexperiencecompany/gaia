"""What the direct OpenAI client puts on the wire, and the reply it reads back from a Responses stream."""

from __future__ import annotations

from collections.abc import Callable
import json
from typing import Any, cast
from unittest.mock import patch

import httpx
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_openai import ChatOpenAI
from pydantic import SecretStr
import pytest

from app.agents.context.slots import APP_GUIDE_MARKER
from app.agents.llm.multimodal import extract_text_content
from app.agents.llm.openai_direct import ChatOpenAIDirect
from app.models.conversation_frame_models import MessageBoundaryEvent, ResponseEvent, StreamPayload
from app.models.short_link_models import RecordTarget, ShortLinkTargetType
from app.models.stream_events import MessageBoundaryPayload
from app.patches.openai_reasoning_done_patch import apply as apply_reasoning_done
from app.services.conversation.graph_payloads import GraphStreamState, payloads_for_stream_event
from app.services.links.placeholders import link_placeholder
from tests._harness.openai_responses import (
    Event,
    OutputItem,
    call_item,
    message_item,
    sse,
    stream_events,
)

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
    assert payload["max_output_tokens"] == 24_000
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
    assert payload["max_output_tokens"] == 24_000


_BREAKPOINT = {"mode": "explicit", "ttl": "12h"}


def _tool(name: str) -> dict[str, object]:
    function = {"name": name, "description": f"{name} it", "parameters": {"type": "object"}}
    return {"type": "function", "function": function}


def _thread() -> list[BaseMessage]:
    """Build a thread whose tool "late" was loaded by the call that call_1 answers."""
    call = {"name": "retrieve_tools", "args": {}, "id": "call_1"}
    return [
        SystemMessage("static rules", id="static"),
        SystemMessage("about Ada", id="context"),
        HumanMessage("go", id="ask"),
        AIMessage("", tool_calls=[call], id="ai"),
        ToolMessage("loaded late", tool_call_id="call_1", id="result"),
        HumanMessage("and then?", id="next"),
    ]


def _offered(payload: dict[str, object]) -> list[object]:
    return [tool["name"] for tool in cast("list[dict[str, object]]", payload["tools"])]


def _request(
    model: str = "gpt-6-luna", base_url: str | None = None, **bound: Any
) -> dict[str, Any]:
    client = ChatOpenAIDirect(
        model=model,
        reasoning={"effort": "medium"},
        api_key=SecretStr("sk-test"),
        base_url=base_url,
    )
    tools = [_tool("fixed"), _tool("late")]
    return dict(client._get_request_payload(_thread(), tools=tools, **bound))


@pytest.mark.parametrize("model", ["gpt-5.6-luna", "gpt-6-luna", "gpt-6.2-sol", "gpt-7"])
def test_the_static_prompt_ends_the_prefix_every_user_shares(model: str) -> None:
    items = _request(model)["input"]

    assert items[0]["role"] == "system"
    assert items[0]["content"] == [
        {"type": "input_text", "text": "static rules", "prompt_cache_breakpoint": _BREAKPOINT}
    ]
    assert "prompt_cache_breakpoint" not in json.dumps(items[1:])


@pytest.mark.parametrize(
    ("model", "base_url"),
    [
        ("gpt-5.5", None),
        ("gpt-5.4-mini", None),
        ("gpt-4.1-mini", None),
        ("gpt-4o", None),
        ("o5-mini", None),
        ("gpt-6-luna", "https://gateway.example/v1"),
    ],
)
def test_a_model_or_endpoint_without_breakpoints_is_never_sent_one(
    model: str, base_url: str | None
) -> None:
    """OpenAI answers the field on gpt-5.5 and older with a 400, which would fail every call."""
    assert _request(model, base_url)["input"][0]["content"] == "static rules"


def _guide(app: str) -> SystemMessage:
    return SystemMessage(f"{app} guide", additional_kwargs={APP_GUIDE_MARKER: app})


@pytest.mark.parametrize(
    ("apps", "expected_indices"),
    [(["a"], [0, 1]), (["a", "b"], [0, 2]), (["a", "b", "c"], [0, 3])],
)
def test_each_app_guide_ends_a_prefix_up_to_the_writes_openai_takes(
    apps: list[str], expected_indices: list[int]
) -> None:
    """Marks STATIC (12h) and the last APP_GUIDE (30m) so 2+ guides never consume extra breakpoints."""
    static, *rest = _thread()

    payload = _client(None)._get_request_payload([static, *map(_guide, apps), *rest])
    items = cast("list[dict[str, Any]]", payload["input"])

    marked = [i for i, item in enumerate(items) if "prompt_cache_breakpoint" in json.dumps(item)]
    assert marked == expected_indices
    assert items[0]["content"][0]["prompt_cache_breakpoint"] == _BREAKPOINT
    assert items[expected_indices[-1]]["content"] == [
        {
            "type": "input_text",
            "text": f"{apps[-1]} guide",
            "prompt_cache_breakpoint": {"mode": "explicit"},
        }
    ]


def test_two_app_guides_still_mark_dynamic_stable_breakpoint() -> None:
    """Regression: 2+ APP_GUIDEs previously stole DYNAMIC_STABLE's cache breakpoint."""
    static, *rest = _thread()
    dynamic = SystemMessage("user prefs", additional_kwargs={"dynamic_context": True})

    payload = _client(None)._get_request_payload([static, _guide("a"), _guide("b"), dynamic, *rest])
    items = cast("list[dict[str, Any]]", payload["input"])

    marked = [i for i, item in enumerate(items) if "prompt_cache_breakpoint" in json.dumps(item)]
    assert marked == [0, 2, 3]
    assert items[0]["content"][0]["prompt_cache_breakpoint"] == _BREAKPOINT
    assert items[2]["content"][0]["prompt_cache_breakpoint"] == {"mode": "explicit"}
    assert items[3]["content"][0]["prompt_cache_breakpoint"] == {"mode": "explicit"}


def test_a_request_that_opens_on_no_static_prompt_marks_nothing() -> None:
    client = _client(None)

    for messages in ([HumanMessage("hi")], [SystemMessage(""), HumanMessage("hi")]):
        assert "prompt_cache_breakpoint" not in json.dumps(client._get_request_payload(messages))


def test_a_tool_loaded_mid_run_is_sent_where_it_was_loaded_not_in_the_tools_list() -> None:
    payload = _request(tool_placements={"late": "result"})

    assert _offered(payload) == ["fixed"]
    at = [item.get("type") for item in payload["input"]].index("additional_tools")
    assert payload["input"][at - 1]["type"] == "function_call"
    assert payload["input"][at] == {
        "type": "additional_tools",
        "role": "developer",
        "tools": [{"type": "function", **cast("dict[str, Any]", _tool("late")["function"])}],
    }
    assert payload["input"][at + 1]["type"] == "function_call_output"
    assert payload["input"][at + 2]["content"] == "and then?"
    assert payload["input"][-1].get("type") != "additional_tools"
    assert "tool_placements" not in payload


def test_a_placed_tool_leaves_every_other_item_as_it_was() -> None:
    placed = [
        item
        for item in _request(tool_placements={"late": "result"})["input"]
        if item.get("type") != "additional_tools"
    ]

    assert placed == _request()["input"]


def test_tools_loaded_at_one_message_arrive_together_in_loading_order() -> None:
    client = _client({"effort": "medium"})
    tools = [_tool(name) for name in ("fixed", "a", "b", "c")]

    payload = client._get_request_payload(
        _thread(), tools=tools, tool_placements={"b": "result", "a": "result", "c": "ask"}
    )

    loaded = [
        [tool["name"] for tool in cast("list[dict[str, object]]", item["tools"])]
        for item in cast("list[dict[str, object]]", payload["input"])
        if item.get("type") == "additional_tools"
    ]
    assert loaded == [["c"], ["b", "a"]]


@pytest.mark.parametrize("placements", [{"late": "folded-away"}, {"unknown": "result"}, {}])
def test_a_tool_with_no_place_left_stays_in_the_tools_list(placements: dict[str, str]) -> None:
    payload = _request(tool_placements=placements)

    assert _offered(payload) == ["fixed", "late"]
    assert "additional_tools" not in json.dumps(payload["input"])


def _wire(events: list[Event]) -> Callable[[httpx.Request], httpx.Response]:
    def reply(_request: httpx.Request) -> httpx.Response:
        body = b"".join(sse(event) for event in events)
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    return reply


async def _read(events: list[Event]) -> tuple[str, AIMessageChunk]:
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
        stream_events(message_item(0, "commentary", _ACK), message_item(1, "final_answer", _ACK))
    )

    assert streamed == _ACK
    assert extract_text_content(merged.content) == _ACK


async def test_a_final_answer_replaces_a_preamble_that_differs() -> None:
    streamed, merged = await _read(
        stream_events(
            message_item(0, "commentary", "Let me look."), message_item(1, "final_answer", _ACK)
        )
    )

    assert streamed == _ACK
    assert extract_text_content(merged.content) == _ACK


async def test_a_preamble_beside_a_call_is_said() -> None:
    streamed, merged = await _read(stream_events(message_item(0, "commentary", _ACK), call_item(1)))

    assert streamed == _ACK
    assert extract_text_content(merged.content) == _ACK
    assert [call["name"] for call in merged.tool_calls] == ["call_executor"]


async def test_an_empty_final_answer_leaves_the_preamble_as_the_reply() -> None:
    streamed, merged = await _read(
        stream_events(message_item(0, "commentary", _ACK), message_item(1, "final_answer", ""))
    )

    assert streamed == _ACK
    assert extract_text_content(merged.content).strip() == _ACK


def _unstreamed(*outputs: OutputItem, seen: list[httpx.Request] | None = None) -> ChatOpenAIDirect:
    completed = stream_events(*outputs)[-1]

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
        message_item(0, "commentary", "Let me look."), message_item(1, "final_answer", _ACK)
    )

    reply = await client.ainvoke([HumanMessage("I do not see my drafts")])

    assert extract_text_content(reply.content) == _ACK


async def test_an_unstreamed_preamble_beside_a_call_is_kept() -> None:
    reply = await _unstreamed(message_item(0, "commentary", _ACK), call_item(1)).ainvoke(
        [HumanMessage("I do not see my drafts")]
    )

    assert extract_text_content(reply.content) == _ACK
    assert [call["name"] for call in reply.tool_calls] == ["call_executor"]


async def test_an_unstreamed_empty_final_answer_keeps_the_preamble() -> None:
    reply = await _unstreamed(
        message_item(0, "commentary", _ACK), message_item(1, "final_answer", "")
    ).ainvoke([HumanMessage("I do not see my drafts")])

    assert extract_text_content(reply.content).strip() == _ACK


async def test_an_unstreamed_call_sends_its_arguments() -> None:
    seen: list[httpx.Request] = []
    client = _unstreamed(message_item(0, "final_answer", _ACK), seen=seen)

    await client.ainvoke([HumanMessage("hi")], prompt_cache_key="thread-1")

    assert json.loads(seen[0].content)["prompt_cache_key"] == "thread-1"


def _reasoning(output_index: int) -> OutputItem:
    done: dict[str, object] = {"id": f"rs_{output_index}", "type": "reasoning", "summary": []}
    added: Event = {
        "type": "response.output_item.added",
        "output_index": output_index,
        "item": done,
    }
    closed: Event = {
        "type": "response.output_item.done",
        "output_index": output_index,
        "item": done,
    }
    return OutputItem([added, closed], done)


async def test_a_thinking_lanes_reasoning_does_not_unhold_a_preamble() -> None:
    streamed, merged = await _read(
        stream_events(
            _reasoning(0),
            message_item(1, "commentary", "Let me look."),
            message_item(2, "final_answer", _ACK),
        )
    )

    assert streamed == _ACK
    assert extract_text_content(merged.content) == _ACK


async def test_a_lone_final_answer_streams_as_it_arrives() -> None:
    streamed, merged = await _read(stream_events(message_item(0, "final_answer", _ACK)))

    assert streamed == _ACK
    assert extract_text_content(merged.content) == _ACK


def _streaming_client(events: list[Event]) -> ChatOpenAIDirect:
    return ChatOpenAIDirect(
        model="gpt-5.6-luna",
        reasoning_effort="none",
        streaming=True,
        api_key=SecretStr("sk-test"),
        http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(_wire(events))),
    )


async def test_every_streamed_chunk_carries_the_id_its_message_ends_with() -> None:
    """Regression: only response.created named the response, so text held by chunk id never met its message."""
    client = _streaming_client(stream_events(message_item(0, "final_answer", _ACK)))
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
    client = _streaming_client(
        stream_events(message_item(0, "final_answer", f"Open {placeholder}"))
    )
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
        stream_events(
            message_item(0, "commentary", "Let me look."), message_item(1, "final_answer", _ACK)
        )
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
        message_item(0, "commentary", "Let me look."), message_item(1, "final_answer", _ACK)
    )

    result = await client.agenerate([[HumanMessage("I do not see my drafts")]])

    (generation,) = result.generations[0]
    assert generation.text == _ACK


async def test_a_blank_final_answer_does_not_replace_a_worded_preamble() -> None:
    streamed, merged = await _read(
        stream_events(
            message_item(0, "commentary", "Let me look."), message_item(1, "final_answer", " \n")
        )
    )

    assert streamed.strip() == "Let me look."
    assert extract_text_content(merged.content).strip() == "Let me look."


async def test_an_unstreamed_blank_final_answer_does_not_replace_a_worded_preamble() -> None:
    reply = await _unstreamed(
        message_item(0, "commentary", "Let me look."), message_item(1, "final_answer", " \n")
    ).ainvoke([HumanMessage("hi")])

    assert extract_text_content(reply.content).strip() == "Let me look."


def _reasoning_streamed(output_index: int) -> OutputItem:
    """Build a streamed reasoning item: partial encrypted content when added, whole when done."""
    item: dict[str, object] = {"id": f"rs_{output_index}", "type": "reasoning", "summary": []}
    done = {**item, "encrypted_content": "whole-reasoning"}
    events: list[Event] = [
        {
            "type": "response.output_item.added",
            "output_index": output_index,
            "item": {**item, "encrypted_content": "partial"},
        },
        {"type": "response.output_item.done", "output_index": output_index, "item": done},
    ]
    return OutputItem(events, done)


async def test_a_thinking_lane_replays_its_reasoning_as_completed_not_as_first_sent() -> None:
    """Regression: with store off, replay carried the reasoning item's partial encrypted content."""
    apply_reasoning_done()
    _streamed, merged = await _read(stream_events(_reasoning_streamed(0), call_item(1)))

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
    with patch.object(
        ChatOpenAI, "_get_request_payload", autospec=True, return_value={"input": []}
    ) as build:
        client._get_request_payload([HumanMessage("hi")], stop=["END"])

    assert build.call_args.kwargs["stop"] == ["END"]


def test_optional_nullable_tool_params_preserve_null_branch_and_default() -> None:
    """Guardrail: stripping anyOf-null or default:null causes OpenAI Responses models to pass '' for optional fields."""
    tool: dict[str, Any] = {
        "type": "function",
        "function": {
            "name": "sample",
            "description": "Sample tool.",
            "parameters": {
                "type": "object",
                "required": ["req"],
                "properties": {
                    "req": {"type": "string", "description": "Req."},
                    "opt": {
                        "anyOf": [{"type": "string"}, {"type": "null"}],
                        "default": None,
                        "description": "Opt.",
                    },
                },
            },
        },
    }
    payload = _client(None)._get_request_payload([HumanMessage("hi")], tools=[tool])
    tools_by_name = {t["name"]: t for t in cast("list[dict[str, Any]]", payload["tools"])}
    opt = tools_by_name["sample"]["parameters"]["properties"]["opt"]
    assert opt == {
        "anyOf": [{"type": "string"}, {"type": "null"}],
        "default": None,
        "description": "Opt.",
    }


def test_opening_tools_placed_before_app_guide_keep_both_opening_breakpoints() -> None:
    """Opening app tools sit before APP_GUIDE so every user shares both from the 30m cache."""
    from app.agents.context.slots import DYNAMIC_CONTEXT_MARKER

    messages = [
        SystemMessage("static rules", id="s0"),
        SystemMessage("todos app guide", id="g1", additional_kwargs={APP_GUIDE_MARKER: "todos"}),
        SystemMessage("user Ada", id="d1", additional_kwargs={DYNAMIC_CONTEXT_MARKER: True}),
        HumanMessage("list todos", id="h1"),
    ]
    client = ChatOpenAIDirect(
        model="gpt-6-luna", reasoning={"effort": "low"}, api_key=SecretStr("sk-test")
    )
    payload = client._get_request_payload(
        messages,
        tools=[_tool("fixed"), _tool("z_todo"), _tool("a_todo")],
        tool_placements={"z_todo": "g1", "a_todo": "g1"},
    )
    items = cast("list[dict[str, Any]]", payload["input"])
    assert items[0]["content"][0]["prompt_cache_breakpoint"] == _BREAKPOINT
    assert items[1]["type"] == "additional_tools"
    assert [t["name"] for t in items[1]["tools"]] == ["a_todo", "z_todo"]
    assert items[2]["content"][0]["text"] == "todos app guide"
    assert items[2]["content"][0]["prompt_cache_breakpoint"] == {"mode": "explicit"}
    assert items[3]["content"][0]["text"] == "user Ada"
    assert items[3]["content"][0]["prompt_cache_breakpoint"] == {"mode": "explicit"}
    assert _offered(cast("dict[str, object]", payload)) == ["fixed"]
