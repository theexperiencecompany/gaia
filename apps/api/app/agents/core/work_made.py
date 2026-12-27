"""What a run made in the user's apps, read from its own successful calls for its hand-off.

The run's report is the model's prose, which can leave out what it made (a draft's text, an
event's time); the calls cannot. Each write to a connected app is recorded with the arguments
the call sent and the ids and links the app gave back.
"""

import asyncio
from collections.abc import Iterator
import re

from langchain_core.messages import ToolCall
from pydantic import JsonValue, TypeAdapter

from app.agents.core.outcome_review import effective_call, work_calls
from app.agents.tools.execute.effect import writes_to_an_app
from app.agents.tools.execute.resolver import resolve_tool
from app.constants.conversation import MADE_ARGUMENT_TEXT_LIMIT, MADE_ARGUMENT_TEXT_TRIMMED
from app.models.conversation_log_models import MadeInApp
from app.models.workflow_execution_models import parse_result
from app.override.langgraph_bigtool.utils import State
from app.utils.narrowing import is_json_object

_JSON_OBJECT: TypeAdapter[dict[str, JsonValue]] = TypeAdapter(dict[str, JsonValue])
# "id", "draft_id", "threadId": the keys an app names an id by.
_ID_KEY = re.compile(r"^(?:id|ID)$|_id$|[a-z]Id$")
_LINK_PREFIXES = ("https://", "http://")
# Composio wraps a tool's own result as {"data": ..., "successful": ..., "error": ...}.
_RESULT_DATA_KEY = "data"


async def _made_from_call(user_id: str, call: ToolCall, result: str) -> MadeInApp | None:
    name, arguments = effective_call(call)
    resolved = await resolve_tool(user_id, name)
    if resolved is None or not await writes_to_an_app(resolved):
        return None
    return MadeInApp(
        tool=resolved.name,
        # The model's arguments are unvalidated; validation holds them to JSON.
        arguments=_JSON_OBJECT.validate_python(
            {key: _bounded(value) for key, value in arguments.items()}
        ),
        returned=returned_ids_and_links(result),
    )


async def made_in_apps(user_id: str, state: State) -> tuple[MadeInApp, ...]:
    """Return every write the delegation made in a connected app, in the order it ran."""
    calls = list(work_calls(state))
    if not calls:
        return ()
    results = await asyncio.gather(
        *(_made_from_call(user_id, call, result) for call, result in calls)
    )
    return tuple(item for item in results if item is not None)


def returned_ids_and_links(result: str) -> dict[str, str]:
    """Return the ids and links a JSON result holds, each value once, keyed by its path in it."""
    parsed = parse_result(result)
    if isinstance(parsed, str):
        return {}
    if is_json_object(parsed) and _RESULT_DATA_KEY in parsed:
        parsed = parsed[_RESULT_DATA_KEY]
    found: dict[str, str] = {}
    for path, value in _scalars(parsed):
        if value not in found.values() and (
            _ID_KEY.search(path.rpartition(".")[2]) or value.startswith(_LINK_PREFIXES)
        ):
            found[path] = value
    return found


def _scalars(node: object, path: str = "") -> Iterator[tuple[str, str]]:
    """Walk a parsed JSON value, yielding each string or number leaf with its dotted path."""
    if isinstance(node, dict):
        for key, child in node.items():
            yield from _scalars(child, f"{path}.{key}" if path else str(key))
    elif isinstance(node, list):
        for index, child in enumerate(node):
            yield from _scalars(child, f"{path}.{index}" if path else str(index))
    elif isinstance(node, str | int) and not isinstance(node, bool):
        yield path, str(node)


def _bounded(value: object) -> object:
    """Keep an argument as sent, cutting only a string too long to show, and saying so."""
    if isinstance(value, str) and len(value) > MADE_ARGUMENT_TEXT_LIMIT:
        cut = len(value) - MADE_ARGUMENT_TEXT_LIMIT
        return value[:MADE_ARGUMENT_TEXT_LIMIT] + MADE_ARGUMENT_TEXT_TRIMMED.format(count=cut)
    return value
