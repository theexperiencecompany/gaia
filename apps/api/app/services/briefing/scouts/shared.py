"""Whether a learned watch may be shared by every user of its integration, or is its learner's alone.

A watch is shared only when its calls carry nothing read from the learner's own data: no arg
the learn run copied from an id an earlier call returned (their team, project or channel), and
none that is their own identity. Placeholders and plain words ("me", "open") are anyone's.
A watch stored before recipes kept no record of its learn's calls, so there an arg under an
id-like key (team_id, channelId) counts as read from the learner's data.
"""

from collections.abc import Iterator, Sequence
import re

from app.models.playbook_models import ForEachStep, ToolStep, is_ask_slot, is_time_slot
from app.services.briefing.scouts.freeze import LearnCall
from app.services.workflow.playbook.evaluator import PlaybookUser
from app.services.workflow.playbook.placeholders import PLACEHOLDER_TOKEN

#: A result key that names an id an app hands out per account: id, team_id, channelId, key, slug.
_ID_KEY = re.compile(r"(^|_)(id|key|uuid|slug|email|login|username)$|[a-z](Id|Key)$", re.IGNORECASE)


def _literals(value: object) -> Iterator[str]:
    """Yield every plain value an arg holds, as text: never a placeholder or a slot."""
    if is_ask_slot(value) or is_time_slot(value):
        return
    if isinstance(value, str):
        if not PLACEHOLDER_TOKEN.search(value):
            yield value
    elif isinstance(value, bool):
        return
    elif isinstance(value, int | float):
        yield str(value)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _literals(item)
    elif isinstance(value, list):
        for item in value:
            yield from _literals(item)


def _ids(value: object, key: str = "") -> Iterator[str]:
    """Yield every value a result holds under an id-like key, as text."""
    if isinstance(value, dict):
        for name, item in value.items():
            yield from _ids(item, str(name))
    elif isinstance(value, list):
        for item in value:
            yield from _ids(item, key)
    elif isinstance(value, str | int) and not isinstance(value, bool) and _ID_KEY.search(key):
        yield str(value)


def _carries(steps: Sequence[ToolStep | ForEachStep], own: set[str]) -> bool:
    """Whether any step arg holds one of the learner's own values."""
    return any(
        literal.casefold() in own
        for step in steps
        for value in step.args.values()
        for literal in _literals(value)
    )


def _identity(user: PlaybookUser) -> set[str]:
    return {value.casefold() for value in (user.email, user.name) if value}


def is_shared(
    steps: Sequence[ToolStep | ForEachStep], calls: Sequence[LearnCall], user: PlaybookUser
) -> bool:
    """Whether no step arg is an id the run's calls returned or the learner's own identity."""
    returned = {value.casefold() for call in calls for value in _ids(call.result)}
    return not _carries(steps, _identity(user) | returned)


def is_shared_stored(steps: Sequence[ToolStep | ForEachStep], user: PlaybookUser) -> bool:
    """Whether a watch stored before recipes is shared; its learn's calls are gone, so an arg is an id by its own key."""
    named = {value.casefold() for step in steps for value in _ids(step.args)}
    return not _carries(steps, _identity(user) | named)
