"""Reading a web page into lines: what a person sees, and what the page tells search engines about itself."""

from collections.abc import Iterator
from dataclasses import replace
from html import unescape
from itertools import islice
import json
import re
from typing import Final
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from lxml import etree, html
from lxml.html import HtmlElement

from app.services.tasks.watching.numbers import tidy, whole_prices
from app.services.tasks.watching.page import (
    LINE_MAX_CHARS,
    Line,
    Page,
    data_lines,
    in_lines,
    words_of,
)
from app.utils.url_safety import HTTP_SCHEMES

_NOT_READ: Final = frozenset(
    [
        "script",
        "style",
        "noscript",
        "template",
        "svg",
        "iframe",
        "title",
        "object",
        "canvas",
        "video",
        "audio",
    ]
)
#: What stands in a line of text; anything else starts a line of its own.
_IN_A_LINE: Final = frozenset(
    [
        "a",
        "abbr",
        "b",
        "bdi",
        "bdo",
        "big",
        "br",
        "cite",
        "code",
        "data",
        "del",
        "dfn",
        "em",
        "font",
        "i",
        "img",
        "ins",
        "kbd",
        "label",
        "mark",
        "output",
        "picture",
        "q",
        "s",
        "samp",
        "small",
        "source",
        "span",
        "strike",
        "strong",
        "sub",
        "sup",
        "time",
        "tt",
        "u",
        "var",
        "wbr",
    ]
)
#: Around everything; a page that leaves out its body tag may have all of it in its head.
_WHOLE_PAGE: Final = frozenset({"html", "head", "body"})
#: What React sends late comes hidden, for its script to put in its place at once.
_STREAMED: Final = "S:"
_HEADINGS: Final = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_CROSSED_OUT: Final = frozenset({"s", "del", "strike"})
#: The attributes read off tags.
_ID, _HREF, _TYPE, _CONTENT = "id", "href", "type", "content"
_STYLE, _HIDDEN = "style", "hidden"
_META_NAMED_BY: Final = ("property", "itemprop", "name")
_NAMED_IN: Final = ("id", "class", "itemprop", "data-testid", "data-test", "data-qa", "name")
#: The parts of an address that change from one visit to the next.
_TRACKING = re.compile(
    r"^(utm_|fbclid|gclid|ref|src|cid|sid|session|_|position|algo|spm|scm|tracking)", re.IGNORECASE
)
#: A decimal that ends right where the next tag begins.
_CUT_DECIMAL = re.compile(r"\d[.,]\d{2,}$")
_SEPARATES: Final = " |·•,/\n\t\r"
#: A text laid out in lines, like a file or a directory's listing, and its words between tags.
_LAID_OUT = re.compile(r"<pre\b.*?</pre>", re.IGNORECASE | re.DOTALL)
_BETWEEN_TAGS = re.compile(r">[^<]*")
_NEXT_LINE: Final = "</pre><pre>"
_META = re.compile(r"price|avail|stock|og:title|currency")
_LD_TYPE: Final = "application/ld+json"
_LD_ROOT: Final = "ld:"
#: What JSON-LD says that is about search engines and not about the thing.
_LD_NOISE = re.compile(
    r"description|image|review|articlebody|logo|breadcrumb|sameas|itemlistelement|potentialaction"
    r"|\.url|@id|@context|gtin|mpn",
    re.IGNORECASE,
)
_LD_LINES_MAX: Final = 400
_DATA_LINES_MAX: Final = 200
_FEED_TYPES: Final = frozenset(
    {"application/rss+xml", "application/atom+xml", "application/feed+json"}
)
_FEEDS_MAX: Final = 5
_NAMES_FROM: Final = 3
_NAMES_MAX: Final = 24
_NAME_MAX_CHARS: Final = 23
_HEADING_MAX_CHARS: Final = 80
#: A box this small holds one thing: a name with its state, or one row of a table.
_ROW_LINES: Final = range(2, 9)
_ROW_MAX_CHARS: Final = 160
#: What lies deeper is brought up to here, far past where any page puts things on purpose.
_DEEPEST: Final = 120
_UTF8, _WHAT_IT_CAN = "utf-8", "replace"
_ROOT, _HERE = "/", "#"


def read_markup(text: str, url: str) -> Page:
    """Read a page as served or as drawn; one with nothing to read comes back without lines."""
    text = _LAID_OUT.sub(_line_by_line, text)
    parser = html.HTMLParser(encoding=_UTF8, huge_tree=True)
    try:
        root = html.document_fromstring(text.encode(_UTF8, _WHAT_IT_CAN), parser=parser)
    except (etree.ParserError, ValueError):
        return Page(url, "", ())
    _bring_up(root)
    title = tidy(root.findtext(".//title") or "")
    shown = _Reader(url)
    shown.read(root)
    data = [*_meta(root, title), *_described(root)][:_DATA_LINES_MAX]
    return Page(url, title, (*data, *shown.lines), feeds=tuple(_feeds(root, url)))


def _line_by_line(laid_out: re.Match[str]) -> str:
    """Give each line of a text that is laid out in lines a block of its own."""
    return _BETWEEN_TAGS.sub(lambda said: said[0].replace("\n", _NEXT_LINE), laid_out[0])


def _bring_up(root: HtmlElement) -> None:
    """Put what lies too deep beside what it lies in, in the order it is read.

    A tag left open all through a page has each thing inside the one before, thousands deep.
    """
    deepest = [root]
    for _ in range(_DEEPEST):
        deepest = [child for tag in deepest for child in tag]
    for tag in deepest:
        parent, inside = tag.getparent(), list(tag)
        if parent is None or not inside:
            continue
        place = parent.index(tag) + 1
        inside[-1].tail = f"{inside[-1].tail or ''} {tag.tail or ''}"
        tag.tail = None  # pragma: no mutate — no words either way
        for further, child in enumerate(inside):
            parent.insert(place + further, child)
        # They lie as deep as it now, and may hold more themselves.
        deepest.extend(inside)


def _said_in(tag: HtmlElement, attribute: str) -> str:
    return str(tag.get(attribute, ""))


def same_address(href: str | None, base: str) -> str | None:
    """Return where a link leads, written one way whatever tracking hangs on it; None when nowhere."""
    if not href:
        return None
    try:
        parts = urlsplit(urljoin(base, href.strip()))
        query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query) if not _tracks(k)))
    except ValueError:
        return None
    if parts.scheme not in HTTP_SCHEMES or href.startswith(_HERE):
        return None
    host = parts.netloc.lower().removeprefix("www.")
    return urlunsplit(("https", host, parts.path.rstrip(_ROOT) or _ROOT, query, ""))


def _tracks(name: str) -> bool:
    return _TRACKING.match(name) is not None


def _feeds(root: HtmlElement, url: str) -> Iterator[str]:
    found = dict.fromkeys(
        urljoin(url, _said_in(link, _HREF))
        for link in root.iter("link")
        if _said_in(link, _TYPE).lower() in _FEED_TYPES and _said_in(link, _HREF)
    )
    yield from list(found)[:_FEEDS_MAX]


def _meta(root: HtmlElement, title: str) -> Iterator[Line]:
    for tag in root.iter("meta"):
        names = [name for each in _META_NAMED_BY if (name := _said_in(tag, each).lower())]
        said = tidy(_said_in(tag, _CONTENT))
        if said and names and _META.search(names[0]):
            named = names[0]
            yield Line(
                said[:LINE_MAX_CHARS],
                f"meta:{named}",
                names=words_of(named),
                heading=title[:_HEADING_MAX_CHARS],
            )


def _described(root: HtmlElement) -> Iterator[Line]:
    """Yield what a page's JSON-LD says about the thing it shows."""
    for script in root.iter("script"):
        if _said_in(script, _TYPE).lower() == _LD_TYPE and script.text:
            lines = data_lines(_json_in(script.text), _LD_ROOT, limit=_LD_LINES_MAX)
            # One page describes one thing: its variants are told apart by their names, not by rows.
            yield from (replace(line, row=-1) for line in lines if not _LD_NOISE.search(line.path))


def _json_in(text: str) -> object:
    """Read what a script holds as JSON, though some sites escape it as if it were shown; None when it is none."""
    for written in (text, unescape(text)):
        try:
            return json.loads(written)
        except ValueError:
            continue
    return None


def _is_hidden(tag: HtmlElement) -> bool:
    if _said_in(tag, _ID).startswith(_STREAMED):
        return False
    style = _said_in(tag, _STYLE).replace(" ", "").lower()
    return tag.get(_HIDDEN) is not None or "display:none" in style or "visibility:hidden" in style


def _names(tag: HtmlElement) -> frozenset[str]:
    """Return the plain words that name a tag and the two around it."""
    around = islice(_up_from(tag), _NAMES_FROM)
    words = {
        word for here in around for each in _NAMED_IN for word in words_of(_said_in(here, each))
    }
    return frozenset(sorted(w for w in words if len(w) <= _NAME_MAX_CHARS)[:_NAMES_MAX])


def _path(tag: HtmlElement) -> str:
    tags = [str(here.tag) for here in _up_from(tag) if here.tag not in _WHOLE_PAGE]
    return "/".join(reversed(tags))


def _up_from(tag: HtmlElement) -> Iterator[HtmlElement]:
    yield tag
    yield from tag.iterancestors()


class _Reader:
    """Walks a page once, gathering its lines in the order they are read."""

    def __init__(self, url: str) -> None:
        self.lines: list[Line] = []
        self._url = url
        self._heading = ""
        self._rows = 0
        self._inline: dict[HtmlElement, bool] = {}

    def read(self, tag: HtmlElement, link: str | None = None) -> None:
        """Read a block and all in it; a small block's lines become one row."""
        if _is_hidden(tag):
            return
        start = len(self.lines)
        self._read_children(tag, link)
        if tag.tag in _HEADINGS and len(self.lines) > start:
            said = " ".join(line.text for line in self.lines[start:])
            self._heading = said[:_HEADING_MAX_CHARS]
        self._make_row(start)

    def _make_row(self, start: int) -> None:
        own = self.lines[start:]
        is_small = len(own) in _ROW_LINES and sum(len(x.text) for x in own) <= _ROW_MAX_CHARS
        if is_small and all(line.row < 0 for line in own):
            self.lines[start:] = [replace(line, row=self._rows) for line in own]
            self._rows += 1

    def _read_children(self, tag: HtmlElement, link: str | None) -> None:
        if tag.tag == "a":
            link = same_address(tag.get(_HREF), self._url) or link
        text = _Text(self, tag, link)
        text.say(tag.text)
        are_apart = _are_links_apart(tag)
        for child in tag:
            if isinstance(child.tag, str) and not self._is_inline(child):
                text.end()
                self.read(child, link)
            elif are_apart and child.tag == "a":
                text.end()
                text.add(child)
                text.end()
            elif isinstance(child.tag, str):
                text.add(child)
            text.say(child.tail)
        text.end()

    def _is_inline(self, tag: HtmlElement) -> bool:
        """Whether a tag and all in it read as part of a line."""
        known = self._inline.get(tag)  # pragma: no mutate — only saves working it out again
        if known is None:
            known = (
                not isinstance(tag.tag, str)
                or tag.tag in _NOT_READ
                or (
                    (tag.tag in _IN_A_LINE or "-" in tag.tag)
                    and all(self._is_inline(child) for child in tag)
                )
            )
            self._inline[tag] = known  # pragma: no mutate — only saves working it out again
        return known

    def link_in(self, tag: HtmlElement) -> str | None:
        return next(
            (to for a in tag.iter("a") if (to := same_address(a.get(_HREF), self._url))), None
        )

    def add(self, said: str, owner: HtmlElement, link: str | None) -> None:
        path, names = _path(owner), _names(owner)
        self.lines.extend(
            Line(words, path, link, names, heading=self._heading, is_rest=at > 0)
            for at, words in enumerate(in_lines(whole_prices(tidy(said))))
            if any(map(str.isalnum, words))
        )


class _Text:
    """The line being read, its pieces gathered until a block ends it."""

    def __init__(self, reader: _Reader, tag: HtmlElement, link: str | None) -> None:
        self._reader, self._tag, self._link = reader, tag, link
        self._pieces: list[str] = []
        #: Where the line stands; it is known with its first piece.
        self._owner: HtmlElement
        self._own_link: str | None = None  # pragma: no mutate — no link either way

    def say(self, words: str | None) -> None:
        if words and words.strip():
            self._pieces.append(words)
            self._owner = self._tag

    def add(self, tag: HtmlElement) -> None:
        words = _inline_words(tag)
        if self._pieces and _is_rest_of(self._pieces[-1], tag):
            self._pieces[-1] += words
        elif words:
            self._owner = self._tag if self._pieces else tag
            self._pieces.append(words)
            self._own_link = self._own_link or self._reader.link_in(tag)

    def end(self) -> None:
        if self._pieces:
            self._reader.add(" ".join(self._pieces), self._owner, self._own_link or self._link)
        self._pieces, self._own_link = [], None


def _inline_words(tag: HtmlElement) -> str:
    """Return what an inline tag says, marking what it crosses out."""
    if not isinstance(tag.tag, str) or tag.tag in _NOT_READ or _is_hidden(tag):
        return ""
    pieces = [tag.text or ""]
    for child in tag:
        if _is_rest_of(pieces[-1], child):
            pieces[-1] += _inline_words(child)
        else:
            pieces.append(_inline_words(child))
        pieces.append(child.tail or "")
    words = tidy(" ".join(pieces))
    return f"~{words}~" if words and tag.tag in _CROSSED_OUT else words


def _is_rest_of(number: str, tag: HtmlElement) -> bool:
    """Whether a tag holds only the last digits of a rate, drawn smaller: 92.87 and then 2069."""
    is_digits = len(tag) == 0 and str(tag.text).isdigit()
    return is_digits and _CUT_DECIMAL.search(number) is not None


def _are_links_apart(tag: HtmlElement) -> bool:
    """Whether a tag is a row of links, each a line of its own, and not a sentence with links in it."""
    links = [child for child in tag if child.tag == "a"]
    around = [tag.text, *(child.tail for child in tag)]
    return len(links) > 1 and not any((words or "").strip(_SEPARATES) for words in around)
