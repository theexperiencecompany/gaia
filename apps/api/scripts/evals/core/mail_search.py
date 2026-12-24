"""Gmail's search language over invented mail, so a query finds what it would find in a real mailbox."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import re

SYSTEM_LABELS = ("INBOX", "UNREAD", "STARRED", "IMPORTANT", "SENT", "DRAFT", "SPAM", "TRASH")
_HIDDEN = frozenset({"SPAM", "TRASH"})
_DAYS_PER_UNIT = {"d": 1, "m": 30, "y": 365}

#: A field before a group (from:(a OR b)), a sign, a bracket, or one term with its field and quotes.
_TOKEN = re.compile(
    r'(?P<group>[a-z_]+:)(?=[({])|(?P<sign>-)(?=\S)|(?P<bracket>[(){}])|(?P<term>(?:[^\s(){}":]+:)?"[^"]*"|[^\s(){}"]+)',
    re.IGNORECASE,
)


@dataclass
class Letter:
    """One message in the mailbox."""

    id: str
    thread_id: str
    sender: str
    to: str
    subject: str
    body: str
    at: datetime
    labels: set[str] = field(default_factory=set)
    cc: str = ""


Test = Callable[[Letter], bool]


def search(letters: list[Letter], query: str, label_names: dict[str, str]) -> list[Letter]:
    """Return the letters a Gmail query matches, newest first."""
    matches = _Query(query, label_names).parse()
    hidden = frozenset() if re.search(r"\bin:(anywhere|spam|trash)\b", query, re.I) else _HIDDEN
    found = [letter for letter in letters if not letter.labels & hidden and matches(letter)]
    return sorted(found, key=lambda letter: letter.at, reverse=True)


class _Query:
    """Recursive descent over a query: terms side by side all hold, OR joins its two neighbours."""

    def __init__(self, text: str, label_names: dict[str, str]) -> None:
        self._tokens: list[re.Match[str]] = list(_TOKEN.finditer(text))
        self._at = 0
        self._labels = label_names

    def parse(self) -> Test:
        return _every(list(self._until(None, "")))

    def _until(self, closing: str | None, group: str) -> Iterator[Test]:
        while (token := self._peek()) is not None:
            if token.group() == closing:
                self._at += 1
                return
            if token.group() in {"AND", ")", "}"}:
                self._at += 1
                continue
            yield self._either(group)

    def _either(self, group: str) -> Test:
        options = [self._one(group)]
        while (token := self._peek()) is not None and token.group() in {"OR", "|"}:
            self._at += 1
            if self._peek() is not None:
                options.append(self._one(group))
        return _any(options)

    def _one(self, group: str) -> Test:
        token = self._tokens[self._at]
        self._at += 1
        if token["sign"] and self._peek() is not None:
            refused = self._one(group)
            return lambda letter: not refused(letter)
        if token["group"]:
            return self._one(token["group"])
        if token["bracket"] == "(":
            return _every(list(self._until(")", group)))
        if token["bracket"] == "{":
            return _any(list(self._until("}", group)))
        return self._term(group + token.group())

    def _peek(self) -> re.Match[str] | None:
        return self._tokens[self._at] if self._at < len(self._tokens) else None

    def _term(self, text: str) -> Test:
        name, separator, value = text.partition(":")
        value = value.strip('"').lower()
        name = name.lower()
        if not separator or not value:
            return lambda letter: _mentions(_whole(letter), text.strip('"'))
        if name in {"from", "to", "cc", "subject"}:
            return lambda letter: _mentions(_part(letter, name), value)
        if name in {"is", "in", "label", "category"}:
            return self._flag(name, value)
        if name in {"has", "filename", "larger", "smaller", "size"}:
            # No invented letter carries a file.
            return lambda _letter: False
        if (bound := _moment(name, value)) is not None:
            return (
                (lambda letter: letter.at >= bound)
                if name in {"after", "newer", "newer_than"}
                else (lambda letter: letter.at < bound)
            )
        return lambda letter: _mentions(_whole(letter), text)

    def _flag(self, name: str, value: str) -> Test:
        if value == "anywhere":
            return lambda _letter: True
        if value == "read":
            return lambda letter: "UNREAD" not in letter.labels
        if name == "category":
            return lambda letter: f"CATEGORY_{value.upper()}" in letter.labels
        system = value.upper().removesuffix("S")
        if system in SYSTEM_LABELS:
            return lambda letter: system in letter.labels
        spoken = re.sub(r"[\s/]+", "-", value)
        ids = {
            label_id
            for label_id, label in self._labels.items()
            if re.sub(r"[\s/]+", "-", label.lower()) == spoken or label_id.lower() == value
        }
        return lambda letter: bool(letter.labels & ids)


def _every(tests: list[Test]) -> Test:
    return lambda letter: all(test(letter) for test in tests)


def _any(tests: list[Test]) -> Test:
    return lambda letter: any(test(letter) for test in tests)


def _part(letter: Letter, name: str) -> str:
    return {
        "from": letter.sender,
        "to": letter.to,
        "cc": letter.cc,
        "subject": letter.subject,
    }[name]


def _whole(letter: Letter) -> str:
    return f"{letter.sender} {letter.to} {letter.subject} {letter.body}"


def _mentions(text: str, wanted: str) -> bool:
    """Whether text has the wanted words, whole and in order; Gmail also takes a word's plural."""
    words = [re.escape(word.removesuffix("s")) + "s?" for word in re.findall(r"\w+", wanted)]
    return (
        re.search(r"\b" + r"\b\W*\b".join(words) + r"\b", text, re.IGNORECASE) is not None
        if words
        else True
    )


def _moment(name: str, value: str) -> datetime | None:
    """Return the instant a date operator compares with, or None when name or value is not one."""
    if name in {"newer_than", "older_than"}:
        age = re.fullmatch(r"(\d+)([dmy])", value)
        if age is None:
            return None
        return datetime.now(UTC) - timedelta(days=int(age[1]) * _DAYS_PER_UNIT[age[2]])
    if name not in {"after", "before", "newer", "older"}:
        return None
    if re.fullmatch(r"\d{9,}", value):
        return datetime.fromtimestamp(int(value), UTC)
    day = re.fullmatch(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", value)
    return datetime(int(day[1]), int(day[2]), int(day[3]), tzinfo=UTC) if day else None
