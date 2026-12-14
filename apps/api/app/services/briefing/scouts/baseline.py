"""A scout's baseline read: one plain call every app answers, needing no learn, no model and no budget.

The tool is chosen from the app's read-only tools by its name alone, so the same tools always
pick the same call: one that needs no argument, ranked by the verbs in BASELINE_VERB_RANKS,
then by name. Its items are the longest list of objects the result holds, read by the
fixed keys in constants.scouts. A learned recipe reads an app better; this read is what an app
falls back to whenever its recipe is missing, deferred or failing, so it never goes silent.
"""

from collections.abc import Mapping
import re

from langchain_core.tools import BaseTool

from app.constants.scouts import (
    BASELINE_CREATED_KEYS,
    BASELINE_ID_KEYS,
    BASELINE_STATE_KEYS,
    BASELINE_STEP_ID,
    BASELINE_TITLE_KEYS,
    BASELINE_UPDATED_KEYS,
    BASELINE_URL_KEYS,
    BASELINE_VERB_RANKS,
    SCOUT_RESULT_BRIEF,
)
from app.models.playbook_models import PlaybookBody, ToolStep
from app.models.scout_models import Signal, SignalFields, SignalSource
from app.services.briefing.scouts.extract import extract_signals
from app.services.briefing.scouts.tools import ScoutIntegration
from app.services.briefing.scouts.watch import replay_scout_calls
from app.services.workflow.playbook.evaluator import PlaybookUser
from app.services.workflow.playbook.parser import required_args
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


def baseline_tool(read_only: Mapping[str, BaseTool]) -> str | None:
    """Return the read-only tool a baseline read calls; None when every one needs an argument."""
    callable_bare = [name for name, tool in read_only.items() if not required_args(tool)]
    return min(callable_bare, key=lambda name: (_rank(name), name), default=None)


def _longest_object_list(value: object, path: str = "") -> tuple[str, list[object]] | None:
    """Return the dotted path to the longest list of objects in value, and that list."""
    best: tuple[str, list[object]] | None = None
    if isinstance(value, list) and value and all(isinstance(item, Mapping) for item in value):
        best = (path, value)
    if isinstance(value, Mapping):
        for key, child in value.items():
            if not isinstance(key, str) or "." in key:
                continue
            found = _longest_object_list(child, f"{path}.{key}" if path else key)
            if found is not None and (best is None or len(found[1]) > len(best[1])):
                best = found
    return best


def _first_key(item: Mapping[object, object], keys: tuple[str, ...]) -> str | None:
    """Return the first of keys the item holds as plain text or a number, the only values a field reads."""
    return next((key for key in keys if _is_text(item.get(key))), None)


def _is_text(value: object) -> bool:
    return isinstance(value, str | int | float) and not isinstance(value, bool) and value != ""


def baseline_source(result: object, kind: str) -> SignalSource | None:
    """Return where the result's items are and how to read them; None when it lists no item with an id and a title."""
    found = _longest_object_list(result)
    if found is None:
        return None
    path, items = found
    first = items[0]
    if not isinstance(first, Mapping):
        return None
    external_id, title = _first_key(first, BASELINE_ID_KEYS), _first_key(first, BASELINE_TITLE_KEYS)
    if external_id is None or title is None:
        return None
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

    An answer that lists nothing readable is a read with no items: the first item names the keys,
    so it always reads. Raises ScoutSourceFailed when the call fails.
    """
    tool = baseline_tool(read_only)
    if tool is None:
        return None
    playbook = PlaybookBody(
        description=f"Read {integration.name} by its baseline call",
        steps=[ToolStep(id=BASELINE_STEP_ID, tool=tool, args={})],
        result_brief=SCOUT_RESULT_BRIEF,
    )
    values = await replay_scout_calls(user, user_id, integration, playbook, read_only)
    source = baseline_source(values.get(BASELINE_STEP_ID), _kind(tool))
    if source is None:
        log.info("briefing.scout_baseline_empty", integration_id=integration.integration_id)
        return []
    return extract_signals(integration, [source], values)
