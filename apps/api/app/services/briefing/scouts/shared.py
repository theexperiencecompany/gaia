"""Whether a learned watch may be shared by every user of its integration, or is its learner's alone.

A watch is shared only when it is shape-only: nothing in its steps was read from the learner's
own data. No step arg is a literal that looks like an entity id (a channel, conversation, thread
or user id, a uuid, an email), none equals a value a call of the learn returned under an id or
person-name key, however the app wrapped its result, and none is the learner's own identity: their
GAIA email and name, or any identity value of their account on the app. No step id carries a
person's name either. Placeholders ($steps, $item, $user, $account, $since) and plain words ("me",
"open") are anyone's. A watch that cannot be made shape-only stays its learner's.
"""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
import re

from app.models.playbook_models import ForEachStep, ToolStep, is_ask_slot, is_time_slot
from app.services.workflow.playbook.evaluator import PlaybookUser
from app.services.workflow.playbook.placeholders import PLACEHOLDER_TOKEN

#: A result key that names an id an app hands out per account: id, team_id, channelId, key, slug.
_ID_KEY = re.compile(r"(^|_)(id|key|uuid|slug|email|login|username)$|[a-z](Id|Key)$", re.IGNORECASE)
#: A result key that names a person: real_name, display_name, displayName, handle.
_NAME_KEY = re.compile(
    r"(^|_)(real_name|display_name|full_name|first_name|last_name|given_name|family_name|nickname|handle)$"
    r"|[a-z](RealName|DisplayName|FullName|FirstName|LastName|GivenName|FamilyName)$",
    re.IGNORECASE,
)
#: A literal that is an entity id by its shape: one token of 8+ characters mixing letters and
#: digits (Slack C0123ABCD, a uuid, an ObjectId), or a bare number of 6+ digits (an issue id), or an email.
_ID_SHAPE = re.compile(
    r"^(?=[A-Za-z0-9_-]*[A-Za-z])(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{8,}$|^\d{6,}$|^[^@\s]+@[^@\s]+\.[^@\s]+$"
)
#: A key and its string value in a result an app returned as text rather than JSON.
_TEXT_PAIR = re.compile(r'"(?P<key>[A-Za-z_]+)"\s*:\s*"(?P<value>[^"]+)"')
#: A piece of a literal that could be an id: a query like "in:D04ABC123XY from:ada@x.com" holds two.
_TOKEN = re.compile(r"[^\s:,;/=()\"'?&]+")
#: Shortest own value looked for inside longer text: a shorter one ("u1") is noise.
_MIN_MENTION = 3
_WORD = re.compile(r"[A-Za-z0-9]{3,}")
_NO_PLACEHOLDER = "\x00"
#: $account.<key> and the scout's moments are anyone's: code fills them per user, per brief.
_SCOUT_PLACEHOLDER = re.compile(
    r"\$(?:account\.[A-Za-z0-9_]+|each\.[A-Za-z0-9_.-]+|since|now|in_7_days)(?:_(?:date|unix|ms))?"
)


@dataclass(frozen=True, slots=True)
class LearnCall:
    """One call a learn ran: the tool, the args it ran with and its answer."""

    tool_name: str
    args: Mapping[str, object]
    result: object


def _literals(value: object) -> Iterator[str]:
    """Yield every plain value an arg holds, as text: never a placeholder or a slot."""
    if is_ask_slot(value) or is_time_slot(value):
        return
    if isinstance(value, str):
        unplaced = _SCOUT_PLACEHOLDER.sub(
            _NO_PLACEHOLDER, PLACEHOLDER_TOKEN.sub(_NO_PLACEHOLDER, value)
        )
        yield from (piece.strip() for piece in unplaced.split(_NO_PLACEHOLDER) if piece.strip())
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


def _pairs(value: object, key: str = "") -> Iterator[tuple[str, str]]:
    """Yield every (key, scalar) a result holds, as text; a result that is text yields what looks like JSON in it."""
    if isinstance(value, dict):
        for name, item in value.items():
            yield from _pairs(item, str(name))
    elif isinstance(value, list):
        for item in value:
            yield from _pairs(item, key)
    elif isinstance(value, str):
        yield key, value
        yield from ((m.group("key"), m.group("value")) for m in _TEXT_PAIR.finditer(value))
    elif isinstance(value, int) and not isinstance(value, bool):
        yield key, str(value)


def _returned(calls: Sequence[LearnCall]) -> tuple[set[str], set[str]]:
    """Return the ids and the person names the run's calls returned, casefolded."""
    ids: set[str] = set()
    names: set[str] = set()
    for call in calls:
        for key, value in _pairs(call.result):
            if _ID_KEY.search(key):
                ids.add(value.casefold())
            elif _NAME_KEY.search(key):
                names.add(value.casefold())
    return ids, names


def _mentions(literal: str, own: set[str]) -> bool:
    """Whether the literal is, or holds as whole words, one of the learner's own values."""
    folded = literal.casefold()
    if folded in own:
        return True
    return any(
        len(value) >= _MIN_MENTION
        and re.search(rf"(?<![a-z0-9]){re.escape(value)}(?![a-z0-9])", folded)
        for value in own
    )


def _carries(steps: Sequence[ToolStep | ForEachStep], own: set[str]) -> bool:
    """Whether any step arg is an entity id by shape or mentions one of the learner's own values."""
    return any(
        _mentions(literal, own) or any(_ID_SHAPE.match(token) for token in _TOKEN.findall(literal))
        for step in steps
        for value in step.args.values()
        for literal in _literals(value)
    )


def _names_a_person(steps: Sequence[ToolStep | ForEachStep], names: set[str]) -> bool:
    """Whether a step id spells a word of someone's name or an id: a shape-only step id is generic."""
    people = {word for name in names for word in map(str.casefold, _WORD.findall(name))}
    return any(
        _ID_SHAPE.match(word) or word.casefold() in people
        for step in steps
        for word in _WORD.findall(step.id)
    )


def _identity(user: PlaybookUser, account: Mapping[str, str]) -> set[str]:
    """Return what names the learner: GAIA email and name, and every identity of their app account."""
    values = {user.email, user.email.split("@")[0], user.name, *user.name.split()}
    for value in account.values():
        values |= {value, value.split("@")[0]}
    return {value.casefold() for value in values if value}


def is_shared(
    steps: Sequence[ToolStep | ForEachStep],
    calls: Sequence[LearnCall],
    user: PlaybookUser,
    account: Mapping[str, str],
) -> bool:
    """Whether the steps are shape-only: the one rule for a recipe being every user's."""
    ids, names = _returned(calls)
    identity = _identity(user, account)
    names |= identity
    return not (_carries(steps, ids | names) or _names_a_person(steps, names))
