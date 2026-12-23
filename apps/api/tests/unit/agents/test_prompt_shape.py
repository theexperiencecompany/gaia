"""What a request was made of: the split of its input, and digests that say what changed since the last one."""

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)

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


def test_a_shape_holds_no_text() -> None:
    shape = _shape([SystemMessage("secret plan"), HumanMessage("my address")], tools="tool text")

    assert "secret" not in repr(shape)
    assert "address" not in repr(shape)
    assert "tool text" not in repr(shape)
