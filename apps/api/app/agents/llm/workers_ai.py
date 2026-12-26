"""Workers AI's chat model: ChatOpenAI over its OpenAI-compatible API, with every way it differs from OpenAI handled here."""

from typing import cast, override

from langchain_core.language_models import LanguageModelInput
from pydantic import BaseModel, ConfigDict, JsonValue

from app.agents.llm.openai_compatible import OpenAICompatibleWire
from app.agents.llm.recorded import RecordedChatModel
from app.agents.llm.schema_caps import without_size_caps

_TOOLS = "tools"
#: Request fields that only mean something next to a tool list.
_TOOL_ONLY_FIELDS = (_TOOLS, "tool_choice", "parallel_tool_calls")


class _FunctionSpec(BaseModel):
    """The function block of an OpenAI tool spec; every other key rides along."""

    model_config = ConfigDict(extra="allow")

    parameters: JsonValue = None


class _ToolSpec(BaseModel):
    """An OpenAI tool spec as it sits in a request; every other key rides along."""

    model_config = ConfigDict(extra="allow")

    function: _FunctionSpec | None = None


def _without_caps(tool: JsonValue) -> JsonValue:
    """Return an OpenAI tool spec with the size caps taken out of its arguments' schema."""
    spec = _ToolSpec.model_validate(tool)
    if spec.function is None or "parameters" not in spec.function.model_fields_set:
        return tool
    spec.function.parameters = without_size_caps(spec.function.parameters)
    return cast("dict[str, JsonValue]", spec.model_dump())


class _WorkersAIWire(OpenAICompatibleWire):
    """ChatOpenAI for Workers AI: what its requests need beyond an OpenAI-compatible endpoint's.

    A strict tool call is cut at maxLength/maxItems (a forced one once too), so no tool
    carries a size cap.
    An empty tools array is a 400, so it is left off the request.
    """

    @override
    def _get_request_payload(
        self,
        input_: LanguageModelInput,
        *,
        stop: list[str] | None = None,
        **kwargs: object,
    ) -> dict[str, JsonValue]:
        # cast: langchain returns an unparametrized dict of the JSON request body.
        payload = cast(
            "dict[str, JsonValue]", super()._get_request_payload(input_, stop=stop, **kwargs)
        )
        tools = payload.get(_TOOLS)
        if isinstance(tools, list) and tools:
            payload[_TOOLS] = [_without_caps(tool) for tool in tools]
        elif _TOOLS in payload:
            for field in _TOOL_ONLY_FIELDS:
                payload.pop(field, None)
        return payload


class ChatWorkersAI(RecordedChatModel, _WorkersAIWire):
    """The Workers AI client GAIA builds: recorded from the stream as it leaves here, its usage counted once."""
