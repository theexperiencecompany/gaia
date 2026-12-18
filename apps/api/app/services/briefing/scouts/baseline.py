"""A scout's baseline read: one plain call every app answers, needing no learn, no model and no budget.

The tool is chosen from the app's read-only tools by its name alone, so the same tools always
pick the same call: one that needs no argument, ranked by the verbs in BASELINE_VERB_RANKS,
then by name. Its answer is mapped by the reader's own keys (scouts.reader.auto_source). A learned recipe reads an app better; this read is what an app
falls back to whenever its recipe is missing, deferred or failing, so it never goes silent.
"""

from collections.abc import Mapping
import re

from langchain_core.tools import BaseTool

from app.constants.scouts import (
    BASELINE_STEP_ID,
    BASELINE_TEXT_ANSWER_CHARS,
    BASELINE_VERB_RANKS,
    SCOUT_RESULT_BRIEF,
)
from app.models.playbook_models import PlaybookBody, ToolStep
from app.models.scout_models import Signal
from app.services.briefing.scouts.reader import answer_of, auto_source, read_records
from app.services.briefing.scouts.tools import ScoutIntegration
from app.services.briefing.scouts.watch import ScoutSourceFailed, replay_scout_calls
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
    tool = baseline_tool(read_only)
    if tool is None:
        return None
    playbook = PlaybookBody(
        description=f"Read {integration.name} by its baseline call",
        steps=[ToolStep(id=BASELINE_STEP_ID, tool=tool)],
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
    source = auto_source(answer, BASELINE_STEP_ID, _kind(tool))
    if source is None:
        log.info("briefing.scout_baseline_empty", integration_id=integration.integration_id)
        return []
    return read_records(integration, [source], values)
