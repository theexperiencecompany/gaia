"""The one reader of a scout call's answer: structured content, JSON, text lines, and figures.

Every answer a scout reads, at learn and at replay, goes through here. A JSON document (an MCP
tool's structured content reaches GAIA as one) is read as is; text is read as records: a block of
"Key: value" lines is one record, an "A: x | B: y" line is one, and a "- " bullet is one. A
record is read by a source's paths into a signal. One malformed item never costs the app its
other items: an item missing its id or title is skipped and counted, and an optional field that
cannot be read is left empty. Only an answer where no item reads at all, or whose items are not
a list, means the shape the scout learned has moved; that raises PlaceholderError.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
import math
import re
from typing import cast
from urllib.parse import urlsplit

from pydantic import TypeAdapter, ValidationError

from app.constants.scouts import (
    API_HOST_LABEL,
    ARCHIVED_KEY,
    PERSON_ID_KEYS,
    PERSON_NAME_KEYS,
    PROSE_TITLE_CHARS,
    READER_CREATED_KEYS,
    READER_DUE_KEYS,
    READER_ID_KEYS,
    READER_PEOPLE_KEYS,
    READER_STATE_KEYS,
    READER_TITLE_KEYS,
    READER_UPDATED_KEYS,
    READER_URL_KEYS,
    SCOUT_SIGNAL_CEILING,
)
from app.models.scout_models import Signal, SignalFields, SignalSource
from app.models.workflow_execution_models import parse_result
from app.services.briefing.scouts.tools import ScoutIntegration
from app.services.workflow.playbook.evaluator import (
    PlaceholderError,
    StepResult,
    resolve_item,
    resolve_step,
    walk_path,
)
from app.utils.narrowing import is_json_array, is_str_mapping
from shared.py.wide_events import log

_DATETIME = TypeAdapter(datetime)
#: "Key: value", the key a few words: "Due date: Friday", never a sentence with a colon in it.
_KEY_VALUE = re.compile(r"^\s*(?P<key>[A-Za-z][A-Za-z0-9 _.-]{0,40}?)\s*:\s+(?P<value>\S.*)$")
_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+(?P<text>\S.*)$")
_PIPE = " | "
#: A markdown heading starts one prose unit (a meeting, a brand); a blank line ends a paragraph.
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(?P<title>\S.*)$")
_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
_MIN_PROSE_UNITS = 2
#: A markup tag's name, its attributes; tags inside an element's body are dropped from its text.
_OPEN_TAG = re.compile(r"<([A-Za-z][\w-]*)[\s>]")
_ATTRIBUTE = re.compile(r'(?<![\w-])([\w-]+)="([^"]*)"')
_TAGS = re.compile(r"<[^>]+>")
_KEY_WORD = re.compile(r"[A-Za-z0-9]+")
#: "12 / 50" (a count of a limit) and "34%" in text are figures.
_RATIO = re.compile(r"^\s*(?P<part>-?\d+(?:\.\d+)?)\s*/\s*(?P<whole>\d+(?:\.\d+)?)\s*$")
_PERCENT = re.compile(r"^\s*(?P<value>-?\d+(?:\.\d+)?)\s*%\s*$")
_NUMBER = re.compile(r"^\s*-?\d+(?:\.\d+)?\s*$")
_PERCENT_SUFFIX = "_percent"
_WHOLE = 100


def _shape_error(what: str, value: object) -> PlaceholderError:
    return PlaceholderError(
        message=f"{what} is a {type(value).__name__}, not the value the scout learned",
        why="the app's result no longer has the shape the scout froze",
        fix="relearn the scout against the app's current results",
    )


def _key(text: str) -> str:
    """Name a text key the way a JSON one reads: "Due date" is due_date."""
    # cast: the pattern has no groups, so findall returns the matched strings.
    words = cast("list[str]", _KEY_WORD.findall(text))
    return "_".join(word.lower() for word in words)


def _pairs(line: str) -> dict[str, object] | None:
    """Read a line of "A: x | B: y" pairs, or one "Key: value"; None when it is neither."""
    pairs: dict[str, object] = {}
    for part in line.split(_PIPE):
        match = _KEY_VALUE.match(part)
        if match is None:
            return None
        pairs[_key(match.group("key"))] = match.group("value").strip()
    return pairs


def text_records(text: str) -> list[dict[str, object]]:
    """Read text as records: a block of Key: value lines, an A: x | B: y line, or a bullet each."""
    records: list[dict[str, object]] = []
    block: dict[str, object] = {}
    for line in [*text.splitlines(), ""]:
        if not line.strip():
            if block:
                records.append(block)
            block = {}
            continue
        bullet = _BULLET.match(line)
        body = bullet.group("text") if bullet else line
        pairs = _pairs(body)
        if bullet is not None or (pairs is not None and len(pairs) > 1):
            if block:
                records.append(block)
            block = {}
            records.append(pairs if pairs is not None and len(pairs) > 1 else {"title": body})
            continue
        if pairs is not None:
            block |= pairs
    return records


def _tag_records(text: str) -> list[dict[str, object]]:
    """Read markup units (Granola's <meeting title="..."> elements) as one record each.

    The tag that repeats most and names its units (a title, a name, or text of its own) is the unit.
    """
    by_tag: dict[str, list[dict[str, object]]] = {}
    named: set[str] = set()
    for tag in dict.fromkeys(_OPEN_TAG.findall(text)):
        element_of = re.compile(
            rf"<{re.escape(tag)}(?P<attrs>(?:\s+[\w-]+=\"[^\"]*\")*)\s*>(?P<body>.*?)</{re.escape(tag)}>",
            re.S,
        )
        for element in element_of.finditer(text):
            record: dict[str, object] = {
                _key(k): v for k, v in _ATTRIBUTE.findall(element.group("attrs"))
            }
            has_name = "title" in record or "name" in record
            inner = " ".join(_TAGS.sub(" ", element.group("body")).split())
            if inner:
                record["text"] = inner
            if not has_name and inner:
                record["title"] = inner[:PROSE_TITLE_CHARS]
            if _readable_keys(record):
                by_tag.setdefault(tag, []).append(record)
                if has_name:
                    named.add(tag)
    # One element with no name of its own is a wrapper or a message ("no accessible meetings"), not a unit.
    units = [records for tag, records in by_tag.items() if len(records) > 1 or tag in named]
    return max(units, key=len) if units else []


def prose_records(text: str) -> list[dict[str, object]]:
    """Read prose as one record per unit: each markup element, else each heading's section, else each paragraph.

    A single paragraph is no list of things (an error, a sentence) and reads as no record.
    """
    tagged = _tag_records(text)
    if tagged:
        return tagged
    sections: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        heading = _HEADING.match(line)
        if heading is not None:
            sections.append((heading.group("title").strip(), []))
        elif sections and line.strip():
            sections[-1][1].append(line.strip())
    if sections:
        return [{"title": title, "text": " ".join(lines)} for title, lines in sections]
    paragraphs = [p.strip() for p in _PARAGRAPH_BREAK.split(text) if p.strip()]
    if len(paragraphs) < _MIN_PROSE_UNITS:
        return []
    return [
        {"title": p.splitlines()[0][:PROSE_TITLE_CHARS], "text": " ".join(p.split())}
        for p in paragraphs
    ]


def answer_of(value: object) -> object:
    """Return a call's answer as data: a JSON document as itself, readable text as its records.

    Text that holds no record (an error, a sentence) stays text, so a caller can tell it apart.
    """
    if not isinstance(value, str):
        return value
    parsed = parse_result(value)
    if not isinstance(parsed, str):
        return parsed
    records = text_records(value)
    if not any(_readable_keys(r) for r in records):
        records = prose_records(value)
    return _with_ids(records) if any(_readable_keys(r) for r in records) else value


def _text(value: object) -> str | None:
    """Return a scalar as non-empty text, or None when it is not one."""
    if isinstance(value, str | int | float) and not isinstance(value, bool):
        return str(value) or None
    return None


def figure_of(value: object) -> float | None:
    """Read a finite figure: a number, a numeric string, a "part / whole" count or an "n%" percent."""
    figure = _unchecked_figure(value)
    return figure if figure is not None and math.isfinite(figure) else None


def _unchecked_figure(value: object) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str):
        return None
    for pattern, group in ((_NUMBER, 0), (_PERCENT, "value"), (_RATIO, "part")):
        match = pattern.match(value)
        if match is not None:
            return float(match.group(group))
    return None


def figures_of(label: str, value: object) -> dict[str, float]:
    """Return a value's figures under its label: "12 / 50" is the 12 and its 24 percent."""
    figure = figure_of(value)
    if figure is None:
        return {}
    found = {label: figure}
    ratio = _RATIO.match(value) if isinstance(value, str) else None
    if ratio is not None and float(ratio.group("whole")):
        part, whole = float(ratio.group("part")), float(ratio.group("whole"))
        found[label + _PERCENT_SUFFIX] = round(part / whole * _WHOLE, 1)
    elif isinstance(value, str) and _PERCENT.match(value):
        found = {label + _PERCENT_SUFFIX: figure}
    return found


@dataclass
class _Item:
    """One item being read, and the optional fields it held that could not be read."""

    value: object
    unread: list[str] = field(default_factory=list)

    def required(self, token: str, path: str, what: str) -> str:
        raw = resolve_item(token, path, self.value)
        text = _text(raw)
        if text is None:
            raise _shape_error(what, raw)
        return text

    def optional(self, path: str | None) -> object:
        """Return an optional field's value; None when the item has no such field or it is empty."""
        if path is None:
            return None
        value, _found = walk_path(self.value, path)
        return None if value == "" else value

    def text(self, path: str | None, what: str) -> str | None:
        raw = self.optional(path)
        text = _text(raw)
        if raw is not None and text is None:
            self.unread.append(what)
        return text

    def page(self, path: str | None) -> str | None:
        """Return the item's link when a person can open it; an app's API endpoint reads as unread."""
        url = self.text(path, "url")
        page = page_url(url)
        if url is not None and page is None:
            self.unread.append("url")
        return page

    def moment(self, path: str | None, what: str) -> datetime | None:
        raw = self.optional(path)
        if raw is None:
            return None
        try:
            moment = _DATETIME.validate_python(raw)
        except ValidationError:
            self.unread.append(what)
            return None
        return moment if moment.tzinfo else moment.replace(tzinfo=UTC)

    def amount(self, path: str | None) -> float | None:
        """Return a figure as a number; a numeric string reads as its number."""
        raw = self.optional(path)
        if raw is None:
            return None
        figure = figure_of(raw)
        if figure is None:
            self.unread.append("amount")
        return figure

    def figures(self, paths: Mapping[str, str]) -> dict[str, float]:
        """Return each labelled figure the item holds; one that is no figure reads as unread."""
        found: dict[str, float] = {}
        for label, path in paths.items():
            raw = self.optional(path)
            read = figures_of(label, raw)
            if raw is not None and not read:
                self.unread.append(f"figure {label}")
            found |= read
        return found

    def state(self, path: str | None) -> str | None:
        """Return a status as text; a flag reads as its field and value, e.g. checked: false."""
        raw = self.optional(path)
        if path is not None and isinstance(raw, bool):
            return f"{path.split('.')[-1]}: {'true' if raw else 'false'}"
        return self.text(path, "state")

    def people(self, path: str | None, handles: frozenset[str]) -> tuple[list[str], list[str]]:
        """Return each person's name, and the names of those who are the user by their handles."""
        raw = self.optional(path)
        if raw is None:
            return [], []
        named = [(person, _person(person)) for person in (raw if isinstance(raw, list) else [raw])]
        if any(name is None for _, name in named):
            self.unread.append("people")
        people = [name for _, name in named if name is not None]
        you = [name for person, name in named if name is not None and is_the_user(person, handles)]
        return people, you


def page_url(url: str | None) -> str | None:
    """Return url when a person can open it as a page; None for an app's API endpoint."""
    if url is None or urlsplit(url).netloc.split(".")[0] == API_HOST_LABEL:
        return None
    return url


def is_the_user(person: object, handles: frozenset[str]) -> bool:
    """Say whether an app's person, a handle or an object, carries one of the user's own handles.

    An object is matched on its identity fields only: a display name is free text any
    teammate can set to the user's handle.
    """
    if isinstance(person, Mapping):
        return any(
            isinstance(value, str) and value.casefold() in handles
            for value in (person.get(key) for key in PERSON_ID_KEYS)
        )
    return isinstance(person, str) and person.casefold() in handles


def _person(value: object) -> str | None:
    if isinstance(value, str):
        return value or None
    if isinstance(value, Mapping):
        for key in PERSON_NAME_KEYS:
            name = value.get(key)
            if isinstance(name, str) and name:
                return name
    return None


def _signal(integration: ScoutIntegration, source: SignalSource, item: _Item) -> Signal:
    fields = source.fields
    token = f"$steps.{source.step_id}"
    amount = item.amount(fields.amount)
    people, you = item.people(fields.people, integration.handles)
    due_at = item.moment(fields.due_at, "due_at")
    return Signal(
        integration_id=integration.integration_id,
        app=integration.name,
        external_id=item.required(token, fields.external_id, "external_id"),
        kind=source.kind,
        title=item.required(token, fields.title, "title"),
        due_at=due_at,
        due_label=source.due_label if due_at is not None else None,
        people=people,
        people_role=fields.people_role,
        people_you=you,
        url=item.page(fields.url),
        state=item.state(fields.state),
        amount=amount,
        amount_unit=source.amount_unit if amount is not None else None,
        figures=item.figures(fields.figures),
        text=item.text(fields.text, "text"),
        author=_person(item.optional(fields.author)),
        created_at=item.moment(fields.created_at, "created_at"),
        updated_at=item.moment(fields.updated_at, "updated_at"),
        thread=_thread(item.optional(fields.thread)),
    )


def _account_signal(
    integration: ScoutIntegration, source: SignalSource, answer: object
) -> list[Signal]:
    """Read an answer's own figures (an account's usage) as one record named by its step."""
    item = _Item(answer)
    figures = item.figures(source.fields.figures)
    if not figures:
        return []
    return [
        Signal(
            integration_id=integration.integration_id,
            app=integration.name,
            external_id=source.step_id,
            kind=source.kind,
            title=source.kind,
            figures=figures,
        )
    ]


def _thread(value: object) -> str | None:
    """Return the thread an item names as text: a channel id, a conversation key; None for none."""
    if isinstance(value, str | int) and not isinstance(value, bool):
        return str(value)
    return None


def _archived(value: object) -> bool:
    """Say whether an item, or what holds it (a GitHub issue's repository), is archived."""
    if not isinstance(value, Mapping):
        return False
    holders = [value, *(v for v in value.values() if isinstance(v, Mapping))]
    return any(holder.get(ARCHIVED_KEY) is True for holder in holders)


def _source_signals(
    integration: ScoutIntegration, source: SignalSource, items: list[object]
) -> list[Signal]:
    """Read every item that has its required fields, archived ones left out; raise when none reads."""
    signals: list[Signal] = []
    skipped: list[PlaceholderError] = []
    degraded: set[str] = set()
    for value in items:
        if _archived(value):
            continue
        item = _Item(value)
        try:
            signals.append(_signal(integration, source, item))
        except PlaceholderError as exc:
            skipped.append(exc)
            continue
        degraded.update(item.unread)
    if skipped and not signals:
        raise skipped[0]
    if skipped or degraded:
        log.warning(
            "briefing.scout_items_unread",
            integration_id=integration.integration_id,
            step_id=source.step_id,
            items=len(items),
            skipped=len(skipped),
            skip_reason=skipped[0].message if skipped else None,
            unread_fields=sorted(degraded),
        )
    return signals


def _answers(values: Mapping[str, object]) -> dict[str, StepResult]:
    return {step_id: StepResult(value=answer_of(value)) for step_id, value in values.items()}


def source_items(source: SignalSource, values: Mapping[str, object]) -> list[object]:
    """Return the list of items a source points at in the replay's results."""
    path = f"{source.step_id}.{source.items_path}" if source.items_path else source.step_id
    items = resolve_step(f"$steps.{path}", path, _answers(values))
    if not is_json_array(items):
        raise _shape_error(f"{source.step_id}'s items", items)
    return items


def read_records(
    integration: ScoutIntegration, sources: Sequence[SignalSource], values: Mapping[str, object]
) -> list[Signal]:
    """Return every readable item the sources point at as a signal, up to the safety ceiling."""
    signals: list[Signal] = []
    for source in sources:
        if source.account:
            answer = _answers(values)[source.step_id].value
            signals.extend(_account_signal(integration, source, answer))
            continue
        signals.extend(_source_signals(integration, source, source_items(source, values)))
    return signals[:SCOUT_SIGNAL_CEILING]


def _first_key(item: Mapping[str, object], keys: tuple[str, ...]) -> str | None:
    """Return the first of keys the item holds as plain text or a number."""
    return next((key for key in keys if _text(item.get(key)) is not None), None)


def _any_key(item: Mapping[str, object], keys: tuple[str, ...]) -> str | None:
    """Return the first of keys the item holds with any non-empty value."""
    return next((key for key in keys if item.get(key) not in (None, "", [])), None)


def _readable_keys(item: object) -> bool:
    """Whether an item holds a title, so a record of it reads (its id falls back to the title)."""
    return is_str_mapping(item) and _first_key(item, READER_TITLE_KEYS) is not None


def _with_ids(items: list[dict[str, object]]) -> list[dict[str, object]]:
    """Give text records with no id their title as id: a bullet's text is all it carries."""
    return [
        {**item, "id": item[title]}
        if _first_key(item, READER_ID_KEYS) is None
        and (title := _first_key(item, READER_TITLE_KEYS)) is not None
        else item
        for item in items
    ]


def _fields_of(first: Mapping[str, object]) -> SignalFields | None:
    external_id = _first_key(first, READER_ID_KEYS)
    title = _first_key(first, READER_TITLE_KEYS)
    if external_id is None or title is None:
        return None
    return SignalFields(
        external_id=external_id,
        title=title,
        url=_first_key(first, READER_URL_KEYS),
        state=_first_key(first, READER_STATE_KEYS),
        due_at=_first_key(first, READER_DUE_KEYS),
        people=_any_key(first, READER_PEOPLE_KEYS),
        created_at=_first_key(first, READER_CREATED_KEYS),
        updated_at=_first_key(first, READER_UPDATED_KEYS),
    )


def _readable(items: list[object], fields: SignalFields) -> int:
    return sum(
        isinstance(item, Mapping)
        and _text(item.get(fields.external_id)) is not None
        and _text(item.get(fields.title)) is not None
        for item in items
    )


def _readable_lists(value: object, path: str = "") -> list[tuple[int, str, SignalFields]]:
    """Return every list of objects in value whose items read, with how many read.

    A key holding a dot, or an empty one, is passed over: a path reads dots as nesting.
    """
    found: list[tuple[int, str, SignalFields]] = []
    if is_json_array(value) and value and all(isinstance(item, Mapping) for item in value):
        first = next(
            (f for item in value if is_str_mapping(item) and (f := _fields_of(item))), None
        )
        if first is not None:
            found.append((_readable(value, first), path, first))
    if isinstance(value, Mapping):
        for key, child in value.items():
            if isinstance(key, str) and key and "." not in key:
                found += _readable_lists(child, f"{path}.{key}" if path else key)
    return found


def _top_figures(answer: object) -> dict[str, str]:
    """Return an answer's own scalar figures by label and path: a usage or balance answer."""
    if not isinstance(answer, Mapping):
        return {}
    found: dict[str, str] = {}
    for key, value in answer.items():
        if not isinstance(key, str) or not key or "." in key:
            continue
        if isinstance(value, Mapping):
            found |= {f"{key}.{k}": f"{key}.{p}" for k, p in _top_figures(value).items()}
        elif figure_of(value) is not None:
            found[key] = key
    return found


def auto_source(answer: object, step_id: str, kind: str) -> SignalSource | None:
    """Map an answer by its keys: its longest readable list, else its own figures; None for neither.

    The id key is chosen in READER_ID_KEYS order, never by a model, so a relearn keeps each item's id.
    """
    best = max(_readable_lists(answer), key=lambda found: found[0], default=None)
    if best is not None and best[0]:
        _, path, fields = best
        return SignalSource(step_id=step_id, kind=kind, items_path=path, fields=fields)
    figures = _top_figures(answer)
    if figures:
        return SignalSource(
            step_id=step_id,
            kind=kind,
            account=True,
            fields=SignalFields(external_id=step_id, title=step_id, figures=figures),
        )
    return None


def list_path(
    answer: object, fields: frozenset[str] = frozenset(), path: str = ""
) -> tuple[int, str] | None:
    """Return the longest non-empty list of objects holding every one of fields, as (length, path).

    A list nested in another list's first element is found too (Manufact lists servers grouped by
    organization: organizations.0.servers). None when the answer has no such list.
    """
    found: list[tuple[int, str]] = []
    if is_json_array(answer) and answer and all(isinstance(i, Mapping) for i in answer):
        if is_str_mapping(answer[0]) and fields <= set(answer[0]):
            found.append((len(answer), path))
        deeper = list_path(answer[0], fields, f"{path}.0" if path else "0")
        if deeper is not None:
            found.append(deeper)
    if isinstance(answer, Mapping):
        for key, child in answer.items():
            if isinstance(key, str) and key and "." not in key:
                deeper = list_path(child, fields, f"{path}.{key}" if path else key)
                if deeper is not None:
                    found.append(deeper)
    return max(found, key=lambda f: f[0], default=None)
