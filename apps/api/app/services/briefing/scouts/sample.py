"""What a learn run's model reads of a tool result: a row sample that keeps its shape.

A learn needs a result's paths and a few of its items, never the whole list. Every list
is cut to its first rows and every long text to its start, so the paths the report freezes
still resolve; the frozen replay then calls the untouched tools and reads every row.
"""

import json

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool

from app.constants.scouts import (
    SCOUT_LEARN_SAMPLE_CHARS,
    SCOUT_LEARN_SAMPLE_ROWS,
    SCOUT_LEARN_SAMPLE_TEXT_CHARS,
)


def _sampled(value: object) -> object:
    if isinstance(value, list):
        return [_sampled(item) for item in value[:SCOUT_LEARN_SAMPLE_ROWS]]
    if isinstance(value, dict):
        return {key: _sampled(item) for key, item in value.items()}
    if isinstance(value, str) and len(value) > SCOUT_LEARN_SAMPLE_TEXT_CHARS:
        return value[:SCOUT_LEARN_SAMPLE_TEXT_CHARS]
    return value


def row_sample(result: object) -> str:
    """Return a tool result as the learn model reads it: JSON with short lists and texts."""
    text = result if isinstance(result, str) else json.dumps(result, default=str)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return text[:SCOUT_LEARN_SAMPLE_CHARS]
    return json.dumps(_sampled(parsed), default=str)


class _SampledTool(BaseTool):
    """A read-only tool whose answer the learn model reads as a row sample."""

    inner: BaseTool

    def _run(self, *args: object, **kwargs: object) -> str:
        raise NotImplementedError("a scout's tools are only called async")

    async def _arun(self, config: RunnableConfig, **kwargs: object) -> str:
        return row_sample(await self.inner.ainvoke(kwargs, config=config))


def sampled_tools(tools: dict[str, BaseTool]) -> dict[str, BaseTool]:
    """Return the tools as the learn model calls them: each answering with a row sample."""
    return {
        name: _SampledTool(
            name=tool.name,
            description=tool.description,
            args_schema=tool.args_schema,
            metadata=tool.metadata,
            tags=tool.tags,
            inner=tool,
        )
        for name, tool in tools.items()
    }
