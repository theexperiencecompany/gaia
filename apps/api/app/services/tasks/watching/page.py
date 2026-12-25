"""Any source as one kind of thing: a title, and the lines a person would read there.

A web page, a feed and a JSON answer all become lines that know where they stand, so finding a
value, seeing that it is still the same one and spotting what is new work alike on all of them.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from html import unescape
from itertools import count
import re
from typing import Final

from app.services.tasks.watching.numbers import tidy
from app.utils.narrowing import is_json_object

#: The longest line; a longer text is several, each shown and compared whole.
LINE_MAX_CHARS: Final = 240
#: As much as fits up to the end of a sentence, else of a word, else what fits.
_PART = re.compile(
    rf".{{1,{LINE_MAX_CHARS}}}(?:(?<=[.!?;])\s|$)|.{{1,{LINE_MAX_CHARS}}}\s|.{{1,{LINE_MAX_CHARS}}}"
)
#: Where the paths of a JSON answer begin, so they are never taken for a page's.
JSON_ROOT: Final = "json:"
#: Where every line stands of what is no page but a file of text.
FILE_OF_TEXT: Final = "pre"
#: What stands for a list of a JSON answer that has nothing in it, so that it can be seen to be there.
NOTHING_IN_IT: Final = "(nothing)"
_NAME_MAX_CHARS: Final = 80
_WORD = re.compile(r"[a-z]{3,}")
_TAGS = re.compile(r"<[^>]{1,200}>")
#: What names a thing among its fields, best first.
_NAMED_BY: Final = ("name", "title", "headline", "label", "id")


@dataclass(frozen=True, slots=True)
class Line:
    """One thing a page says, and where it stands."""

    text: str
    #: The tags down to it, or the path of its field in data.
    path: str
    link: str | None = None
    #: The plain words of its own ids and classes.
    names: frozenset[str] = frozenset()
    #: The heading it stands under; in data, the name of the thing it is a fact of.
    heading: str = ""
    #: Lines of one small box share it: a name and its state, a table's row, one entry's fields.
    row: int = -1
    #: More about it that is not shown as a line: a feed entry's summary.
    detail: str = ""
    #: It goes on from the line before: both are one text, too long for one line.
    is_rest: bool = False

    @property
    def is_data(self) -> bool:
        """Whether it is a field and not something shown: of a JSON answer, or of what a page tells search engines."""
        return is_field(self.path)

    @property
    def is_headline(self) -> bool:
        """Whether it is what the page is headed with."""
        return self.path.rpartition("/")[2] == "h1"


@dataclass(frozen=True, slots=True)
class Page:
    """What a source sent, read."""

    url: str
    title: str
    lines: tuple[Line, ...]
    #: The feeds the page says it has.
    feeds: tuple[str, ...] = field(default=())
    is_feed: bool = False

    @property
    def is_json(self) -> bool:
        return bool(self.lines) and self.lines[0].path.startswith(JSON_ROOT)

    @property
    def is_web_page(self) -> bool:
        """Whether a browser may show more of it than was sent: data, a feed and a file of text have no scripts."""
        is_text = bool(self.lines) and all(line.path == FILE_OF_TEXT for line in self.lines)
        return not (self.is_feed or self.is_json or is_text)


def is_field(path: str) -> bool:
    """Whether a path leads to a field of data and not to a tag."""
    return ":" in path


def in_lines(words: str) -> list[str]:
    """Cut a text into lines, so that nothing of a long one goes unread."""
    return [part.strip() for part in _PART.findall(words)]


def words_of(path: str) -> frozenset[str]:
    """Return the plain words in an id, a class or a path: what a new build of a site keeps."""
    return frozenset(_WORD.findall(path.lower()))


def data_lines(value: object, root: str, *, limit: int) -> list[Line]:
    """Return every value of a JSON document as a line, the fields of one list entry in one row."""
    lines: list[Line] = []
    rows = count()

    def _add(here: object, path: str, named: str, row: int) -> None:
        if len(lines) >= limit:
            return
        if is_json_object(here):
            name = _name_of(here) or named
            for key, inner in here.items():
                _add(inner, path + str(key) if path.endswith(":") else f"{path}.{key}", name, row)
        elif isinstance(here, list) and not here and row < 0:
            lines.append(Line(NOTHING_IN_IT, f"{path}[]", names=words_of(path), heading=named))
        elif isinstance(here, list):
            for entry in here:
                starts_row = row < 0 and isinstance(entry, dict)
                _add(entry, f"{path}[]", named, next(rows) if starts_row else row)
        elif here is not None and (words := _worded(here)):
            names = words_of(path)
            lines.extend(
                Line(part, path, names=names, heading=named, row=row, is_rest=at > 0)
                for at, part in enumerate(in_lines(words))
            )

    _add(value, root, "", -1)
    return lines


def _name_of(fields: Mapping[str, object]) -> str:
    """Return what a JSON object calls itself; nothing when it does not."""
    for key in _NAMED_BY:
        named = fields.get(key)
        if isinstance(named, str | int) and (words := tidy(str(named))):
            return words[:_NAME_MAX_CHARS]
    return ""


def _worded(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    words = str(value)
    return tidy(unescape(_TAGS.sub(" ", words)) if "<" in words else words)
