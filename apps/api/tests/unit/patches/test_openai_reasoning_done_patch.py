"""A streamed reasoning item replays as completed: its encrypted content comes from its done event."""

from langchain_core.outputs import ChatGenerationChunk
from langchain_openai.chat_models import base
from openai.types.responses import (
    ResponseCompletedEvent,
    ResponseOutputItemAddedEvent,
    ResponseOutputItemDoneEvent,
    ResponseReasoningItem,
)
import pytest

from app.patches import openai_reasoning_done_patch as patch_module

CONVERTER = "_convert_responses_chunk_to_generation_chunk"


def _reasoning(encrypted: str | None) -> ResponseReasoningItem:
    return ResponseReasoningItem(
        id="rs_1", type="reasoning", summary=[], encrypted_content=encrypted
    )


class _Original:
    """Stand in for langchain's converter: records what it was handed."""

    def __init__(self) -> None:
        self.calls: list[tuple[object, ...]] = []

    def __call__(self, *args: object, **kwargs: object) -> tuple[int, int, int, None]:
        self.calls.append((*args, kwargs))
        return 7, 8, 9, None


@pytest.fixture
def original(monkeypatch: pytest.MonkeyPatch) -> _Original:
    stand_in = _Original()
    monkeypatch.setattr(patch_module, "_original", [stand_in])
    return stand_in


def test_an_added_reasoning_item_reaches_the_converter_without_its_partial_content(
    original: _Original,
) -> None:
    added = ResponseOutputItemAddedEvent(
        type="response.output_item.added",
        item=_reasoning("partial"),
        output_index=0,
        sequence_number=1,
    )

    assert patch_module._converted(added, 1, 0, 0, None, metadata={"m": 1}) == (7, 8, 9, None)

    (call,) = original.calls
    event = call[0]
    assert isinstance(event, ResponseOutputItemAddedEvent)
    assert isinstance(event.item, ResponseReasoningItem)
    assert event.item.encrypted_content is None
    assert call[1:] == (1, 0, 0, None, {"metadata": {"m": 1}})


@pytest.mark.parametrize(("output_index", "index"), [(0, 1), (2, 2)])
def test_a_done_reasoning_item_arrives_whole_on_its_own_index(
    original: _Original, output_index: int, index: int
) -> None:
    done = ResponseOutputItemDoneEvent(
        type="response.output_item.done",
        item=_reasoning("whole"),
        output_index=output_index,
        sequence_number=2,
    )

    current_index, current_output_index, sub_index, chunk = patch_module._converted(done, 1, 0, 5)

    assert (current_index, current_output_index, sub_index) == (index, output_index, 5)
    assert isinstance(chunk, ChatGenerationChunk)
    assert chunk.message.content == [
        {"type": "reasoning", "index": index, "encrypted_content": "whole"}
    ]
    assert chunk.message.response_metadata == {"model_provider": "openai"}
    assert original.calls == []


def test_a_done_reasoning_item_with_no_content_adds_none(original: _Original) -> None:
    done = ResponseOutputItemDoneEvent(
        type="response.output_item.done", item=_reasoning(None), output_index=0, sequence_number=2
    )

    *_indexes, chunk = patch_module._converted(done, 1, 0, 0)

    assert chunk is not None
    assert chunk.message.content == [{"type": "reasoning", "index": 1}]


def test_any_other_event_goes_to_the_converter_as_is(original: _Original) -> None:
    completed = ResponseCompletedEvent.model_construct(type="response.completed")

    patch_module._converted(completed, 1, 2, 3, "schema", output_version="v1")

    assert original.calls == [(completed, 1, 2, 3, "schema", {"output_version": "v1"})]


def test_applying_wraps_langchains_converter_once(monkeypatch: pytest.MonkeyPatch) -> None:
    converter = _Original()
    monkeypatch.setattr(base, CONVERTER, converter)
    monkeypatch.setattr(patch_module, "_original", [])

    patch_module.apply()
    patch_module.apply()

    assert getattr(base, CONVERTER) is patch_module._converted
    assert patch_module._original == [converter]


def test_a_missing_converter_fails_loud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(base, CONVERTER)
    monkeypatch.setattr(patch_module, "_original", [])

    with pytest.raises(
        AttributeError, match=f"^langchain_openai has no {CONVERTER}; patch is stale$"
    ):
        patch_module.apply()
