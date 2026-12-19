"""A scout's baseline read: one plain call every app answers, needing no learn, no model and no budget.

The tool is chosen from the app's read-only tools by their names and schemas alone, so the same
tools always pick the same call: one whose required arguments are plain text it can fill with
the read's reason, fewest first, ranked by the verbs in BASELINE_VERB_RANKS, then by name. Its items are the longest list of objects the result holds, read by the
fixed keys in constants.scouts. A learned recipe reads an app better; this read is what an app
falls back to whenever its recipe is missing, deferred or failing, so it never goes silent.
"""

from collections.abc import Mapping
import re

from langchain_core.tools import BaseTool
from pydantic import JsonValue

from app.constants.scouts import (
    BASELINE_CALL_REASON,
    BASELINE_CREATED_KEYS,
    BASELINE_ID_KEYS,
    BASELINE_STATE_KEYS,
    BASELINE_STEP_ID,
    BASELINE_TEXT_ANSWER_CHARS,
    BASELINE_TITLE_KEYS,
    BASELINE_UPDATED_KEYS,
    BASELINE_URL_KEYS,
    BASELINE_VERB_RANKS,
    SCOUT_RESULT_BRIEF,
)
from app.models.integrations.composio_hooks import JsonSchemaNode
from app.models.playbook_models import PlaybookBody, ToolStep
from app.models.scout_models import Signal, SignalFields, SignalSource
from app.services.briefing.scouts.extract import extract_signals
from app.services.briefing.scouts.tools import ScoutIntegration
from app.services.briefing.scouts.watch import ScoutSourceFailed, replay_scout_calls
from app.services.workflow.playbook.evaluator import PlaybookUser
from app.services.workflow.playbook.parser import call_schema
from shared.py.wide_events import log

_WORD = re.compile(r"[a-z0-9]+")


def _words(name: str) -> list[str]:
    return _WORD.findall(name.lower())


def _rank(name: str) -> int:
    words = set(_words(name))
    return next(
        (rank for rank, verbs in enumerate(BASELINE_VERB_RANKS) if words & verbs),
        len(BASELINE_VERB_RANKS),
    )


def baseline_step(read_only: Mapping[str, BaseTool]) -> ToolStep | None:
    """Return the call a baseline read makes; None when every read-only tool needs an argument it cannot fill.

    A required plain-text argument (often a server's note on why it is called) is filled with
    BASELINE_CALL_REASON; any other required argument rules the tool out. Fewer filled
    arguments rank first, then the verbs in BASELINE_VERB_RANKS, then the name.
    """
    fillable = [
        (name, args) for name, tool in read_only.items() if (args := _filled_args(tool)) is not None
    ]
    best = min(fillable, key=lambda entry: (len(entry[1]), _rank(entry[0]), entry[0]), default=None)
    if best is None:
        return None
    return ToolStep(id=BASELINE_STEP_ID, tool=best[0], args=best[1])


def _filled_args(tool: BaseTool) -> dict[str, JsonValue] | None:
    """Return the tool's required arguments filled with the read's reason; None when one is no plain text."""
    schema = call_schema(tool)
    properties = schema.properties or {}
    filled: dict[str, JsonValue] = {}
    for name in schema.required or []:
        node = properties.get(name)
        if node is None or not _is_plain_text(node):
            return None
        filled[name] = BASELINE_CALL_REASON
    return filled


def _is_plain_text(node: JsonSchemaNode) -> bool:
    """Whether any short sentence satisfies the node: a string with no closed set, shape or length bound."""
    constrained = {"enum", "const", "pattern", "format", "maxLength"}
    return node.type == "string" and not constrained & set(node.model_extra or {})


def _first_key(item: Mapping[object, object], keys: tuple[str, ...]) -> str | None:
    """Return the first of keys the item holds as plain text or a number, the only values a field reads."""
    return next((key for key in keys if _is_text(item.get(key))), None)


def _is_text(value: object) -> bool:
    return isinstance(value, str | int | float) and not isinstance(value, bool) and value != ""


def _source_at(path: str, items: list[object], kind: str) -> SignalSource | None:
    """Return how to read a list of items, by the keys its first readable item holds; None when none has an id and title."""
    keyed = (
        (item, _first_key(item, BASELINE_ID_KEYS), _first_key(item, BASELINE_TITLE_KEYS))
        for item in items
        if isinstance(item, Mapping)
    )
    readable = next((k for k in keyed if k[1] is not None and k[2] is not None), None)
    if readable is None:
        return None
    first, external_id, title = readable
    return SignalSource(
        step_id=BASELINE_STEP_ID,
        kind=kind,
        items_path=path,
        fields=SignalFields(
            external_id=external_id,
            title=title,
            url=_first_key(first, BASELINE_URL_KEYS),
            state=_first_key(first, BASELINE_STATE_KEYS),
            created_at=_first_key(first, BASELINE_CREATED_KEYS),
            updated_at=_first_key(first, BASELINE_UPDATED_KEYS),
        ),
    )


def _readable(items: list[object], fields: SignalFields) -> int:
    """Count the items that hold their id and title as text: the rows a source would read."""
    return sum(
        isinstance(item, Mapping)
        and _is_text(item.get(fields.external_id))
        and _is_text(item.get(fields.title))
        for item in items
    )


def _readable_lists(value: object, kind: str, path: str = "") -> list[tuple[int, SignalSource]]:
    """Return every list of objects in value whose items read as signals, with how many read.

    A key holding a dot, or an empty one, is passed over: the items path reads dots as nesting
    and an empty path as the whole answer.
    """
    found: list[tuple[int, SignalSource]] = []
    if isinstance(value, list) and value and all(isinstance(item, Mapping) for item in value):
        source = _source_at(path, value, kind)
        if source is not None:
            found.append((_readable(value, source.fields), source))
    if isinstance(value, Mapping):
        for key, child in value.items():
            if isinstance(key, str) and key and "." not in key:
                found += _readable_lists(child, kind, f"{path}.{key}" if path else key)
    return found


def baseline_source(result: object, kind: str) -> SignalSource | None:
    """Return the longest list of readable items in the result, the first of equals; None when it lists none."""
    readable = _readable_lists(result, kind)
    if not readable:
        return None
    longest = max(length for length, _ in readable)
    return next(source for length, source in readable if length == longest)


def _kind(tool_name: str) -> str:
    """Name what the tool lists, as its name does without its verbs: LINEAR_LIST_ISSUES is linear issues."""
    verbs = frozenset().union(*BASELINE_VERB_RANKS)
    return " ".join(word for word in _words(tool_name) if word not in verbs) or tool_name


async def baseline_read(
    user: PlaybookUser,
    user_id: str,
    integration: ScoutIntegration,
    read_only: dict[str, BaseTool],
) -> list[Signal] | None:
    """Read the app by its baseline call; None when it has no tool to call bare.

    Data that lists nothing readable is a read with no items. Raises ScoutSourceFailed when
    the call fails, or answers in text: an MCP tool's failure reaches the replay as its text.
    """
    step = baseline_step(read_only)
    if step is None:
        return None
    playbook = PlaybookBody(
        description=f"Read {integration.name} by its baseline call",
        steps=[step],
        result_brief=SCOUT_RESULT_BRIEF,
    )
    values = await replay_scout_calls(user, user_id, integration, playbook, read_only)
    answer = values.get(BASELINE_STEP_ID)
    if isinstance(answer, str):
        raise ScoutSourceFailed(
            message=f"the {integration.integration_id} baseline call answered in text",
            why=answer[:BASELINE_TEXT_ANSWER_CHARS],
            fix="the app is read again on the next brief",
        )
    source = baseline_source(answer, _kind(step.tool))
    if source is None:
        log.info("briefing.scout_baseline_empty", integration_id=integration.integration_id)
        return []
    return extract_signals(integration, [source], values)
