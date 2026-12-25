"""The lists on a page: things that repeat, each entry with its title, where it leads and what stands with it."""

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
import re
from typing import Final

from app.services.tasks.watching.documents import FEED_PATH
from app.services.tasks.watching.page import Line, Page

_TITLE_FIELD = re.compile(
    r"(?:^|[._\]])(title|name|headline|position|subject|summary|label|question)$", re.IGNORECASE
)
_BEST_TITLE_FIELDS: Final = frozenset({"title", "headline", "position", "subject"})
_ID_FIELD = re.compile(r"(?:^|[._\]])(id|guid|uuid|slug|key|sha|number|\w*id)$", re.IGNORECASE)
_LINK_FIELD = re.compile(r"url|link|href|permalink", re.IGNORECASE)
_NOT_WORDS = re.compile(r"[\d.\-:T+Z]+|true|false")
_SAYS_SOMETHING = re.compile(r"[^\W\d_]{2}|[$£€₹¥]")
#: The parts of a page that hold its menus.
_MENUS = re.compile(r"(?:^|/)(nav|footer|header|aside)(?:/| |$)")
#: A list whose entries are headings is what the page is about, however short their titles are.
_HEADED = re.compile(r"(?:^|/)h[1-6](?:/| |$)")
_ARRAY: Final = "[]"
#: Where every line stands of what is no page but a file of text.
_FILE_OF_TEXT: Final = "pre"
_TITLE_MAX_CHARS: Final = 200
_FIELD_MAX_CHARS: Final = 300
_DETAIL_MAX_CHARS: Final = 900
_BESIDE_MAX_CHARS: Final = 160
#: How many lines after a link still belong to its entry.
_ENTRY_LINES: Final = 12
_BESIDE_LINES: Final = 7
_LIST_AT_LEAST: Final = 2
_NAMES_KEPT: Final = 3
#: A field most entries have, mostly different, of a readable length: that is a title.
_MOST: Final = 0.6
_READABLE: Final = range(8, 161)
#: How much of a title counts for how big a list is.
_TITLE_COUNTS: Final = 80
#: Among the first lines of a link its title is the longest, up to here; past the most it is a text.
_TITLE_AMONG: Final = 4
_TITLE_LONG_ENOUGH: Final = 90
_A_TEXT_IS_WORTH: Final = 40
#: A field of one or two letters says nothing.
_SAYS_A_WORD: Final = 3


@dataclass(frozen=True, slots=True)
class Entry:
    """One thing on a list."""

    title: str
    #: What tells it from every other: where it leads, else its id, else its own words.
    key: str
    link: str | None = None
    #: What stands with it: a price, a place, a summary.
    detail: str = ""


@dataclass(frozen=True, slots=True)
class EntryList:
    """One list of a page, its entries in the order they stand."""

    path: str
    entries: tuple[Entry, ...]


def title_key(title: str) -> str:
    """Return a title as it is remembered, however its spaces and capitals change."""
    return " ".join(title.casefold().split())


def lists_on(page: Page, *, at_least: int = _LIST_AT_LEAST) -> list[EntryList]:
    """Return a page's lists of at least so many entries: those of headings, then the longest, menus last."""
    if page.is_feed:
        return [EntryList(FEED_PATH, tuple(_feed_entry(line) for line in page.lines))]
    if page.is_json:
        return _json_lists(page.lines)
    shown = [line for line in page.lines if not line.is_data]
    alike = [*_linked(shown).items(), *_rows(shown).items(), *_written(shown).items()]
    found = [EntryList(path, tuple(entries)) for path, entries in alike if len(entries) >= at_least]
    return sorted(
        found,
        key=lambda each: (
            _MENUS.search(each.path) is not None,
            _HEADED.search(each.path) is None,
            -_size(each),
        ),
    )


def _size(each: EntryList) -> int:
    return sum(min(len(entry.title), _TITLE_COUNTS) for entry in each.entries)


def _feed_entry(line: Line) -> Entry:
    [key] = line.names
    return Entry(line.text, key, line.link, line.detail)


# ---- JSON ----


def _json_lists(lines: Sequence[Line]) -> list[EntryList]:
    """Return the outermost lists of a JSON answer."""
    rows: dict[str, dict[int, list[Line]]] = {}
    for line in lines:
        if line.row >= 0:
            path = line.path[: line.path.index(_ARRAY) + len(_ARRAY)]
            rows.setdefault(path, {}).setdefault(line.row, []).append(line)
    found = []
    for path, objects in rows.items():
        things = [_whole(lines) for lines in objects.values()]
        title_path = _title_path(path, things)
        entries = [
            entry
            for fields in things
            if (entry := _json_entry(path, fields, title_path)) is not None
        ]
        if entries:
            found.append(EntryList(path, tuple(entries)))
    return found


def _whole(lines: Sequence[Line]) -> list[Line]:
    """Return a thing's fields, each text that is several lines put back together."""
    fields: list[Line] = []
    for line in lines:
        if line.is_rest:
            begun = fields.pop()
            fields.append(replace(begun, text=f"{begun.text} {line.text}"))
        else:
            fields.append(line)
    return fields


def _is_own(path: str, line: Line) -> bool:
    """Whether a field is the entry's own, and not one of a list inside it."""
    return _ARRAY not in line.path[len(path) :]


def _title_path(path: str, objects: Sequence[Sequence[Line]]) -> str | None:
    """Return the field people would read as each entry's title."""
    said: dict[str, list[str]] = {}
    for fields in objects:
        for line in fields:
            if _is_own(path, line) and not line.text.startswith("http"):
                said.setdefault(line.path, []).append(line.text)

    def _worth(field: str) -> tuple[bool, int, bool, bool, float]:
        texts, name = said[field], field.rpartition(".")[2].lower()
        length = sum(map(len, texts)) / len(texts)
        return (
            len(texts) >= _MOST * len(objects),
            (_TITLE_FIELD.search(field) is not None) + (name in _BEST_TITLE_FIELDS),
            len(set(texts)) > len(texts) / 2,
            int(length) in _READABLE,
            length,
        )

    return max(said, key=_worth, default=None)


def _json_entry(path: str, fields: Sequence[Line], title_path: str | None) -> Entry | None:
    title = next((line.text for line in fields if line.path == title_path), None)
    if title is None:
        return None
    own = [line for line in fields if _is_own(path, line)]
    link = next((x.text for x in own if x.text.startswith("http") and _is_link(x)), None)
    ident = next((f"{x.path}:{x.text}" for x in own if _ID_FIELD.search(x.path)), None)
    beside = sorted(
        (x for x in fields if x.text != title and _is_worth_saying(x.text)),
        key=lambda x: (x.path.count(_ARRAY) > 1, len(x.text) > _BESIDE_MAX_CHARS),
    )
    detail = "; ".join(dict.fromkeys(x.text[:_FIELD_MAX_CHARS] for x in beside))
    return Entry(
        title[:_TITLE_MAX_CHARS],
        link or ident or title_key(title),
        link,
        detail[:_DETAIL_MAX_CHARS],
    )


def _is_link(line: Line) -> bool:
    name = line.path.rpartition(".")[2]
    return _LINK_FIELD.search(name) is not None and "logo" not in name.lower()


def _is_worth_saying(text: str) -> bool:
    return (
        len(text) >= _SAYS_A_WORD
        and not text.startswith("http")
        and _NOT_WORDS.fullmatch(text) is None
    )


# ---- pages ----


def _linked(lines: Sequence[Line]) -> dict[str, list[Entry]]:
    """Return the lists whose entries are links, each with the lines that stand after it."""
    spans: dict[str, list[int]] = {}
    for position, line in enumerate(lines):
        if line.link is not None:
            spans.setdefault(line.link, []).append(position)
    starts = sorted((positions[0], link) for link, positions in spans.items())
    alike: dict[str, list[Entry]] = {}
    bounded = [*starts, (len(lines), "")]  # pragma: no mutate — the end has no link of its own
    for (start, link), (end, _) in pairwise(bounded):
        own = [lines[at] for at in spans[link] if at - start < _ENTRY_LINES]
        title = max(own[:_TITLE_AMONG], key=_title_worth)
        until = min(end, start + _BESIDE_LINES)
        after = [
            line
            for line in lines[start + 1 : until]
            if line.link is None and _SAYS_SOMETHING.search(line.text)
        ]
        beside = [line.text[:_BESIDE_MAX_CHARS] for line in (*own, *after) if line is not title]
        entry = Entry(
            title.text[:_TITLE_MAX_CHARS], link, link, " · ".join(beside)[:_DETAIL_MAX_CHARS]
        )
        # A tag with many classes has some that change from entry to entry.
        names = title.names if len(title.names) <= _NAMES_KEPT else frozenset[str]()
        alike.setdefault(" ".join([title.path, *sorted(names)]), []).append(entry)
    return alike


def _title_worth(line: Line) -> int:
    length = len(line.text)
    return min(length, _TITLE_LONG_ENOUGH) if length <= _TITLE_MAX_CHARS else _A_TEXT_IS_WORTH


def _rows(lines: Sequence[Line]) -> dict[str, list[Entry]]:
    """Return the lists whose entries are rows of words, like a table's."""
    rows: dict[int, list[Line]] = {}
    for line in lines:
        if line.row >= 0 and line.link is None:
            rows.setdefault(line.row, []).append(line)
    alike: dict[str, list[Entry]] = {}
    for cells in rows.values():
        if len(cells) > 1:
            title = " | ".join(cell.text for cell in cells)[:_TITLE_MAX_CHARS]
            alike.setdefault(f"row:{cells[0].path}", []).append(Entry(title, title_key(title)))
    return alike


def _written(lines: Sequence[Line]) -> dict[str, list[Entry]]:
    """Return the lines of a file of text as a list, a changelog or an index: what is written into it is new."""
    if any(line.path != _FILE_OF_TEXT or line.link is not None for line in lines):
        return {}
    return {_FILE_OF_TEXT: [Entry(line.text, title_key(line.text)) for line in lines]}


def by_title(entries: Iterable[Entry]) -> dict[str, Entry]:
    """Return each entry under its title, a second one of the same title under a name of its own."""
    met: Counter[str] = Counter()
    named = {}
    for entry in entries:
        key = title_key(entry.title)
        met[key] += 1
        named[key if met[key] == 1 else f"{key}#{met[key]}"] = entry
    return named
