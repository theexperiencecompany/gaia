"""A scout's baseline read: one plain call every app answers, needing no learn, no model and no budget.

The tool is chosen from the app's read-only tools by their names and schemas alone, so the same
tools always pick the same call: one whose required arguments are plain text it can fill with
the read's reason, fewest first, ranked by the verbs in BASELINE_VERB_RANKS, then by name. Its
answer is mapped by the reader's own keys (scouts.reader.auto_source). A learned recipe reads an
app better; this read is what an app
falls back to whenever its recipe is missing, deferred or failing, so it never goes silent.
"""

from collections.abc import Mapping
import re

from langchain_core.tools import BaseTool
from pydantic import JsonValue

from app.constants.scouts import (
    BASELINE_CALL_REASON,
    BASELINE_STEP_ID,
    BASELINE_TEXT_ANSWER_CHARS,
    BASELINE_VERB_RANKS,
    SCOUT_RESULT_BRIEF,
)
from app.models.integrations.composio_hooks import JsonSchemaNode
from app.models.playbook_models import PlaybookBody, ToolStep
from app.models.scout_models import Signal
from app.services.briefing.scouts.reader import answer_of, auto_source, read_records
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
    answer = answer_of(values.get(BASELINE_STEP_ID))
    if isinstance(answer, str):
        raise ScoutSourceFailed(
            message=f"the {integration.integration_id} baseline call answered in text",
            why=answer[:BASELINE_TEXT_ANSWER_CHARS],
            fix="the app is read again on the next brief",
        )
    source = auto_source(answer, BASELINE_STEP_ID, _kind(step.tool))
    if source is None:
        log.info("briefing.scout_baseline_empty", integration_id=integration.integration_id)
        return []
    return read_records(integration, [source], values)
