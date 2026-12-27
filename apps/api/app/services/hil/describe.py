"""Describe a gated call for its approval card: its action as one line and the few facts that matter.

Deterministic (no LLM in the gate's hot path). One description feeds the web and bot
cards, the reply classifier, the model-facing summary and the facts GAIA writes its
ask from (hil/notify.py), so every surface states the same facts. Dates read in the
user's zone, relative to now.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from string import Formatter
from typing import cast

from app.constants.hil_descriptions import (
    HIL_DESCRIPTION_MAX_DETAILS,
    HIL_DESCRIPTION_MAX_LIST_ITEMS,
    HIL_DESCRIPTION_VALUE_CHARS,
    HIL_FALLBACK_TITLE_KEYS,
    HIL_SENTENCE_ROLES,
    HIL_TOOL_DESCRIPTIONS,
    DetailField,
    DetailRole,
    ToolDescription,
)
from app.constants.tool_labels import clean_tool_slug
from app.models.hil_models import ApprovalDescription, ApprovalDetail
from app.services.hil.when import UserClock, parse_moment, say_moment
from app.utils.general_utils import clip_text

_Scalar = str | int | float
# A field key "events[].summary" reads summary from every item of the events list.
_EACH = "[]."


@dataclass(frozen=True)
class _Fact:
    """One field's display values, before it becomes a sentence slot or a detail line."""

    label: str
    role: DetailRole
    items: tuple[str, ...]

    def detail(self) -> ApprovalDetail:
        text = " ".join(self.items)
        long_single = len(self.items) == 1 and len(text) > HIL_DESCRIPTION_VALUE_CHARS
        if self.role is DetailRole.CONTENT or long_single:
            is_the_text = self.role is DetailRole.CONTENT and len(self.items) == 1
            return ApprovalDetail(
                label=self.label,
                value=_quote(_whole(text)),
                expandable=True,
                written=self.items[0] if is_the_text else None,
            )
        return ApprovalDetail(label=self.label, value=_join(self.items))


def describe_call(
    tool_name: str,
    args: Mapping[str, object],
    integration_name: str | None,
    account: str | None = None,
    amended_args: Mapping[str, object] | None = None,
    *,
    clock: UserClock,
) -> ApprovalDescription:
    """Describe one gated call; tools with no curated entry get a humanised fallback.

    amended_args is the call the user approved with a change; the facts that differ from it
    are the changes.
    """
    spec = _spec(tool_name, args, integration_name)
    facts = _facts(spec, args, clock)
    phrase = _phrase(spec, facts)
    if account:
        phrase += f" as {account}"
    details = [fact.detail() for fact in facts if fact.role not in HIL_SENTENCE_ROLES]
    return ApprovalDescription(
        action=spec.action,
        headline=_capitalise(phrase),
        to=_said_as(DetailRole.RECIPIENTS, facts),
        about=_said_as(DetailRole.TITLE, facts),
        details=(
            details if tool_name in HIL_TOOL_DESCRIPTIONS else details[:HIL_DESCRIPTION_MAX_DETAILS]
        ),
        changes=[] if amended_args is None else _changed(facts, _facts(spec, amended_args, clock)),
    )


def _said_as(role: DetailRole, facts: list[_Fact]) -> str | None:
    """Return what the call has in a role, as a reader would say it; None when it has nothing there."""
    return next((_join(fact.items) for fact in facts if fact.role is role and fact.items), None)


def call_titles(tool_name: str, args: Mapping[str, object]) -> tuple[str, ...]:
    """Return the names the call gives what it acts on, as written: the task "Saturday run"."""
    spec = _spec(tool_name, args, None)
    return tuple(
        item
        for field in spec.fields
        if field.role is DetailRole.TITLE
        for key in field.keys
        for item in _values(args, key)
    )


def with_words(tool_name: str, args: Mapping[str, object], words: str) -> dict[str, object] | None:
    """Return the call with words as the one text it puts in front of somebody; None when it has no one such text."""
    texts = [
        (key, row)
        for field in _spec(tool_name, args, None).fields
        if field.role is DetailRole.CONTENT
        for key in field.keys
        for row in _texts(args, key)
    ]
    if len(texts) != 1:
        return None
    [(key, row)] = texts
    if row is None:
        return {**args, key: words}
    list_key, sub_key = key.split(_EACH, 1)  # pragma: no mutate
    rows = list(cast("list[Mapping[str, object]]", args[list_key]))
    rows[row] = {**rows[row], sub_key: words}
    return {**args, list_key: rows}


def _texts(args: Mapping[str, object], key: str) -> list[int | None]:
    """Say where a key holds text: None for the argument itself, else each list item that has it."""
    if _EACH not in key:
        return [None] if isinstance(args.get(key), str) else []
    list_key, sub_key = key.split(_EACH, 1)  # pragma: no mutate
    rows = args.get(list_key)
    if not isinstance(rows, list):
        return []
    return [
        index
        for index, row in enumerate(rows)
        if isinstance(row, Mapping) and isinstance(row.get(sub_key), str)
    ]


def describe_action(tool_name: str, integration_name: str | None) -> str:
    """Name what a gated tool does, the same for every call of it: "Send an email"."""
    return _spec(tool_name, {}, integration_name).action


def _spec(
    tool_name: str, args: Mapping[str, object], integration_name: str | None
) -> ToolDescription:
    """Return the curated phrasing, or one built from the slug and arguments."""
    curated = HIL_TOOL_DESCRIPTIONS.get(tool_name)
    if curated is not None:
        return curated
    words = clean_tool_slug(tool_name, integration_name).lower()
    place = f" in {integration_name}" if integration_name else ""
    title_key = next((key for key in HIL_FALLBACK_TITLE_KEYS if _values(args, key)), None)
    fields = tuple(
        DetailField(
            _humanise_key(key),
            (key,),
            DetailRole.TITLE if key == title_key else DetailRole.OTHER,
        )
        for key in args
        if not _is_hidden_key(key)
    )
    return ToolDescription(
        action=_capitalise(f"{words}{place}"),
        phrase=(words, " {title}", place),
        fields=fields,
    )


def _facts(spec: ToolDescription, args: Mapping[str, object], clock: UserClock) -> list[_Fact]:
    facts: list[_Fact] = []
    for field in spec.fields:
        items = [
            field.words.get(item) or _say(item, field.role, clock)
            for key in field.keys
            for item in _values(args, key)
        ]
        is_coded = field.code is not None and any(map(field.code.fullmatch, items))
        if items:
            # The sentence says its date of everything the call makes, so each item must have one.
            is_of_some = field.role is DetailRole.WHEN and any(
                _is_left_out_of_a_row(args, key) for key in field.keys
            )
            role = DetailRole.OTHER if is_coded or is_of_some else field.role
            facts.append(_Fact(field.label, role, tuple(items)))
    return facts


def _say(item: str, role: DetailRole, clock: UserClock) -> str:
    """Humanise a date or time; content is never read as one."""
    if role is DetailRole.CONTENT:
        return item
    moment = parse_moment(item)
    return item if moment is None else say_moment(moment, clock)


def _phrase(spec: ToolDescription, facts: list[_Fact]) -> str:
    """Fill the sentence parts, leaving out any part whose slot has no value."""
    slots: dict[str, str] = {}
    for fact in facts:
        if fact.role in HIL_SENTENCE_ROLES:
            slot = _join(fact.items, quoted=fact.role is DetailRole.TITLE)
            slots.setdefault(fact.role.value, slot)
    parts: list[str] = []
    for part in spec.phrase:
        names = [name for _, name, _, _ in Formatter().parse(part) if name]
        if not names:
            parts.append(part)
        elif all(name in slots for name in names):
            parts.append(part.format_map(slots))
    return "".join(parts)


def _changed(facts: list[_Fact], before: list[_Fact]) -> list[ApprovalDetail]:
    """Return the facts whose value the change set or moved."""
    was = {fact.label: fact.detail().value for fact in before}
    return [fact.detail() for fact in facts if was.get(fact.label) != fact.detail().value]


def _values(args: Mapping[str, object], key: str) -> list[str]:
    """Read a key's display strings; events[].summary reads summary from each list item, a.b nested."""
    if _EACH not in key:
        return _items(_nested(args, key.split(".")))
    # The one key with []. (events[].summary) splits alike under rsplit or any maxsplit.
    list_key, sub_key = key.split(_EACH, 1)  # pragma: no mutate
    rows = args.get(list_key)
    if not isinstance(rows, list):
        return []
    return [item for row in rows for item in _items(_nested(row, sub_key.split(".")))]


def _is_left_out_of_a_row(args: Mapping[str, object], key: str) -> bool:
    """Whether a list the key reads from has an item with nothing under it."""
    if _EACH not in key:
        return False
    list_key, sub_key = key.split(_EACH, 1)  # pragma: no mutate
    rows = args.get(list_key)
    if not isinstance(rows, list):
        return False
    return not all(_items(_nested(row, sub_key.split("."))) for row in rows)


def _nested(value: object, path: list[str]) -> object:
    """Follow path through nested mappings; None when any step is missing."""
    for step in path:
        if not isinstance(value, Mapping):
            return None
        value = value.get(step)
    return value


def _items(value: object) -> list[str]:
    """Return a scalar or a list of scalars as display strings; nested, blank or false shows nothing."""
    if isinstance(value, bool):
        return ["Yes"] if value else []
    if isinstance(value, _Scalar) and str(value).strip():
        return [str(value).strip()]
    if isinstance(value, list):
        return [item for v in value if not isinstance(v, list | dict) for item in _items(v)]
    return []


def _is_hidden_key(key: str) -> bool:
    """Ids and timezone fields mean nothing to the person deciding."""
    lowered = key.lower()
    return lowered == "id" or lowered.endswith(("_id", "_ids", "_tz")) or "timezone" in lowered


def _join(items: tuple[str, ...] | list[str], quoted: bool = False) -> str:
    shown = [clip_text(item, HIL_DESCRIPTION_VALUE_CHARS) for item in items]
    if quoted:
        shown = [_quote(item) for item in shown]
    if len(shown) <= HIL_DESCRIPTION_MAX_LIST_ITEMS:
        return ", ".join(shown)
    rest = len(shown) - HIL_DESCRIPTION_MAX_LIST_ITEMS
    return f"{', '.join(shown[:HIL_DESCRIPTION_MAX_LIST_ITEMS])} and {rest} more"


def _quote(text: str) -> str:
    return f"“{text}”"


def _whole(text: str) -> str:
    """Return long text on one line and uncut: the user approves what it says, so every surface gets all of it."""
    return " ".join(text.split())


def _humanise_key(key: str) -> str:
    return key.replace("_", " ").strip().capitalize()


def _capitalise(text: str) -> str:
    return text[:1].upper() + text[1:]
