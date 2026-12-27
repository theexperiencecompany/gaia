"""Getting what a watched source says now: a public address, a page as a browser draws it, a search, or a connected app."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from http import HTTPMethod
import re
from typing import Final

import httpx
from pydantic import JsonValue

from app.agents.core.subagents.call_record import reports_failure
from app.agents.tools.execute.dispatch import ToolSpace, dispatch_config_for, dispatch_tool
from app.constants.tasks import (
    WATCH_READ_MAX_BYTES,
    WATCH_READ_SECONDS,
    WATCH_SEARCH_RESULTS,
    BlindReason,
    WatchRung,
)
from app.models.execute_models import AllowedEffect, DispatchErrorKind, Exposure
from app.models.task_models import WatchSource
from app.models.workflow_execution_models import envelope_failure, parse_result
from app.services.tasks.watching.documents import (
    FEED_PATH,
    TooLongError,
    json_page,
    read_page,
)
from app.services.tasks.watching.page import LINE_MAX_CHARS, Line, Page
from app.utils.crawl4ai_utils import drawn_markup
from app.utils.errors import SearchUnavailableError
from app.utils.exceptions import FetchError
from app.utils.favicon_utils import BROWSER_HEADERS
from app.utils.search import search_for_watch
from app.utils.url_safety import open_public_http_url
from shared.py.wide_events import log

_SIGNED_OUT: Final = frozenset({401, 407})
_REFUSED: Final = frozenset({403, 429, 451, 999})
#: Words a page shows when it stops a program instead of answering.
_WALLS = re.compile(
    r"captcha|are you a (?:human|robot)|verify (?:that )?you are (?:a )?human|unusual traffic"
    r"|access denied|enable javascript and cookies|checking your browser|just a moment\.\.\."
    r"|robot or human|client challenge|you have been blocked|please enable cookies"
    r"|click the button below to continue shopping",
    re.IGNORECASE,
)
_WALL_MAX_CHARS: Final = 3000
#: A file of text and not a page: a changelog, a table, notes.
_IS_PLAIN = re.compile(r"text/(?!html|xml)", re.IGNORECASE)
_CONTENT_TYPE: Final = "content-type"
_UTF8, _WHAT_IT_CAN = "utf-8", "replace"
#: What of a source says where it is read from.
_WHERE: Final[set[str]] = {"rung", "url", "query", "tool", "arguments"}
_HEADERS: Final = {"Cache-Control": "no-cache", **BROWSER_HEADERS}


@dataclass(frozen=True, slots=True)
class Unseen:
    """Why a source could not be read, for the page and in plain words."""

    reason: BlindReason
    why: str


Fetched = Page | Unseen

_TOO_LARGE: Final = Unseen(BlindReason.UNREACHABLE, "it is too large to read whole")
_APP_FAILED: Final = Unseen(BlindReason.UNREACHABLE, "the app didn't answer")
_APP_LOST: Final = Unseen(BlindReason.SIGNED_OUT, "I've lost access to the app")
_APP_FAILURES: Final = {
    DispatchErrorKind.TIMEOUT: _APP_FAILED,
    DispatchErrorKind.INVALID_ARGS: Unseen(
        BlindReason.PAGE_CHANGED, "the app changed how it is asked"
    ),
    DispatchErrorKind.UNKNOWN_TOOL: Unseen(BlindReason.PAGE_CHANGED, "the app no longer offers it"),
}


async def fetch(user_id: str, source: WatchSource) -> Fetched:
    """Get what a source says now."""
    if source.tool is not None:
        return await _from_app(user_id, source.tool, source.arguments)
    if source.query is not None:
        return await _searched(source.query)
    if source.url is None:
        raise ValueError(f"the watch on {source.label} names nothing to read")
    if source.rung is WatchRung.BROWSER:
        return await _drawn(source.url)
    return await _served(source.url)


async def answers(url: str) -> Unseen | None:
    """Return why a site does not answer; None when it does, a sign-in or a refusal being an answer."""
    try:
        async with _opened(url) as response:
            status = response.status_code
    except (httpx.HTTPError, TimeoutError, ValueError):
        return Unseen(BlindReason.UNREACHABLE, "it doesn't answer")
    if status >= httpx.codes.INTERNAL_SERVER_ERROR:
        return Unseen(BlindReason.UNREACHABLE, f"it answers with an error ({status})")
    return None


class Fetches:
    """The sources read in one round of checks: ten people watching one page read it once."""

    def __init__(self) -> None:
        self._reads: dict[tuple[str | None, str], asyncio.Task[Fetched]] = {}

    async def fetch(self, user_id: str, source: WatchSource) -> Fetched:
        """Get a source, sharing the read of a public one."""
        whose = None if source.tool is None else user_id
        key = whose, source.model_dump_json(include=_WHERE)
        if key not in self._reads:
            self._reads[key] = asyncio.create_task(fetch(user_id, source))
        return await asyncio.shield(self._reads[key])


@asynccontextmanager
async def _opened(url: str) -> AsyncGenerator[httpx.Response]:
    """Open a public address the way a browser asks for it, for as long as a look may take."""
    async with (
        asyncio.timeout(WATCH_READ_SECONDS),
        httpx.AsyncClient(timeout=WATCH_READ_SECONDS, headers=_HEADERS) as client,
        open_public_http_url(url, lambda hop: client.stream(HTTPMethod.GET, hop)) as response,
    ):
        yield response


async def _served(url: str) -> Fetched:
    """Read an address as its server sends it."""
    try:
        async with _opened(url) as response:
            if (refused := _refusal(response.status_code)) is not None:
                return refused
            body = await _body(response)
            encoding, final = response.encoding, str(response.url)
            kind = response.headers.get(_CONTENT_TYPE)
    except (httpx.HTTPError, TimeoutError, ValueError):
        return Unseen(BlindReason.UNREACHABLE, "it didn't answer")
    if body is None:
        return _TOO_LARGE
    is_plain = kind is not None and _IS_PLAIN.match(kind) is not None
    # The client has turned an encoding nobody knows into utf-8 already.
    text = body.decode(encoding or _UTF8, _WHAT_IT_CAN)
    return await _read(text, final, is_plain=is_plain)


async def _drawn(url: str) -> Fetched:
    """Read an address as a browser draws it, for a page its scripts write."""
    try:
        markup, final = await drawn_markup(url)
    except FetchError:
        return Unseen(BlindReason.UNREACHABLE, "it didn't load")
    return await _read(markup, final)


async def _read(text: str, url: str, *, is_plain: bool = False) -> Fetched:
    try:
        page = await asyncio.to_thread(read_page, text, url, is_plain=is_plain)
    except TooLongError:
        return _TOO_LARGE
    return _behind_a_wall(page) or page


def _behind_a_wall(page: Page) -> Unseen | None:
    said = " ".join([page.title, *(line.text for line in page.lines)])
    if len(said) <= _WALL_MAX_CHARS and _WALLS.search(said):
        return Unseen(BlindReason.BLOCKED, "it asks visitors to prove they are human")
    return None


async def _body(response: httpx.Response) -> bytes | None:
    """Return the whole answer; None when it is more than a watch reads."""
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body += chunk
        if len(body) > WATCH_READ_MAX_BYTES:
            return None
    return bytes(body)


def _refusal(status: int) -> Unseen | None:
    if status < httpx.codes.BAD_REQUEST:
        return None
    if status in _SIGNED_OUT:
        return Unseen(BlindReason.SIGNED_OUT, "it asks for a sign-in")
    if status in _REFUSED:
        return Unseen(BlindReason.BLOCKED, "it turned me away")
    if status in (httpx.codes.NOT_FOUND, httpx.codes.GONE):
        return Unseen(BlindReason.PAGE_CHANGED, "the page is gone")
    return Unseen(BlindReason.UNREACHABLE, f"it answers with an error ({status})")


async def _searched(query: str) -> Fetched:
    """Read a search as a feed of what was found; finding nothing at all is not an answer."""
    try:
        found = await search_for_watch(query, WATCH_SEARCH_RESULTS)
    except SearchUnavailableError:
        found = []
    if not found:
        return Unseen(BlindReason.UNREACHABLE, "the search didn't answer")
    lines = tuple(
        Line(
            (item.title or item.url)[:LINE_MAX_CHARS],
            FEED_PATH,
            item.url,
            frozenset({item.url}),
            detail=f"{item.published_date} {item.content}".strip(),
        )
        for item in found
    )
    return Page(f"search:{query}", query, lines, is_feed=True)


async def _from_app(user_id: str, tool: str, arguments: dict[str, JsonValue]) -> Fetched:
    """Read a connected app through one of its tools that only read."""
    result = await dispatch_tool(
        user_id=user_id,
        tool_name=tool,
        data=dict(arguments),
        config=await dispatch_config_for(user_id),
        space=ToolSpace(AllowedEffect.READ_ONLY, Exposure.INTERNAL, integration_only=True),
    )
    if result.error is not None:
        return _APP_FAILURES.get(result.error.kind, _APP_LOST)
    output = result.output
    answer = parse_result(output) if isinstance(output, str) else output
    if reports_failure(answer):
        said = envelope_failure(answer) or str(answer)
        log.warning("tasks.watch_app_refused", tool_name=tool, failure=said[:200])
        return _APP_FAILED
    try:
        return json_page(answer, f"app:{tool}")
    except TooLongError:
        return _TOO_LARGE
