"""Describe a gated call for its approval card: its action as one line and the few facts that matter.

Deterministic (no LLM in the gate's hot path). One description feeds the web and bot
cards, the reply classifier, the model-facing summary and the facts GAIA writes its
ask from (hil/notify.py), so every surface states the same facts. Dates read in the
user's zone, relative to now.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from string import Formatter

from pydantic import BaseModel

from app.agents.tools.core.shown_args import shown_args
from app.constants.hil_descriptions import (
    HIL_DESCRIPTION_MAX_DETAILS,
    HIL_DESCRIPTION_MAX_LIST_ITEMS,
    HIL_DESCRIPTION_VALUE_CHARS,
    HIL_FALLBACK_TITLE_KEYS,
    HIL_LISTED_ROLES,
    HIL_SENTENCE_ROLES,
    HIL_TOOL_DESCRIPTIONS,
    DetailField,
    DetailRole,
    ToolDescription,
)
from app.constants.tool_labels import clean_tool_slug
from app.models.hil_models import ApprovalDescription, ApprovalDetail
from app.services.hil.phrasing import capitalise, humanise_key, is_hidden_key, whole
from app.services.hil.when import UserClock, parse_moment, say_moment
from app.utils.general_utils import clip_text

_Scalar = str | int | float
# A field key "events[].summary" reads summary from every item of the events list.
_EACH = "[]."
_UNNAMED_FILE = "a file with no name"


class _FileArgument(BaseModel):
    """What a file argument says about itself; the calling model wrote it, so any value may be there."""

    name: object = None
    workspace_path: object = None
    url: object = None


@dataclass(frozen=True)
class _Fact:
    """One field's display values, before it becomes a sentence slot or a detail line."""

    label: str
    role: DetailRole
    items: tuple[str, ...]

    def detail(self) -> ApprovalDetail:
        if self.role in HIL_LISTED_ROLES:
            return ApprovalDetail(label=self.label, value=", ".join(map(whole, self.items)))
        text = " ".join(self.items)
        long_single = len(self.items) == 1 and len(text) > HIL_DESCRIPTION_VALUE_CHARS
        if self.role is DetailRole.CONTENT or long_single:
            return ApprovalDetail(label=self.label, value=_quote(whole(text)), expandable=True)
        return ApprovalDetail(label=self.label, value=_join(self.items))

    @property
    def needs_detail(self) -> bool:
        """Whether the sentence leaves the fact out, or cuts a list that must be read in full."""
        if self.role not in HIL_SENTENCE_ROLES:
            return True
        return self.role in HIL_LISTED_ROLES and _join(self.items) != ", ".join(self.items)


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
    shown = shown_args(args, validated=True)
    spec = _spec(tool_name, shown, integration_name)
    facts = _facts(spec, shown, clock)
    phrase = _phrase(spec, facts)
    if account:
        phrase += f" as {account}"
    details = [fact.detail() for fact in facts if fact.needs_detail]
    return ApprovalDescription(
        action=spec.action,
        headline=capitalise(phrase),
        details=(
            details if tool_name in HIL_TOOL_DESCRIPTIONS else details[:HIL_DESCRIPTION_MAX_DETAILS]
        ),
        changes=(
            []
            if amended_args is None
            else _changed(facts, _facts(spec, shown_args(amended_args, validated=True), clock))
        ),
    )


def readable_args(tool_name: str, args: Mapping[str, object]) -> dict[str, object]:
    """Return the arguments a person may read in full, credentials masked, without the ones only GAIA uses."""
    spec = HIL_TOOL_DESCRIPTIONS.get(tool_name)
    internal = spec.internal if spec is not None else frozenset[str]()
    shown = shown_args(args, validated=True)
    return {key: value for key, value in shown.items() if key not in internal}


def call_titles(tool_name: str, args: Mapping[str, object]) -> tuple[str, ...]:
    """Return the names the call gives what it acts on, as written: the workflow "Saturday run"."""
    fields = _spec(tool_name, args, None).fields
    # What a tool marks as the name, else its title: a browser step's title is the same on every form.
    return _named(args, [field for field in fields if field.names_it]) or _named(
        args, [field for field in fields if field.role is DetailRole.TITLE]
    )


def _named(args: Mapping[str, object], fields: Sequence[DetailField]) -> tuple[str, ...]:
    return tuple(item for field in fields for key in field.keys for item in _values(args, key))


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
            humanise_key(key),
            (key,),
            DetailRole.TITLE if key == title_key else DetailRole.OTHER,
        )
        for key in args
        if not is_hidden_key(key)
    )
    return ToolDescription(
        action=capitalise(f"{words}{place}"),
        phrase=(words, " {title}", place),
        fields=fields,
    )


def _facts(spec: ToolDescription, args: Mapping[str, object], clock: UserClock) -> list[_Fact]:
    facts: list[_Fact] = []
    for field in spec.fields:
        read = _file_names if field.role is DetailRole.FILES else _values
        items = [_say(item, field.role, clock) for key in field.keys for item in read(args, key)]
        if items:
            facts.append(_Fact(field.label, field.role, tuple(items)))
    return facts


def _say(item: str, role: DetailRole, clock: UserClock) -> str:
    """Humanise a date or time; content and file names are never read as one."""
    if role in (DetailRole.CONTENT, DetailRole.FILES):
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
    rows = _nested(args, list_key.split("."))
    if not isinstance(rows, list):
        return []
    return [item for row in rows for item in _items(_nested(row, sub_key.split(".")))]


def _file_names(args: Mapping[str, object], key: str) -> list[str]:
    """Name every file under a key, given as a path, a link, or an object holding either."""
    value = args.get(key)
    files = value if isinstance(value, list) else [value]
    return [_file_name(file) for file in files if file]


def _file_name(file: object) -> str:
    """Return a file's name, with where it comes from when the name does not say so."""
    if not isinstance(file, BaseModel | Mapping):
        return str(file)
    shown = _FileArgument.model_validate(file, from_attributes=True)
    source = shown.workspace_path or shown.url
    if shown.name and source and PurePosixPath(str(source)).name != shown.name:
        return f"{shown.name} ({source})"
    return str(shown.name or source or _UNNAMED_FILE)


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
