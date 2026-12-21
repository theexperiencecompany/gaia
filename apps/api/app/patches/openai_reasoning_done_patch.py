"""Replay a streamed reasoning item as completed, not as first sent.

With store off, a thinking lane's earlier reasoning goes back as its encrypted_content.
langchain-openai 1.3.3 keeps a reasoning item as response.output_item.added sends it and
never reads its response.output_item.done, but the added item's encrypted_content is
partial (measured 2026-12-03 on gpt-6-luna: 1932 chars added, 2724 done). The added
block keeps no encrypted_content here, and the done item's arrives as its own chunk on
the same index, which merges into the one block. Drop once langchain-openai reads the
done item; fails loudly if the converter it wraps is gone.
"""

from collections.abc import Callable

from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from langchain_openai.chat_models import base
from openai.types.responses import (
    ResponseOutputItemAddedEvent,
    ResponseOutputItemDoneEvent,
    ResponseReasoningItem,
    ResponseStreamEvent,
)

_CONVERTER = "_convert_responses_chunk_to_generation_chunk"
Converted = tuple[int, int, int, ChatGenerationChunk | None]
Converter = Callable[..., Converted]

_original: list[Converter] = []


def _converted(
    chunk: ResponseStreamEvent,
    current_index: int,
    current_output_index: int,
    current_sub_index: int,
    *args: object,
    **kwargs: object,
) -> Converted:
    """Convert one stream event; a reasoning item's encrypted content comes from its done event alone."""
    if isinstance(chunk, ResponseOutputItemAddedEvent) and isinstance(
        chunk.item, ResponseReasoningItem
    ):
        unsent = chunk.item.model_copy(update={"encrypted_content": None})
        chunk = chunk.model_copy(update={"item": unsent})
    elif isinstance(chunk, ResponseOutputItemDoneEvent) and isinstance(
        chunk.item, ResponseReasoningItem
    ):
        if current_output_index != chunk.output_index:
            current_index += 1
        block: dict[str, str | int] = {"type": "reasoning", "index": current_index}
        if chunk.item.encrypted_content:
            block["encrypted_content"] = chunk.item.encrypted_content
        message = AIMessageChunk(content=[block], response_metadata={"model_provider": "openai"})
        return (
            current_index,
            chunk.output_index,
            current_sub_index,
            ChatGenerationChunk(message=message),
        )
    convert = _original[0]
    return convert(chunk, current_index, current_output_index, current_sub_index, *args, **kwargs)


def apply() -> None:
    if _original:
        return
    convert: Converter | None = getattr(base, _CONVERTER, None)
    if convert is None:
        raise AttributeError(f"langchain_openai has no {_CONVERTER}; patch is stale")
    _original.append(convert)
    setattr(base, _CONVERTER, _converted)
