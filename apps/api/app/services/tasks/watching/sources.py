"""Reading what a watch watches, with plain code: a value, a list, whether a site answers, or why not."""

from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from html import unescape
from http import HTTPMethod
import json
import re
from typing import cast
from xml.etree.ElementTree import Element  # nosec B405 -- the type of a node; defusedxml parses

from bs4 import BeautifulSoup, Tag
from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError, fromstring
import httpx

from app.constants.tasks import (
    WATCH_ITEMS_MAX,
    WATCH_READ_MAX_BYTES,
    WATCH_READ_SECONDS,
    WATCH_VALUE_MAX_CHARS,
    BlindReason,
    PickKind,
    WatchRung,
    WatchTemplate,
)
from app.models.task_models import TaskWatch, WatchPick
from app.utils.favicon_utils import BROWSER_HEADERS
from app.utils.url_safety import open_public_http_url

UP = "up"
DOWN = "down"
_SIGNED_OUT = frozenset({401, 407})
_BLOCKED = frozenset({403, 429, 451, 999})
#: Words a page shows when it stops a program instead of answering.
_WALLS = re.compile(
    r"captcha|are you a (?:human|robot)|verify you are human|unusual traffic|access denied"
    r"|enable javascript and cookies|checking your browser",
    re.IGNORECASE,
)
_WALL_MAX_TEXT = 3000
_PATH_STEP = re.compile(r"([^.\[\]]+)|\[(\d+)\]")
#: Where JSON-LD nests the things a page describes, and where a meta tag keeps its text.
_GRAPH = "@graph"
_META_TEXT = "content"
_HREF = "href"
_LINKS = "a[href]"
#: Where a page describes itself to programs.
JSON_LD_SCRIPTS = 'script[type="application/ld+json"]'
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class Item:
    """One thing on a watched list."""

    key: str
    title: str
    url: str | None = None


@dataclass(frozen=True)
class Seen:
    """What a source said: one value, or the items on its list."""

    value: str | None = None
    items: tuple[Item, ...] = ()


@dataclass(frozen=True)
class Unseen:
    """Why a source could not be read."""

    reason: BlindReason


Reading = Seen | Unseen


@asynccontextmanager
async def open_page(url: str) -> AsyncGenerator[httpx.Response]:
    """Open a public address the way a browser would, its body not read yet."""
    async with (
        httpx.AsyncClient(timeout=WATCH_READ_SECONDS, headers=BROWSER_HEADERS) as client,
        open_public_http_url(url, lambda hop: client.stream(HTTPMethod.GET, hop)) as response,
    ):
        yield response


async def text_of(response: httpx.Response) -> str:
    """Read what a page says, as much of it as GAIA ever looks at."""
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body += chunk
        if len(body) >= WATCH_READ_MAX_BYTES:
            break
    # Typed optional, but httpx falls back to utf-8 itself.
    encoding = cast(str, response.encoding)
    return body[:WATCH_READ_MAX_BYTES].decode(encoding, errors="replace")


async def read(watch: TaskWatch) -> Reading:
    """Read a watch's source once."""
    url = watch.source.url
    if url is None:
        raise ValueError(f"the watch on {watch.source.label} names no address to read")
    try:
        async with open_page(url) as response:
            status = response.status_code
            if watch.template is WatchTemplate.UPTIME:
                return Seen(value=DOWN if status >= httpx.codes.INTERNAL_SERVER_ERROR else UP)
            if status >= httpx.codes.BAD_REQUEST:
                return Unseen(_why(status))
            text = await text_of(response)
    except (httpx.HTTPError, ValueError):
        # A site that cannot be reached is down when that is the question, and unseen otherwise.
        if watch.template is WatchTemplate.UPTIME:
            return Seen(value=DOWN)
        return Unseen(BlindReason.UNREACHABLE)
    return pick_out(watch, text)


def _why(status: int) -> BlindReason:
    if status in _SIGNED_OUT:
        return BlindReason.SIGNED_OUT
    if status in _BLOCKED:
        return BlindReason.BLOCKED
    if status in (httpx.codes.NOT_FOUND, httpx.codes.GONE):
        return BlindReason.PAGE_CHANGED
    return BlindReason.UNREACHABLE


def pick_out(watch: TaskWatch, text: str) -> Reading:
    """Find the watched value or list in what the source sent."""
    is_list = watch.template is WatchTemplate.NEW_ITEMS
    if watch.source.rung is WatchRung.FEED:
        items = _feed(text)
        return Unseen(BlindReason.PAGE_CHANGED) if items is None else Seen(items=items)
    pick = watch.source.pick
    if pick is None:
        raise ValueError(f"the watch on {watch.source.label} does not say what to read")
    found = _find(pick, text)
    if is_list:
        listed = _listed(pick, found)
        return _unfound(text) if listed is None else Seen(items=listed)
    value = _worded(found[0]) if found else None
    return _unfound(text) if value is None else Seen(value=value)


def _unfound(text: str) -> Unseen:
    """Say why a value was not there: a wall in front of the page, or a page that changed."""
    shown = _SPACES.sub(" ", BeautifulSoup(text, "html.parser").get_text(" "))
    is_wall = len(shown) < _WALL_MAX_TEXT and _WALLS.search(shown) is not None
    return Unseen(BlindReason.BLOCKED if is_wall else BlindReason.PAGE_CHANGED)


def _find(pick: WatchPick, text: str) -> list[object]:
    match pick.kind:
        case PickKind.JSON:
            try:
                document = json.loads(text)
            except ValueError:
                return []
            return _at(document, pick.at)
        case PickKind.JSON_LD:
            for described in _json_ld(text):
                if found := _at(described, pick.at):
                    return found
            return []
        case PickKind.CSS:
            return list(BeautifulSoup(text, "html.parser").select(pick.at))


def _at(document: object, path: str) -> list[object]:
    """Follow a dotted path; a missing step finds nothing, and a null is not a value."""
    here = document
    for name, position in _PATH_STEP.findall(path):
        if position:
            if not isinstance(here, list) or int(position) >= len(here):
                return []
            here = here[int(position)]
        elif isinstance(here, dict) and name in here:
            here = here[name]
        elif isinstance(here, list) and here and isinstance(here[0], dict) and name in here[0]:
            # A shop lists one offer or many under the same name; the first is the product's own.
            here = here[0][name]
        else:
            return []
    return [] if here is None else [here]


def _json_ld(text: str) -> Iterator[object]:
    """Yield every object a page describes itself with, the nested graphs unfolded."""
    for script in BeautifulSoup(text, "html.parser").select(JSON_LD_SCRIPTS):
        try:
            data = json.loads(unescape(script.get_text()))
        except ValueError:
            continue
        for each in data if isinstance(data, list) else [data]:
            yield each
            if isinstance(each, dict) and isinstance(each.get(_GRAPH), list):
                yield from each[_GRAPH]


def _worded(found: object) -> str | None:
    """Return a found value as text; a list or an object is not one value."""
    if isinstance(found, Tag):
        words = str(found.get(_META_TEXT) or found.get_text(" "))
    elif isinstance(found, bool):
        words = "true" if found else "false"
    elif isinstance(found, str | int | float):
        words = str(found)
    else:
        return None
    words = _SPACES.sub(" ", words).strip()
    return words[:WATCH_VALUE_MAX_CHARS] or None


def _listed(pick: WatchPick, found: list[object]) -> tuple[Item, ...] | None:
    """Return the items of a found list; None when what was found is not a list at all."""
    if pick.kind is PickKind.CSS:
        linked = (_linked(tag) for tag in found if isinstance(tag, Tag))
        return tuple(item for item in linked if item.key)[:WATCH_ITEMS_MAX] or None
    if not found or not isinstance(found[0], list):
        return None
    items = []
    for entry in found[0][:WATCH_ITEMS_MAX]:
        if isinstance(entry, dict):
            title = _worded(entry.get(pick.title_key))
            if key := _worded(entry.get(pick.id_key)) or title:
                items.append(Item(key, title or key))
        elif (word := _worded(entry)) is not None:
            items.append(Item(word, word))
    return tuple(items)


def _linked(tag: Tag) -> Item:
    link = tag if tag.get(_HREF) else tag.select_one(_LINKS)
    href = str(link[_HREF]) if link else None
    title = _worded(tag) or href or ""
    return Item(href or title, title, href)


def _feed(text: str) -> tuple[Item, ...] | None:
    """Return a feed's entries, RSS or Atom; None when it is not a feed."""
    try:
        root = fromstring(text.strip().encode())
    except (ParseError, DefusedXmlException, ValueError):
        return None
    entries = [node for node in root.iter() if _name(node) in ("item", "entry")]
    if not entries and _name(root) not in ("rss", "feed", "RDF"):
        return None
    items = []
    for entry in entries[:WATCH_ITEMS_MAX]:
        link = _part(entry, "link")
        url = None if link is None else (link.get(_HREF) or _text(link))
        title = _text(_part(entry, "title")) or url
        if key := _text(_part(entry, "guid")) or _text(_part(entry, "id")) or url or title:
            items.append(Item(key, title or key, url))
    return tuple(items)


def _part(entry: Element, name: str) -> Element | None:
    return next((child for child in entry if _name(child) == name), None)


def _name(node: Element) -> str:
    return node.tag.rpartition("}")[2]


def _text(node: Element | None) -> str | None:
    if node is None:
        return None
    words = _SPACES.sub(" ", "".join(node.itertext())).strip()
    return words[:WATCH_VALUE_MAX_CHARS] or None
