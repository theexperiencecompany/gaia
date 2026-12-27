"""The client for OpenAI's own API, on the Responses API.

A gpt-5.x response can hold a "commentary" preamble and a "final_answer", often the same
sentence; chat completions joins them with a newline. Responses labels each phase, and
this client says a preamble only when no final answer replaces it.

It also shapes a request for OpenAI's prompt cache, which reuses only a prefix some earlier
request ended a breakpoint at. The tools and static prompt end in one and so does each app
guide after them, so every user reads the same copy; the block about the user ends in the next,
so their runs share it. A tool loaded mid-run is sent where it was loaded, never in the tools
list that opens the request (docs/llm-cache-measurements.md).
"""

from collections.abc import AsyncIterator, Mapping, Sequence
import re
from typing import Literal, Required, TypedDict, cast, override
from urllib.parse import urlparse

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessageChunk, BaseMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.agents.context.slots import MAX_OPENING_BREAKPOINTS, PromptSlot, slot_of
from app.agents.llm.recorded import RecordedChatModel
from app.constants.llm import (
    OPENAI_AGENT_MAX_OUTPUT_TOKENS,
    OPENAI_BREAKPOINT_MIN_VERSION,
    OPENAI_ENCRYPTED_REASONING,
)

_Phase = Literal["commentary", "final_answer"]

#: The major and minor version a GPT model id opens with ("gpt-6-luna", "gpt-5.6-luna").
_GPT_VERSION = re.compile(r"gpt-(\d+)(?:\.(\d+))?")


def is_openai_host(base_url: str | None) -> bool:
    """Whether a client's base URL is unset (the SDK default) or OpenAI's own API."""
    return base_url is None or urlparse(base_url).hostname == "api.openai.com"


def _takes_breakpoints(model: str) -> bool:
    version = _GPT_VERSION.match(model)
    return (
        version is not None
        # Equivalent under mutation: no major version's first release is the oldest that takes one.
        and (int(version[1]), int(version[2] or 0))  # pragma: no mutate
        >= OPENAI_BREAKPOINT_MIN_VERSION
    )


class _CacheBreakpoint(TypedDict, total=False):
    """Where a request may be read back from the prompt cache, and for how long (half an hour unless ttl says)."""

    mode: Required[Literal["explicit"]]
    ttl: Literal["12h"]


class _SchemaProperty(TypedDict, total=False):
    """Subset of a JSON Schema property node inspected during optional-param compaction."""

    anyOf: list[JsonValue]
    default: JsonValue


class _ToolParameters(TypedDict, total=False):
    """JSON Schema root of a function tool's parameters."""

    type: str
    required: list[str]
    properties: dict[str, JsonValue]


class _OfferedTool(TypedDict, total=False):
    """A tool as a request declares it on the Responses wire."""

    type: str
    name: str
    strict: bool
    parameters: _ToolParameters


class _InputBlock(TypedDict, total=False):
    """One content block of an input item; tools_loaded_here marks a stand-in and never leaves this module."""

    type: str
    text: str
    prompt_cache_breakpoint: _CacheBreakpoint
    tools_loaded_here: list[str]


class _InputItem(TypedDict, total=False):
    """One entry of a request's input: a message, or tools offered from that point on."""

    type: str
    role: str
    content: str | list[_InputBlock]
    tools: list[_OfferedTool]


class _Opening(TypedDict):
    """The parts of a request the prompt cache matches first, and this module shapes."""

    input: list[_InputItem]
    tools: list[_OfferedTool]


#: Marks the end of the prefix every user shares. Kept 12 hours: it changes only on a deploy, so
#: one write at 2.5x input replaces one at 1.25x after every half hour without a call.
_STATIC_BREAKPOINT: _CacheBreakpoint = {"mode": "explicit", "ttl": "12h"}
#: Ends an app guide, or the block about the user. Half an hour costs what writing the text into
#: the thread did, so text no other run reads in time loses nothing.
_OPENING_BREAKPOINT: _CacheBreakpoint = {"mode": "explicit"}


def _with_tool_places(
    messages: Sequence[BaseMessage], placements: Mapping[str, str]
) -> list[BaseMessage]:
    """Return messages with a stand-in before each one tools were loaded at, naming those tools.

    OpenAI Responses does not cache a trailing additional_tools item, so placing the
    stand-in before the tool result keeps function_call_output as the final item and
    lets the next step read the full prefix (including the loaded schemas) from cache.
    """
    placed: list[BaseMessage] = []
    for message in messages:
        names = [name for name, message_id in placements.items() if message_id == message.id]
        if names:
            block: _InputBlock = {"type": "input_text", "tools_loaded_here": names}
            placed.append(SystemMessage(content=[{**block}]))
        placed.append(message)
    return placed


def _loaded_here(item: _InputItem) -> list[str] | None:
    """Return the tool names a stand-in holds, or None for any other input item."""
    content = item.get("content")
    if not content or isinstance(content, str):
        return None
    opening: _InputBlock = content[0]
    return opening.get("tools_loaded_here")


def _compact_optional_property(raw: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Unwrap Pydantic optional anyOf-null union and null default on non-strict params."""
    prop: _SchemaProperty = cast("_SchemaProperty", raw)
    any_of = prop.get("anyOf")
    out: dict[str, JsonValue] = dict(raw)
    if isinstance(any_of, list) and len(any_of) == 2:
        null_idx = next(
            (i for i, branch in enumerate(any_of) if branch == {"type": "null"}),
            None,
        )
        if null_idx is not None:
            inner = any_of[1 - null_idx]
            if isinstance(inner, dict):
                out.pop("anyOf", None)
                for key, value in inner.items():
                    out.setdefault(key, value)
    if prop.get("default") is None:
        out.pop("default", None)
    return out


def _compact_tool_schemas(request: _Opening) -> None:
    """Strip redundant nullable/default boilerplate from optional non-strict function tool params."""
    offered: list[_OfferedTool] | None = request.get("tools")
    if not offered:
        return
    compacted: list[_OfferedTool] = []
    for tool in offered:
        params: _ToolParameters | None = tool.get("parameters")
        if tool.get("strict") or params is None:
            compacted.append(tool)
            continue
        raw_props = params.get("properties")
        if raw_props is None:
            compacted.append(tool)
            continue
        raw_req = params.get("required")
        required = set(raw_req) if raw_req is not None else set()
        new_props: dict[str, JsonValue] = {}
        changed = False
        for name, schema in raw_props.items():
            if name not in required and isinstance(schema, dict):
                slim = _compact_optional_property(schema)
                if slim != schema:
                    changed = True
                new_props[name] = slim
            else:
                new_props[name] = schema
        if changed:
            updated_params: _ToolParameters = {**params, "properties": new_props}
            compacted.append({**tool, "parameters": updated_params})
        else:
            compacted.append(tool)
    request["tools"] = compacted


def _place_loaded_tools(request: _Opening) -> None:
    """Move each tool a stand-in names out of the tools list, to that stand-in's place in the input."""
    offered: list[_OfferedTool] = request["tools"]
    by_name = {tool.get("name"): tool for tool in offered}
    moved: set[str | None] = set()
    shaped: list[_InputItem] = []
    for item in request["input"]:
        names = _loaded_here(item)
        if names is None:
            shaped.append(item)
            continue
        loaded = [name for name in names if name in by_name]
        if loaded:
            tools = [by_name[name] for name in loaded]
            shaped.append({"type": "additional_tools", "role": "developer", "tools": tools})
            moved.update(loaded)
    request["input"] = shaped
    if moved:
        request["tools"] = [tool for tool in offered if tool.get("name") not in moved]


def _opening_breakpoint_places(messages: Sequence[BaseMessage]) -> list[int]:
    """Return opening indices to mark (30m): the last APP_GUIDE (if any) and DYNAMIC_STABLE."""
    last_guide: int | None = None
    dynamic: int | None = None
    for place, message in enumerate(messages):
        if place == 0:
            continue
        slot = slot_of(message)
        if slot is PromptSlot.APP_GUIDE:
            last_guide = place
        elif slot is PromptSlot.DYNAMIC_STABLE:
            dynamic = place
        elif slot is not PromptSlot.ONBOARDING:
            break
    places = [p for p in (last_guide, dynamic) if p is not None]
    return places[:MAX_OPENING_BREAKPOINTS]


def _mark_shared_prefix(request: _Opening, opening_places: Sequence[int]) -> None:
    """Mark the end of what requests share: STATIC (12h), then each chosen opening (30m).

    Marking the last APP_GUIDE and DYNAMIC_STABLE (rather than the first two openings) ensures
    opening two or more apps never steals the user block's breakpoint.
    """
    marks: list[tuple[int, _CacheBreakpoint]] = [(0, _STATIC_BREAKPOINT)]
    marks.extend((place, _OPENING_BREAKPOINT) for place in opening_places[:MAX_OPENING_BREAKPOINTS])
    for place, ends_here in marks:
        if place >= len(request["input"]):
            continue
        item: _InputItem = request["input"][place]
        prompt = item.get("content")
        if item.get("role") == "system" and isinstance(prompt, str) and prompt:
            item["content"] = [
                {"type": "input_text", "text": prompt, "prompt_cache_breakpoint": ends_here}
            ]


class _TextBlock(BaseModel):
    """A Responses text block as langchain-openai builds it; only its phase and stream index are read."""

    model_config = ConfigDict(extra="ignore")

    type: str = ""
    text: str = ""
    index: int | None = None
    phase: _Phase | None = None


def _text_block(block: object) -> _TextBlock | None:
    if not isinstance(block, dict):
        return None
    parsed = _TextBlock.model_validate(block)
    return parsed if parsed.type == "text" else None


class _PreambleHold:
    """One stream's commentary, held until the response shows whether a final answer replaces it.

    A tool call or the stream's end keeps it: words beside a call are said. The final
    answer's first words drop it; an empty final answer replaces nothing. Chunks arriving
    while it is held wait behind it, so the stream keeps its order; each leaves an empty
    stand-in in its place, so a stall deadline still sees the stream alive.
    """

    def __init__(self) -> None:
        # Only a message's first chunk names its phase; its text deltas share its index.
        self._phase_by_index: dict[int, _Phase] = {}
        self._held: list[tuple[ChatGenerationChunk, bool]] = []

    def take(self, chunk: ChatGenerationChunk) -> list[ChatGenerationChunk]:
        """Return the chunks that may leave now that chunk arrived."""
        phases, worded = self._phases(chunk.message.content)
        if "final_answer" in worded:
            kept = [held for held, preamble in self._held if not preamble]
            self._held = []
            return [*kept, chunk]
        if isinstance(chunk.message, AIMessageChunk) and chunk.message.tool_call_chunks:
            return [*self.release(), chunk]
        preamble = "commentary" in phases
        if preamble or self._held:
            self._held.append((chunk, preamble))
            return [ChatGenerationChunk(message=AIMessageChunk(content=[], id=chunk.message.id))]
        return [chunk]

    def release(self) -> list[ChatGenerationChunk]:
        """Return every held chunk, the preamble included: no final answer replaced it."""
        held = [chunk for chunk, _preamble in self._held]
        self._held = []
        return held

    def _phases(self, content: str | Sequence[object]) -> tuple[set[_Phase], set[_Phase]]:
        """Return the phases content touches and those it carries words in, learning each message's as it opens."""
        phases: set[_Phase] = set()
        worded: set[_Phase] = set()
        for block in content if isinstance(content, list) else []:
            text = _text_block(block)
            if text is not None and text.index is not None:
                if text.phase is not None:
                    self._phase_by_index[text.index] = text.phase
                if (phase := self._phase_by_index.get(text.index)) is not None:
                    phases.add(phase)
                    if text.text.strip():
                        worded.add(phase)
        return phases, worded


def _named(chunk: ChatGenerationChunk, response_id: str | None) -> str | None:
    """Give chunk its response's id, which only the stream's first chunk carries; return that id.

    The merged message takes the response's id, so a stream driver holding text by chunk id
    has to see that id on every chunk to meet the text again at the message's end.
    """
    if chunk.message.id is None:
        chunk.message.id = response_id
    return chunk.message.id


def _without_replaced_preamble(result: ChatResult) -> ChatResult:
    """Drop each generation's commentary text when a worded final answer in the same message replaces it."""
    for place, generation in enumerate(result.generations):
        blocks = generation.message.content
        if any(_said(block, "final_answer") for block in blocks):
            kept = [block for block in blocks if _text_phase(block) != "commentary"]
            # Rebuilt, not reassigned: a generation's text is derived from its message once, and a
            # Responses result sets no generation_info to carry over.
            result.generations[place] = ChatGeneration(
                message=generation.message.model_copy(update={"content": kept}),
            )
    return result


def _text_phase(block: object) -> _Phase | None:
    text = _text_block(block)
    return None if text is None else text.phase


def _said(block: object, phase: _Phase) -> bool:
    """Return whether block is text in phase that carries words."""
    text = _text_block(block)
    return text is not None and text.phase == phase and bool(text.text.strip())


class _ResponsesOpenAI(ChatOpenAI):
    """OpenAI's Responses API; a lane that sets reasoning gets the agent output cap."""

    use_responses_api: bool | None = True
    # OpenAI keeps no request; a thinking lane's earlier reasoning comes back encrypted instead.
    store: bool | None = False
    include: list[str] | None = Field(default_factory=lambda: [OPENAI_ENCRYPTED_REASONING])

    @property
    def marks_shared_prefix(self) -> bool:
        """Whether this client's endpoint and model cache at the breakpoints a request marks."""
        return is_openai_host(self.openai_api_base) and _takes_breakpoints(self.model_name)

    @override
    def _get_request_payload(
        self,
        input_: LanguageModelInput,
        *,
        stop: list[str] | None = None,
        tool_placements: Mapping[str, str] | None = None,
        **kwargs: object,
    ) -> dict[str, JsonValue]:
        """Build the request; tool_placements maps a tool loaded mid-run to the id of the message it follows."""
        messages = self._convert_input(input_).to_messages()
        if tool_placements:
            messages = _with_tool_places(messages, tool_placements)
        # cast: langchain returns an unparametrized dict of the JSON request body.
        payload = cast(
            "dict[str, JsonValue]", super()._get_request_payload(messages, stop=stop, **kwargs)
        )
        # cast: the same body, by the parts of its declared shape the cache matches on.
        opening = cast("_Opening", payload)
        _compact_tool_schemas(opening)
        if tool_placements:
            _place_loaded_tools(opening)
        if self.marks_shared_prefix:
            _mark_shared_prefix(opening, _opening_breakpoint_places(messages))
        if self.reasoning is not None:
            # The lane's reasoning replaces comms' effort; a thinking model rejects temperature,
            # and its reasoning tokens count against the cap.
            payload.pop("reasoning_effort", None)
            payload.pop("temperature", None)
            payload["max_output_tokens"] = OPENAI_AGENT_MAX_OUTPUT_TOKENS
        return payload

    @override
    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> AsyncIterator[ChatGenerationChunk]:
        hold = _PreambleHold()
        # Equivalent under mutation: response.created, the first chunk, always carries the id.
        response_id: str | None = None  # pragma: no mutate
        # Equivalent under mutation: langchain-core never passes run_manager here, it fires callbacks.
        async for chunk in super()._astream(  # pragma: no mutate
            messages, stop=stop, run_manager=run_manager, **kwargs
        ):
            response_id = _named(chunk, response_id)
            for ready in hold.take(chunk):
                yield ready
        for ready in hold.release():
            yield ready

    @override
    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> ChatResult:
        # Equivalent under mutation: Responses drops stop, and an unstreamed call reads no run_manager.
        result = await super()._agenerate(  # pragma: no mutate
            messages, stop=stop, run_manager=run_manager, **kwargs
        )
        return _without_replaced_preamble(result)


class ChatOpenAIDirect(RecordedChatModel, _ResponsesOpenAI):
    """The Responses client GAIA builds: its answers settled above, then recorded."""
