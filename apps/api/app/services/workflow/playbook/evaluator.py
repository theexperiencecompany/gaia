"""Resolve a playbook step's $placeholders against the run that is happening.

Pure: given a value and a RunContext, produce the value the tool is actually
called with. No I/O, no eval, no dynamic code — the vocabulary is a closed
table matched by one scanner, so an argument a playbook author writes can
only ever become data.

The one asymmetry worth knowing: the current run is addressed by step id
($steps.<id>) and the previous run by TOOL NAME ($last_run.<TOOL>), because
the run before a playbook's first replay was agentic and has no step ids at
all — so a $last_run naming a tool the previous run never called is None
rather than an error. Every other miss — a $last_run path absent from what
that tool did return, an unresolvable $steps / $trigger / $user — means the
playbook no longer matches reality and must fail loudly instead of calling a
tool with a hole in it.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import json
import re

from pydantic import ValidationError

from app.models.playbook_models import (
    ASK_KEY,
    TIME_KEY,
    AskKind,
    ForEachStep,
    LocatedAsk,
    PickStep,
    PlaybookAskFill,
    PlaybookStep,
    TimeSlot,
    ask_slot_key,
    is_ask_slot,
    is_time_slot,
)
from app.models.workflow_execution_models import RECORD_CUT_MARKER, RecordedCall, parse_result
from app.services.workflow.playbook.placeholders import (
    OFFSET_UNITS,
    PLACEHOLDER_TOKEN,
    placeholder_tokens,
)
from app.services.workflow.playbook.time_layouts import render_iso, renders_in_utc
from app.utils.errors import AppError
from app.utils.narrowing import is_str_mapping

#: The only fields ``$user`` exposes.
_USER_FIELDS = ("email", "name", "timezone")

#: Addresses the file a step offloaded its result to, rather than the result.
#: Public so the validator can exempt it: the offload file exists only at
#: replay, so checking it against the authoring run's result would refuse it.
STEP_FILE_FIELD = "file"


@dataclass
class PlaceholderError(AppError):
    """A placeholder this run cannot resolve, named so the failure says which one.

    Raised for $steps / $trigger / $user, and for an ask slot no
    model wrote: every one of them addresses something this run was supposed to
    have, so a miss means the playbook is stale and the run must stop rather
    than proceed with a gap.
    """


@dataclass(frozen=True, slots=True)
class PlaybookUser:
    """The user fields a playbook may address."""

    email: str
    name: str
    timezone: str


@dataclass(frozen=True, slots=True)
class StepResult:
    """What one executed step leaves behind for the steps after it.

    value is the tool's result parsed as JSON when it is JSON, and the raw
    string otherwise. file is the workspace path when the tool offloaded its
    result instead of returning it inline.
    """

    value: object
    file: str | None = None


#: Marks "this step is not inside a for_each". Distinct from None, which is a
#: value an element can legitimately have.
NO_ITEM = object()


@dataclass(frozen=True, slots=True)
class RunContext:
    """Everything a placeholder may be resolved against."""

    user: PlaybookUser
    #: Timezone-aware, in the task's own zone — ``$now``/``$today`` are the
    #: user's clock, not the worker's.
    now: datetime
    trigger: Mapping[str, object] = field(default_factory=dict)
    #: Empty until steps run; defaulted so construction sites carry no dead
    #: placeholder arguments.
    steps: Mapping[str, StepResult] = field(default_factory=dict)
    #: Previous run's results keyed by TOOL NAME (see the module docstring).
    last_run: Mapping[str, object] = field(default_factory=dict)
    #: What the mid-run model calls wrote, keyed the way ``ask_slot_key`` spells
    #: a slot's address. Read by ``fill_ask_slots``, never by ``resolve_value``.
    asks: "AskAnswers" = field(default_factory=lambda: AskAnswers())
    #: The element a ``for_each`` step is currently on, or ``NO_ITEM`` outside
    #: one. A sentinel rather than ``None``: a list holding a genuine null must
    #: still resolve ``$item`` to it, not report the step is not a loop.
    item: object = field(default=NO_ITEM)


def last_run_index(trace: Sequence[RecordedCall]) -> dict[str, object]:
    """Return the previous run's results keyed by tool name, most recent call winning.

    A tool called several times in one run resolves to its LAST result, which is
    what a cursor placeholder ($last_run.GMAIL_FETCH_MESSAGES.next_page)
    wants: where the run finished, not where it started.
    """
    index: dict[str, object] = {}
    for call in trace:
        index[call.tool_name] = parse_result(call.result_digest)
    return index


class AskAnswers:
    """Every answer the run's ask calls have written, by the key of the slot it fills.

    One table for both kinds of answer, typed at the edge: record refuses an
    answer for a slot that was not asked and an answer of the wrong kind for the
    slot it names, and the two readers raise when the slot was never written.
    Nothing here is a bare dict lookup, because the last time it was, a skipped
    slot became an empty string inside a real tool argument.
    """

    def __init__(self) -> None:
        self._texts: dict[str, str] = {}
        self._items: dict[str, list[str]] = {}

    def record(self, fill: PlaybookAskFill, asked: Sequence[LocatedAsk]) -> None:
        """Keep what one ask call wrote, checked against the slots it was asked for.

        Accumulates, never replaces: an earlier step's answers are still part of
        the arguments its record shows, and the narration reads them all.
        """
        expected = {ask.key: ask.kind for ask in asked}
        for answer in fill.asks:
            kind = expected.get(answer.name)
            if kind is None:
                raise PlaceholderError(
                    message=f"{answer.name} is not a slot this step asked for",
                    why="the ask call answered a slot that was not listed",
                    fix="answer exactly the slots listed, keyed as they are listed",
                )
            if answer.is_items is not (kind is AskKind.ITEMS):
                wanted, given = ("text", "items") if answer.is_items else ("items", "text")
                raise PlaceholderError(
                    message=f"{answer.name} was answered with {given}, not {wanted}",
                    why="a for_each source takes items and any other slot takes text",
                    fix=f"answer {answer.name} with {wanted}",
                )
            if kind is AskKind.ITEMS:
                # ``kind`` is ITEMS only when items were given; an empty list is
                # "nothing qualifies today", which the loop runs zero times over.
                self._items[answer.name] = list(answer.items or [])
            else:
                self._texts[answer.name] = answer.text

    def unwritten(self, asked: Sequence[LocatedAsk]) -> list[str]:
        """Return the asked slots no answer covered, for the warning that names them."""
        return sorted(
            ask.key for ask in asked if ask.key not in self._texts and ask.key not in self._items
        )

    def text(self, key: str) -> str:
        if key not in self._texts:
            raise PlaceholderError(
                message=f"{key} was never written",
                why="the run's ask call produced no text for that slot",
                fix="write one entry per slot listed, keyed exactly as the slot is listed",
            )
        return self._texts[key]

    def items(self, key: str) -> list[str]:
        if key not in self._items:
            raise PlaceholderError(
                message=f"{key} was never written",
                why="the run's ask call produced no items for that for_each slot",
                fix="answer the for_each slot with items, keyed exactly as the slot is listed",
            )
        return self._items[key]

    def render(self) -> str:
        """Return the answers as the end-of-run call reads them.

        A for_each source's answer is the list of elements the step then ran
        over. The narration sees each element's call in completed; this is
        where it sees that those were a selection, and what the selection was.
        """
        if not self._texts and not self._items:
            return "none"
        lines = [f"- {key}: {text}" for key, text in self._texts.items()]
        lines.extend(
            f"- {key}: picked {len(picked)}: {', '.join(picked)}"
            for key, picked in self._items.items()
        )
        return "\n".join(lines)


def steps_read(step: PlaybookStep) -> set[str]:
    """Return the ids of the earlier steps whose results this one reads."""
    if isinstance(step, PickStep):
        values: list[object] = [step.options]
    else:
        values = [step.args, step.when]
        if isinstance(step, ForEachStep):
            values.append(step.for_each)
    return {
        match.group("path").removeprefix(".").partition(".")[0]
        for value in values
        for match in placeholder_tokens(value)
        if match.group("root") == "steps"
    }


def fill_ask_slots(
    args: Mapping[str, object], asks: AskAnswers, key_prefix: str
) -> dict[str, object]:
    """Return one step's arguments with every inline ask slot replaced by its written text.

    A separate pass ahead of resolve_args: a slot becomes an ordinary string
    first, then is scanned for placeholders like any other value, keeping
    $ask a value in the grammar rather than a second grammar of its own.
    key_prefix is the step's id (its tool name when it has none).
    """
    return {
        str(key): _fill_value(value, asks, key_prefix, (str(key),)) for key, value in args.items()
    }


def _fill_value(
    value: object, asks: AskAnswers, prefix: str, path: tuple[str | int, ...]
) -> object:
    if is_ask_slot(value):
        return asks.text(ask_slot_key(prefix, path))
    if isinstance(value, Mapping):
        return {
            str(key): _fill_value(item, asks, prefix, (*path, str(key)))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_fill_value(item, asks, prefix, (*path, index)) for index, item in enumerate(value)]
    return value


def resolve_args(args: Mapping[str, object], context: RunContext) -> dict[str, object]:
    """One step's arguments with every placeholder resolved.

    An argument that IS a placeholder and resolves to None (a $last_run
    with no history behind it) is left out, so the tool's own default applies
    rather than a null reaching a parameter that does not accept one. A literal
    null, and a null inside a nested value, are kept as written.
    """
    resolved: dict[str, object] = {}
    for key, value in args.items():
        item = resolve_value(value, context)
        if item is None and isinstance(value, str) and PLACEHOLDER_TOKEN.fullmatch(value):
            continue
        if _carries_cut_value(item):
            # A recorded string cut to fit the record (a page token, a long id)
            # is not the value; sending the stub would page from nowhere. The
            # whole argument is scanned since the stub is just as wrong nested.
            raise PlaceholderError(
                f"{key}: the recorded value was cut when it was stored and cannot be replayed"
            )
        resolved[key] = item
    return resolved


def _carries_cut_value(value: object) -> bool:
    """Whether a resolved argument holds a string that was cut when recorded.

    The marker is searched for rather than matched at the end, because a cut
    value interpolated into a longer string (page=<cut>&limit=50) carries the
    stub in the middle and is no more replayable there than on its own.
    """
    if isinstance(value, str):
        return RECORD_CUT_MARKER in value
    if isinstance(value, Mapping):
        return any(_carries_cut_value(item) for item in value.values())
    if isinstance(value, list):
        return any(_carries_cut_value(item) for item in value)
    return False


def resolve_value(value: object, context: RunContext) -> object:
    """Resolve one value, descending into lists and mappings.

    A whole-value placeholder keeps the resolved value's real type (so
    max_results: $steps.x.count stays an int); a placeholder embedded in a
    larger string is interpolated into it.
    """
    if is_ask_slot(value):
        # fill_ask_slots runs first and leaves none behind, so reaching one here
        # means a step was resolved without being filled — its slot dict must
        # not be sent as an argument in place of the model's written text.
        raise PlaceholderError(
            message=f"an {ASK_KEY} slot was not filled before resolution",
            why="the run resolved this step's arguments without first filling its ask slots",
            fix="fill the step's ask slots before resolving its arguments",
        )
    if is_time_slot(value):
        return _render_time_slot(_stored_time_slot(value), context.now)
    if isinstance(value, Mapping):
        return {str(key): resolve_value(item, context) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_value(item, context) for item in value]
    if not isinstance(value, str) or "$" not in value:
        return value

    whole = PLACEHOLDER_TOKEN.fullmatch(value)
    if whole is not None:
        return _resolve_token(whole, context)
    return PLACEHOLDER_TOKEN.sub(lambda match: _render(_resolve_token(match, context)), value)


def _not_a_time(placeholder: object) -> PlaceholderError:
    return PlaceholderError(
        message=f"{placeholder} is not a time placeholder",
        why=f"{TIME_KEY} takes $now or $today with an optional offset and clock",
        fix="write the time as $today + 1d 09:00 or similar",
    )


def _stored_time_slot(value: Mapping[str, object]) -> TimeSlot:
    # A playbook stored before the grammar tightened still reaches a replay.
    try:
        return TimeSlot.model_validate(value)
    except ValidationError as unreadable:
        raise _not_a_time(repr(value.get(TIME_KEY))) from unreadable


def _render_time_slot(slot: TimeSlot, now: datetime) -> str:
    """Return the slot's instant in its layout.

    The model validator already refuses any placeholder that is not a time,
    so the raise here restates that same contract for a slot built around it.
    """
    match = PLACEHOLDER_TOKEN.fullmatch(slot.placeholder)
    if match is None:
        raise _not_a_time(slot.placeholder)
    return _in_layout(_resolve_moment(match, now), slot.format)


def _in_layout(moment: datetime, layout: str) -> str:
    return (moment.astimezone(UTC) if renders_in_utc(layout) else moment).strftime(layout)


def _resolve_token(match: re.Match[str], context: RunContext) -> object:
    token = match.group(0)
    root = match.group("root")
    path = match.group("path").lstrip(".")
    sign = match.group("sign")

    if root in ("now", "today"):
        if path:
            raise PlaceholderError(
                message=f"{token} is not a placeholder: ${root} takes no fields",
                why=f"${root} resolves to a time, so it has nothing to address under it",
                fix=f"write ${root} on its own, optionally with an offset like ${root} + 1d",
            )
        return _resolve_time(match, context.now)

    if sign is not None:
        raise PlaceholderError(
            message=f"{token} applies a time offset to ${root}",
            why="only $now and $today take an offset",
            fix=f"drop the offset from ${root}",
        )

    if root == "user":
        return _resolve_user(token, path, context.user)
    if root == "trigger":
        return _resolve_required(token, context.trigger, path, "the trigger payload")
    if root == "steps":
        return resolve_step(token, path, context.steps)
    if root == "item":
        return resolve_item(token, path, context.item)
    return _resolve_last_run(token, path, context.last_run)


def _resolve_moment(match: re.Match[str], now: datetime) -> datetime:
    """Return the instant a time token names: the root, moved by its offset, at its clock.

    $today is the start of the user's day, so a time written from it says midnight.
    """
    if match.group("root") == "today":
        now = now.replace(hour=0, minute=0, second=0, microsecond=0)
    moment = now
    unit, amount = match.group("unit"), match.group("amount")
    if unit is not None and amount is not None:
        offset = timedelta(**{OFFSET_UNITS[unit]: int(amount)})
        moment = now - offset if match.group("sign") == "-" else now + offset
    clock = match.group("clock")
    if clock is not None:
        hour, minute, second = (*clock.split(":"), "0")[:3]
        moment = moment.replace(
            hour=int(hour), minute=int(minute), second=int(second), microsecond=0
        )
    return moment


def _resolve_time(match: re.Match[str], now: datetime) -> str:
    # Seconds, not microseconds: some APIs reject the longer form as not RFC 3339.
    # A clock makes a date a datetime: "tomorrow at nine" is an instant.
    moment = _resolve_moment(match, now)
    if (layout := match.group("layout")) is not None:
        return _in_layout(moment, layout)
    date_only = match.group("root") == "today" and match.group("clock") is None
    return render_iso(moment, date_only=date_only)


def _resolve_user(token: str, path: str, user: PlaybookUser) -> str:
    fields: dict[str, str] = {
        "email": user.email,
        "name": user.name,
        "timezone": user.timezone,
    }
    if path not in fields:
        raise PlaceholderError(
            message=f"{token} addresses no user field",
            why=f"$user exposes {', '.join(_USER_FIELDS)} and nothing else",
            fix="address one of those fields",
        )
    value = fields[path]
    if not value:
        raise PlaceholderError(
            message=f"{token} is empty for this user",
            why=f"the user profile carries no {path}",
            fix=f"set a {path} on the profile, or stop addressing it from the playbook",
        )
    return value


def resolve_step(token: str, path: str, steps: Mapping[str, StepResult]) -> object:
    """One $steps.<id>.<path> reference against the results in hand.

    Public because the validator resolves the same references against the run
    that is AUTHORING the playbook, using the results that run already has. Two
    path walkers would be two answers to "does this reference resolve", and the
    validator's would be the one that never runs in production.
    """
    step_id, _, rest = path.partition(".")
    result = steps.get(step_id)
    if result is None:
        raise PlaceholderError(
            message=f"{token} points at a step that has not run",
            why=f"no earlier step in this replay is named {step_id!r}",
            fix="reference a step that runs before this one, or rewrite the playbook",
        )
    if rest == STEP_FILE_FIELD and result.file is not None:
        return result.file
    return _resolve_required(token, result.value, rest, f"step {step_id!r}'s result")


def resolve_item(token: str, path: str, item: object) -> object:
    """Return the element a for_each step is on, or the field of it the token names."""
    if item is NO_ITEM:
        raise PlaceholderError(
            message=f"{token} is only meaningful inside a for_each step",
            why="this step does not repeat, so there is no element for $item to address",
            fix="give the step a for_each, or address the value through $steps.<id>.<field>",
        )
    if not path:
        return item
    return _resolve_required(token, item, path, "the current for_each element")


def _resolve_last_run(token: str, path: str, last_run: Mapping[str, object]) -> object:
    """Return the previous run's value, or None when there is nothing to look back at.

    A tool the previous run never called is not an error — the run before a
    first replay was agentic, so the value may simply not exist yet. A tool it
    DID call whose result lacks the path is an error: the shape no longer
    matches what the tool returns.
    """
    tool_name, _, rest = path.partition(".")
    if tool_name not in last_run:
        return None
    recorded = last_run[tool_name]
    value, found = walk_path(recorded, rest)
    if found:
        return value
    raise PlaceholderError(
        message=f"{token} is not in what {tool_name} returned last run",
        why=(
            "that result was recorded as text, not JSON, so it has no fields to address"
            if isinstance(recorded, str)
            else "the previous run's result for that tool has no value at that path"
        ),
        fix="re-author the playbook against a run whose result has this shape",
    )


def _resolve_required(token: str, root: object, path: str, where: str) -> object:
    value, found = walk_path(root, path)
    if not found:
        raise PlaceholderError(
            message=f"{token} is not in {where}",
            why="the value the playbook expects to read is absent from what actually came back",
            fix="re-author the playbook against a run that produced this shape",
        )
    return value


def walk_path(root: object, path: str) -> tuple[object, bool]:
    """Follow a dotted path through mappings and lists. (value, found)."""
    current = root
    if not path:
        return current, True
    for part in path.split("."):
        if is_str_mapping(current):
            if part not in current:
                return None, False
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return None, False
    return current, True


def _render(value: object) -> str:
    """Return a resolved value as it reads inside a larger string.

    None renders as nothing rather than the word "None": it is either a
    $last_run with no history behind it or a recorded JSON null, and neither
    should reach a tool as the literal text.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    return json.dumps(value, default=str)
