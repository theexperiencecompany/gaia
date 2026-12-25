"""Reading whatever a source sends, a JSON answer, a feed or a web page, into one kind of page."""

from html import escape, unescape
import json
import re
from typing import Final
from xml.etree.ElementTree import Element  # nosec B405 -- the type of a node; defusedxml parses

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError, fromstring

from app.services.tasks.watching.markup import read_markup
from app.services.tasks.watching.numbers import tidy
from app.services.tasks.watching.page import (
    JSON_ROOT,
    LINE_MAX_CHARS,
    Line,
    Page,
    data_lines,
)

#: The most lines a JSON answer gives: well past a list of two thousand entries.
_JSON_LINES_MAX: Final = 60_000
_HEAD_CHARS: Final = 300
#: What may stand before an answer: a byte order mark and empty lines.
_BLANKS: Final = "\ufeff \n\r\t"
_ENTRIES: Final = frozenset({"item", "entry"})
#: A page some servers call a text.
_IS_MARKUP: Final = ("<!doctype", "<html")
_FEED_ROOTS: Final = frozenset({"rss", "feed", "RDF"})
_LINK, _HREF = "link", "href"
_SUMMARIES: Final = ("description", "summary", "content")
_SUMMARY_MAX_CHARS: Final = 700
#: How much of its summary a post without a title is called by.
_CALLED_BY_CHARS: Final = 120
_TAGS = re.compile(r"<[^>]+>")
FEED_PATH: Final = "feed:entry"


def read_page(text: str, url: str, *, is_plain: bool = False) -> Page:
    """Read what a source sent; the words themselves say what it is, since servers often get the type wrong."""
    text = text.strip(_BLANKS)
    head = text[:_HEAD_CHARS].lower()
    if head.startswith(("{", "[")):
        try:
            answer = json.loads(text)
        except ValueError:
            answer = None
        if answer is not None:
            return json_page(answer, url)
    if head.startswith("<?xml") or "<rss" in head or "<feed" in head:
        feed = _feed(text, url)
        if feed is not None:
            return feed
    if is_plain and not head.startswith(_IS_MARKUP):
        text = f"<pre>{escape(text)}</pre>"
    return read_markup(text, url)


class TooLongError(ValueError):
    """A JSON answer holds more than a watch reads, so what it says last would go unseen."""


def json_page(answer: object, url: str) -> Page:
    """Read an answer that is already JSON; raise TooLongError rather than leave some of it out."""
    lines = data_lines(answer, JSON_ROOT, limit=_JSON_LINES_MAX)
    if len(lines) >= _JSON_LINES_MAX:
        raise TooLongError(f"{url} says more than {_JSON_LINES_MAX} things")
    return Page(url, "", tuple(lines))


def _feed(text: str, url: str) -> Page | None:
    """Read a feed, RSS or Atom; None when it is not one."""
    try:
        root = fromstring(text.encode())
    except (ParseError, DefusedXmlException, ValueError):
        return None
    entries = [node for node in root.iter() if _name(node) in _ENTRIES]
    if not entries and _name(root) not in _FEED_ROOTS:
        return None
    channel = next((node for node in root if _name(node) == "channel"), root)
    title = next((_words(node) for node in channel if _name(node) == "title"), "")
    lines = tuple(line for entry in entries if (line := _entry(entry)) is not None)
    return Page(url, title, lines, is_feed=True)


def _entry(entry: Element) -> Line | None:
    """Return a feed's entry as a line, its own id among its names."""
    parts: dict[str, Element] = {}
    for part in entry:
        parts.setdefault(_name(part), part)
    leads = parts.get(_LINK)
    link = None if leads is None else leads.get(_HREF) or _words(leads)
    summary = next((said for name in _SUMMARIES if (said := _said(parts, name))), "")
    summary = tidy(_TAGS.sub(" ", unescape(summary)))[:_SUMMARY_MAX_CHARS]
    title = _said(parts, "title") or summary[:_CALLED_BY_CHARS] or link or ""
    key = _said(parts, "guid") or _said(parts, "id") or link or title
    if not key:
        return None
    return Line((title or key)[:LINE_MAX_CHARS], FEED_PATH, link, frozenset({key}), detail=summary)


def _said(parts: dict[str, Element], name: str) -> str:
    return _words(parts[name]) if name in parts else ""


def _name(node: Element) -> str:
    return node.tag.rpartition("}")[2]


def _words(node: Element) -> str:
    return tidy("".join(node.itertext()))
