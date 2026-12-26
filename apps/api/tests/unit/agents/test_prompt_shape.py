"""What a request was made of: the split of its input, and digests that say what changed since the last one."""

from datetime import date

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
import pytest

from app.agents.llm.prompt_shape import PromptShape


def _shape(messages: list[AnyMessage], tools: object = None) -> PromptShape:
    return PromptShape.of(messages, tools, model="m", cache_key="k")


def _call(name: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": {}, "id": "c1"}])


PROMPT = SystemMessage("s" * 400)
ASKED = HumanMessage("h" * 100)


def test_the_input_is_shared_out_by_the_size_of_each_part() -> None:
    shape = _shape([PROMPT, ASKED, AIMessage("a" * 100), HumanMessage("n" * 200)], tools="t" * 198)

    split = shape.split(1000)

    # 200 characters of schemas, 400 of prompt, 200 of history and 200 of new content.
    assert (split.tool_schema_tokens, split.static_prompt_tokens, split.new_content_tokens) == (
        200,
        400,
        200,
    )


def test_tool_results_the_model_has_not_seen_are_new_and_the_call_that_asked_is_history() -> None:
    shape = _shape([PROMPT, ASKED, _call("read"), ToolMessage("r" * 300, tool_call_id="c1")])

    assert shape.new_chars == 300
    assert shape.history_chars > 100


def test_a_first_request_has_no_history() -> None:
    shape = _shape([PROMPT, ASKED])

    assert (shape.static_chars, shape.history_chars, shape.new_chars) == (400, 0, 100)


def test_a_system_note_inside_the_thread_is_not_the_standing_prompt() -> None:
    shape = _shape([PROMPT, ASKED, SystemMessage("recalled" * 10)])

    assert shape.static_chars == 400
    assert shape.new_chars == 180


def test_an_image_and_ciphertext_are_not_measured_by_their_encoding() -> None:
    """A screenshot is megabytes of base64 and about a thousand tokens."""
    seen = _shape(
        [
            HumanMessage(
                [{"type": "image_url", "image_url": {"url": "data:" + "x" * 2_000_000}}],
            ),
            AIMessage([{"type": "reasoning", "id": "r1", "encrypted_content": "z" * 50_000}]),
        ]
    )

    assert seen.history_chars < 5_000


def test_an_empty_request_splits_into_nothing() -> None:
    split = _shape([]).split(1000)

    assert (split.tool_schema_tokens, split.static_prompt_tokens, split.new_content_tokens) == (
        0,
        0,
        0,
    )


def test_a_grown_thread_still_opens_with_the_request_before_it() -> None:
    first = _shape([PROMPT, ASKED])
    second = _shape([PROMPT, ASKED, _call("read"), ToolMessage("r", tool_call_id="c1")])

    assert second.prefix_digest(2) == first.prefix_digest(2)


def test_an_edited_message_changes_the_prefix() -> None:
    first = _shape([PROMPT, ASKED])
    folded = _shape([PROMPT, HumanMessage("a summary"), AIMessage("ok")])

    assert folded.prefix_digest(2) != first.prefix_digest(2)


def test_one_added_tool_changes_the_tools_digest_alone() -> None:
    one = _shape([PROMPT, ASKED], tools=[{"name": "read"}])
    two = _shape([PROMPT, ASKED], tools=[{"name": "read"}, {"name": "write"}])

    assert one.tools_digest != two.tools_digest
    assert one.message_digests == two.message_digests


def _tool(name: str) -> dict[str, object]:
    return {"type": "function", "function": {"name": name, "parameters": {}}}


@pytest.mark.parametrize(
    ("placed_after", "opens_alike"),
    [("asked", True), ("folded-away", False)],
    ids=["sent-where-it-was-loaded", "its-message-is-gone"],
)
def test_a_tool_sent_where_a_run_loaded_it_leaves_the_opening_tools_as_they_were(
    placed_after: str, opens_alike: bool
) -> None:
    """It costs no cache, so a later miss must not be put down to the tools having changed."""
    messages: list[AnyMessage] = [PROMPT, HumanMessage("h", id="asked")]
    before = _shape(messages, tools=[_tool("read")])

    loaded = PromptShape.of(
        messages,
        [_tool("read"), _tool("write")],
        model="m",
        cache_key="k",
        tool_placements={"write": placed_after},
    )

    assert (loaded.tools_digest == before.tools_digest) is opens_alike
    assert loaded.tools_chars > before.tools_chars


def test_a_shape_holds_no_text() -> None:
    shape = _shape([SystemMessage("secret plan"), HumanMessage("my address")], tools="tool text")

    assert "secret" not in repr(shape)
    assert "address" not in repr(shape)
    assert "tool text" not in repr(shape)


def _sizes(*messages: AnyMessage) -> int:
    """Return how many characters the messages measure, as new content or as history."""
    shape = _shape(list(messages))
    return shape.static_chars + shape.history_chars + shape.new_chars


def test_content_blocks_measure_what_they_say_and_not_how_they_are_labelled() -> None:
    blocks = HumanMessage(["ab", {"type": "text", "text": "cdefg", "id": "a-long-block-id"}])

    assert _sizes(blocks) == 7


def test_a_nested_part_of_a_block_measures_as_the_json_it_is_sent_as() -> None:
    assert _sizes(HumanMessage([{"type": "custom", "input": {"a": 1}}])) == len('{"a": 1}')


def test_an_image_measures_as_a_thousand_tokens_beside_its_caption() -> None:
    shown = HumanMessage(["ab", {"type": "input_image", "image_url": "data:" + "x" * 9_000}])

    assert _sizes(shown) == 4_002


def test_text_in_any_script_measures_by_its_letters() -> None:
    """Escaped, one Hindi letter would count as six."""
    called = AIMessage("", tool_calls=[{"name": "say", "args": {"q": "\u0928\u092e"}, "id": "c"}])
    ascii_call = AIMessage("", tool_calls=[{"name": "say", "args": {"q": "ab"}, "id": "c"}])

    assert _sizes(called) == _sizes(ascii_call)


def test_a_call_with_an_argument_json_cannot_hold_is_still_measured() -> None:
    """Measuring runs on a call already paid for: it must never be what fails."""
    called = AIMessage(
        "", tool_calls=[{"name": "book", "args": {"on": date(2026, 12, 23)}, "id": "c"}]
    )

    assert _sizes(called) > 0


def test_a_call_a_reply_lists_in_its_content_is_not_measured_twice() -> None:
    call = {"name": "read", "args": {"path": "a.txt"}, "id": "c1"}
    listed = {"type": "function_call", "name": "read", "arguments": '{"path": "a.txt"}'}
    text = {"type": "text", "text": "Reading"}

    content_only = _sizes(AIMessage([text, listed]))

    assert _sizes(AIMessage([text, listed], tool_calls=[call])) == content_only
    assert _sizes(AIMessage([text], tool_calls=[call])) > _sizes(AIMessage([text]))
    assert _sizes(AIMessage(["Reading"], tool_calls=[call])) > _sizes(AIMessage(["Reading"]))


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (HumanMessage("a"), HumanMessage("b")),
        (
            HumanMessage([{"type": "text", "text": "a"}]),
            HumanMessage([{"type": "text", "text": "b"}]),
        ),
        (HumanMessage("a"), SystemMessage("a")),
        (ToolMessage("a", tool_call_id="c1"), ToolMessage("a", tool_call_id="c2")),
        (_call("read"), _call("write")),
        (HumanMessage("a"), AIMessage("a")),
    ],
    ids=["text", "block", "kind", "answered-call", "called-tool", "speaker"],
)
def test_any_change_to_a_message_changes_its_digest(before: AnyMessage, after: AnyMessage) -> None:
    assert _shape([before]).message_digests != _shape([after]).message_digests


def test_the_whole_requests_digest_is_that_of_every_message() -> None:
    shape = _shape([PROMPT, ASKED])

    assert shape.prefix_digest() == shape.prefix_digest(2) != shape.prefix_digest(1)


def test_a_request_without_tools_is_measured_though_its_run_loaded_some() -> None:
    messages: list[AnyMessage] = [PROMPT, HumanMessage("h", id="asked")]

    bare = PromptShape.of(messages, None, model="m", cache_key="k")
    placed = PromptShape.of(
        messages, None, model="m", cache_key="k", tool_placements={"write": "asked"}
    )

    assert placed.tools_digest == bare.tools_digest
