"""What one model request was made of: its tool schemas, its standing prompt, its history and what is new.

Providers report one input count for the whole request. The parts are measured here on the text
sent and scaled to that count, and each is digested so a later request on the same thread can say
what changed since. Sizes and digests only: no text leaves this module.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
import hashlib
import json
from typing import Self

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from pydantic import BaseModel, ConfigDict, Field

#: An image's share of the prompt in characters: about 1,000 tokens, whatever its base64 weighs.
_IMAGE_CHARS = 4_000
#: Keys whose text is not what the provider counts: ciphertext and the block's own labels.
_OPAQUE_KEYS = frozenset({"encrypted_content", "signature", "id", "type"})
_IMAGE_BLOCK_TYPES = frozenset({"image", "image_url", "input_image"})
_DIGEST_BYTES = 8
#: Joins a message's parts before they are digested; no message carries it.
_SEPARATOR = "\x1f"


class _Block(BaseModel):
    """One content block, read for its kind; the rest is measured as it comes."""

    model_config = ConfigDict(extra="allow")

    type: str | None = None

    @property
    def is_image(self) -> bool:
        return self.type in _IMAGE_BLOCK_TYPES

    @property
    def is_call(self) -> bool:
        return self.type == "function_call"


class _Named(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = None


class _BoundTool(BaseModel):
    """A tool as it is bound to a client, read for its name."""

    model_config = ConfigDict(extra="ignore")

    function: _Named = Field(default_factory=_Named)


def _opening_tools(
    tools: object, placements: Mapping[str, str], messages: Sequence[BaseMessage]
) -> object:
    """Return the tools the request opens with: all but those sent after the message a run loaded them at."""
    sent = {message.id for message in messages}
    placed = {name for name, message_id in placements.items() if message_id in sent}
    if not placed or not isinstance(tools, list):
        return tools
    return [tool for tool in tools if _BoundTool.model_validate(tool).function.name not in placed]


def _digest(text: str) -> str:
    return hashlib.blake2b(text.encode(), digest_size=_DIGEST_BYTES).hexdigest()


def _as_json(value: object) -> str:
    return json.dumps(value, default=str, ensure_ascii=False)


def _block_chars(block: str | dict[str, object]) -> int:
    """Return the size of one content block as the provider reads it."""
    if isinstance(block, str):
        return len(block)
    if _Block.model_validate(block).is_image:
        return _IMAGE_CHARS
    return sum(
        len(value) if isinstance(value, str) else len(_as_json(value))
        for key, value in block.items()
        if key not in _OPAQUE_KEYS
    )


def _message_chars(message: BaseMessage) -> int:
    content = message.content
    chars = len(content) if isinstance(content, str) else sum(_block_chars(b) for b in content)
    return chars + len(_calls_json(message))


def _calls_json(message: BaseMessage) -> str:
    """Return a reply's tool calls as text; a Responses reply also lists them in its content."""
    if not isinstance(message, AIMessage) or not message.tool_calls:
        return ""
    listed = isinstance(message.content, list) and any(
        isinstance(block, dict) and _Block.model_validate(block).is_call
        for block in message.content
    )
    return "" if listed else _as_json(message.tool_calls)


def message_identity(message: BaseMessage) -> str:
    """Return everything a provider tells messages apart by, as one string. It holds the text: digest it."""
    content = message.content
    text = content if isinstance(content, str) else _as_json(content)
    answers = message.tool_call_id if isinstance(message, ToolMessage) else ""
    return _SEPARATOR.join((message.type, answers, text, _calls_json(message)))


@dataclass(frozen=True)
class PromptSplit:
    """input_tokens by part; what the three leave over is history."""

    tool_schema_tokens: int
    static_prompt_tokens: int
    new_content_tokens: int


@dataclass(frozen=True)
class PromptShape:
    """The sizes, in characters, and digests of one request's parts."""

    model: str
    cache_key: str | None
    tools_chars: int
    static_chars: int
    history_chars: int
    new_chars: int
    tools_digest: str
    message_digests: tuple[str, ...]

    @classmethod
    def of(
        cls,
        messages: Sequence[BaseMessage],
        tools: object,
        *,
        model: str,
        cache_key: str | None,
        tool_placements: Mapping[str, str] | None = None,
    ) -> Self:
        """Measure a chat request: its opening system messages stand, and what follows the last reply is new.

        tool_placements maps a tool loaded mid-run to the message it is sent after, which changes no prefix.
        """
        opening = next(
            (i for i, message in enumerate(messages) if message.type != "system"), len(messages)
        )
        since_reply = next(
            (
                i + 1
                for i in range(len(messages) - 1, opening - 1, -1)
                if isinstance(messages[i], AIMessage)
            ),
            opening,
        )
        sizes = [_message_chars(message) for message in messages]
        schemas = _as_json(tools) if tools else ""
        opening_tools = _opening_tools(tools, tool_placements or {}, messages)
        return cls(
            model=model,
            cache_key=cache_key,
            tools_chars=len(schemas),
            static_chars=sum(sizes[:opening]),
            history_chars=sum(sizes[opening:since_reply]),
            new_chars=sum(sizes[since_reply:]),
            tools_digest=_digest(_as_json(opening_tools) if opening_tools else ""),
            message_digests=tuple(_digest(message_identity(message)) for message in messages),
        )

    @classmethod
    def of_text(cls, *, static: str, new: str, model: str, cache_key: str | None) -> Self:
        """Measure a request made of standing instructions and one input."""
        return cls(
            model=model,
            cache_key=cache_key,
            tools_chars=0,
            static_chars=len(static),
            history_chars=0,
            new_chars=len(new),
            tools_digest=_digest(""),
            message_digests=(_digest(static), _digest(new)),
        )

    @cached_property
    def _chars(self) -> int:
        return self.tools_chars + self.static_chars + self.history_chars + self.new_chars

    def split(self, input_tokens: int) -> PromptSplit:
        """Share input_tokens out over the parts by their size."""
        if not self._chars:
            return PromptSplit(0, 0, 0)
        return PromptSplit(
            tool_schema_tokens=round(input_tokens * self.tools_chars / self._chars),
            static_prompt_tokens=round(input_tokens * self.static_chars / self._chars),
            new_content_tokens=round(input_tokens * self.new_chars / self._chars),
        )

    def prefix_digest(self, messages: int | None = None) -> str:
        """Digest the first messages messages, as an earlier request of that length digested itself; all of them without."""
        return _digest("".join(self.message_digests[:messages]))
