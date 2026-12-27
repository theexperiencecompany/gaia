"""Getting a watched source: what counts as an answer, and what each failure is told as."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Iterator
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.agents.tools.execute.dispatch import ToolExecutionResult, ToolSpace
from app.constants.tasks import WATCH_READ_SECONDS, WATCH_SEARCH_RESULTS, BlindReason, WatchRung
from app.models.execute_models import AllowedEffect, DispatchError, DispatchErrorKind, Exposure
from app.models.task_models import WatchSource
from app.models.web_search_models import SearchResultItem
from app.services.tasks.watching import documents, fetching
from app.services.tasks.watching.documents import FEED_PATH
from app.services.tasks.watching.fetching import Fetched, Fetches, Unseen, answers, fetch
from app.services.tasks.watching.page import Line, Page
from app.utils.errors import SearchUnavailableError
from app.utils.favicon_utils import BROWSER_UA
from tests._harness.waits import never
from tests.helpers import last_await
from tests.unit.services.tasks.public_web import INSIDE, public_web
from tests.watched_web import Web

SHOP = "https://shop.example/desk"


@pytest.fixture
def web() -> Iterator[Web]:
    web = Web()
    with web.open():
        yield web


def _page(rung: WatchRung = WatchRung.PAGE) -> WatchSource:
    return WatchSource(rung=rung, label="Desk", url=SHOP)


def _app(tool: str = "GMAIL_FETCH_EMAILS") -> WatchSource:
    return WatchSource(
        rung=WatchRung.CONNECTOR, label="Mail", tool=tool, arguments={"query": "from:sam"}
    )


async def test_a_page_too_long_to_read_whole_is_not_read_in_part(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fetching, "WATCH_READ_MAX_BYTES", 12)
    web.put(SHOP, "<p>short</p>")
    assert isinstance(await fetch("u1", _page()), Page)
    web.put(SHOP, "<p>long</p>" * 10)
    looked = await fetch("u1", _page())
    assert looked == Unseen(BlindReason.UNREACHABLE, "it is too large to read whole")


async def test_no_more_of_a_page_is_taken_in_than_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetching, "WATCH_READ_MAX_BYTES", 1000)

    async def _endless() -> AsyncGenerator[bytes]:
        yield b"<p>$49</p>"
        yield b" " * 1000
        raise httpx.ReadError("still sending")

    with public_web({SHOP: httpx.Response(200, content=_endless())}):
        looked = await fetch("u1", _page())
    assert looked == Unseen(BlindReason.UNREACHABLE, "it is too large to read whole")


async def test_a_page_is_asked_for_as_a_browser_does_and_followed_where_it_moved() -> None:
    moved = httpx.Response(301, headers={"location": f"{SHOP}-2"})
    here = httpx.Response(200, html="<title>Desk</title><p>$49</p>")
    with public_web({SHOP: moved, f"{SHOP}-2": here}) as web:
        page = await fetch("u1", _page())
        asked = [call.request for call in web.calls]
    assert isinstance(page, Page)
    assert (page.url, [line.text for line in page.lines]) == (f"{SHOP}-2", ["$49"])
    assert [(each.method, str(each.url)) for each in asked] == [
        ("GET", SHOP),
        ("GET", f"{SHOP}-2"),
    ]
    assert {each.headers["user-agent"] for each in asked} == {BROWSER_UA}
    assert asked[0].extensions["timeout"]["read"] == WATCH_READ_SECONDS


async def test_a_page_that_points_inside_the_house_is_never_opened() -> None:
    moved = httpx.Response(302, headers={"location": f"http://{INSIDE}/secrets"})
    with public_web({SHOP: moved}) as web:
        looked = await fetch("u1", _page())
        asked = [str(call.request.url) for call in web.calls]
    assert looked == Unseen(BlindReason.UNREACHABLE, "it didn't answer")
    assert asked == [SHOP]


@pytest.mark.parametrize(
    ("sent", "kind", "said"),
    [
        ("49 €".encode("cp1252"), "text/html; charset=windows-1252", "49 €"),
        ("49 €".encode(), "text/html", "49 €"),
        ("49 €".encode(), "text/html; charset=nonsense", "49 €"),
        (b"49 \xff", "text/html; charset=utf-8", "49 \ufffd"),
        (b"49 \xff", "text/html; charset=nonsense", "49 \ufffd"),
    ],
)
async def test_a_page_is_read_in_the_letters_it_is_written_in(
    sent: bytes, kind: str, said: str
) -> None:
    page = httpx.Response(200, content=b"<p>" + sent + b"</p>", headers={"content-type": kind})
    with public_web({SHOP: page}):
        looked = await fetch("u1", _page())
    assert isinstance(looked, Page)
    assert [line.text for line in looked.lines] == [said]


@pytest.mark.parametrize(
    ("kind", "said"),
    [
        ("text/plain; charset=utf-8", ["# Changes", "## 2.1.0"]),
        ("text/markdown", ["# Changes", "## 2.1.0"]),
        ("TEXT/PLAIN", ["# Changes", "## 2.1.0"]),
        ("text/html", ["# Changes ## 2.1.0"]),
        ("application/xhtml+xml", ["# Changes ## 2.1.0"]),
        (None, ["# Changes ## 2.1.0"]),
    ],
)
async def test_a_file_is_told_from_a_page_by_what_its_server_calls_it(
    kind: str | None, said: list[str]
) -> None:
    headers = {} if kind is None else {"content-type": kind}
    sent = httpx.Response(200, content=b"# Changes\n## 2.1.0", headers=headers)
    with public_web({SHOP: sent}):
        looked = await fetch("u1", _page())
    assert isinstance(looked, Page)
    assert [line.text for line in looked.lines] == said


async def test_a_site_that_does_not_answer_is_out_of_reach(web: Web) -> None:
    web.cut(SHOP)
    assert await fetch("u1", _page()) == Unseen(BlindReason.UNREACHABLE, "it didn't answer")
    drawn = await fetch("u1", _page(WatchRung.BROWSER))
    assert drawn == Unseen(BlindReason.UNREACHABLE, "it didn't load")


@pytest.mark.parametrize(
    "wall",
    [
        "<title>Client Challenge</title><p>JavaScript is disabled in your browser.</p>",
        "<title>Robot or human?</title><p>Activate and hold the button</p>",
        "<title>Shop</title><h1>Sorry, you have been blocked</h1>",
        "<title>Are you a human?</title><p>One more step</p>",
        "<title>Shop</title><p>Checking your browser before you go on</p>",
        "<title>Amazon.com</title><h4>Click the button below to continue shopping</h4>",
    ],
)
async def test_a_wall_is_never_read_as_a_page_nor_tried_with_a_browser(web: Web, wall: str) -> None:
    web.put(SHOP, wall)
    assert await fetch("u1", _page()) == Unseen(
        BlindReason.BLOCKED, "it asks visitors to prove they are human"
    )


async def test_a_bot_check_is_told_from_a_long_page_that_only_mentions_one(web: Web) -> None:
    wall = "<title>Just a moment...</title><h1>Verify you are human</h1>"
    web.put(SHOP, wall)
    assert await fetch("u1", _page()) == Unseen(
        BlindReason.BLOCKED, "it asks visitors to prove they are human"
    )
    web.put(SHOP, wall + "<p>How a CAPTCHA works, at length.</p>" * 120)
    assert isinstance(await fetch("u1", _page()), Page)


@pytest.mark.parametrize(("longer_by", "is_wall"), [(0, True), (1, False)])
async def test_what_is_longer_than_any_wall_is_a_page(
    web: Web, monkeypatch: pytest.MonkeyPatch, longer_by: int, is_wall: bool
) -> None:
    monkeypatch.setattr(fetching, "_WALL_MAX_CHARS", len("Shop Captcha please"))
    web.put(SHOP, f"<title>Shop</title><p>Captcha</p><p>please{'.' * longer_by}</p>")
    assert isinstance(await fetch("u1", _page()), Unseen) is is_wall


@pytest.mark.parametrize(
    ("status", "reason", "why"),
    [
        (400, BlindReason.UNREACHABLE, "it answers with an error (400)"),
        (401, BlindReason.SIGNED_OUT, "it asks for a sign-in"),
        (403, BlindReason.BLOCKED, "it turned me away"),
        (429, BlindReason.BLOCKED, "it turned me away"),
        (404, BlindReason.PAGE_CHANGED, "the page is gone"),
        (410, BlindReason.PAGE_CHANGED, "the page is gone"),
        (503, BlindReason.UNREACHABLE, "it answers with an error (503)"),
    ],
)
async def test_a_refusal_is_told_as_what_it_is(
    web: Web, status: int, reason: BlindReason, why: str
) -> None:
    web.put(SHOP, "<p>$49</p>", status)
    assert await fetch("u1", _page()) == Unseen(reason, why)


async def test_a_page_a_browser_draws_is_the_one_it_ends_at(web: Web) -> None:
    web.draws[SHOP] = "<p>$49</p>"
    page = await fetch("u1", _page(WatchRung.BROWSER))
    assert isinstance(page, Page)
    assert (page.url, [line.text for line in page.lines]) == (SHOP, ["$49"])


async def test_an_answer_with_too_much_in_it_is_not_read_in_part(
    web: Web, dispatch: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(documents, "_JSON_LINES_MAX", 3)
    too_large = Unseen(BlindReason.UNREACHABLE, "it is too large to read whole")
    web.put(SHOP, "[1, 2, 3]")
    assert await fetch("u1", _page()) == too_large
    dispatch.return_value = _answered("[1, 2, 3]")
    assert await fetch("u1", _app()) == too_large


async def test_a_site_that_never_finishes_is_given_up_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetching, "WATCH_READ_SECONDS", 0.05)

    async def _slow() -> AsyncGenerator[bytes]:
        yield b"<p>$49</p>"
        await never()

    with public_web({SHOP: httpx.Response(200, content=_slow())}):
        looked = await fetch("u1", _page())
    assert looked == Unseen(BlindReason.UNREACHABLE, "it didn't answer")


@pytest.mark.parametrize("status", [200, 301, 401, 403, 499])
async def test_a_site_is_up_when_it_answers_at_all(web: Web, status: int) -> None:
    web.put(SHOP, "", status)
    assert await answers(SHOP) is None


async def test_a_site_is_down_when_it_fails_or_says_nothing(web: Web) -> None:
    web.put(SHOP, "", 500)
    failed = Unseen(BlindReason.UNREACHABLE, "it answers with an error (500)")
    assert await answers(SHOP) == failed
    web.cut(SHOP)
    assert await answers(SHOP) == Unseen(BlindReason.UNREACHABLE, "it doesn't answer")


async def test_a_site_is_asked_whether_it_is_up_as_a_browser_asks() -> None:
    with public_web({SHOP: httpx.Response(200)}) as web:
        assert await answers(SHOP) is None
        [asked] = [call.request for call in web.calls]
    assert (asked.method, asked.headers["user-agent"]) == ("GET", BROWSER_UA)


async def test_a_page_many_watch_is_read_once_a_round_and_an_app_for_each_user() -> None:
    seen: list[tuple[str, str]] = []

    async def _fetch(user_id: str, source: WatchSource) -> Fetched:
        seen.append((user_id, source.label))
        return Page(source.url or "app", "", ())

    fetches = Fetches()
    shop, mail = _page(), _app()
    with patch.object(fetching, "fetch", _fetch):
        for user in ("u1", "u2", "u1"):
            # What each calls it does not make it another page.
            await fetches.fetch(user, shop.model_copy(update={"label": user}))
            await fetches.fetch(user, mail)
        for change in (
            {"rung": WatchRung.BROWSER, "label": "drawn"},
            {"url": f"{SHOP}/2", "label": "another"},
            {"url": None, "query": "desks", "label": "search"},
        ):
            await fetches.fetch("u2", shop.model_copy(update=change))
        for change in ({"tool": "OTHER", "label": "tool"}, {"arguments": {}, "label": "asked"}):
            await fetches.fetch("u1", mail.model_copy(update=change))
    assert seen == [
        ("u1", "u1"),
        ("u1", "Mail"),
        ("u2", "Mail"),
        *(("u2", label) for label in ("drawn", "another", "search")),
        *(("u1", label) for label in ("tool", "asked")),
    ]


async def test_a_search_that_finds_nothing_is_not_an_answer(web: Web) -> None:
    source = WatchSource(rung=WatchRung.FEED, label="Acme", query="Acme news")
    looked = await fetch("u1", source)
    assert looked == Unseen(BlindReason.UNREACHABLE, "the search didn't answer")
    first = SearchResultItem(
        url="https://news.example/1", title="Acme sold", content="For good", published_date="May 2"
    )
    second = SearchResultItem(url="https://news.example/2")
    search = AsyncMock(return_value=[first, second])
    with patch.object(fetching, "search_for_watch", search):
        found = await fetch("u1", source)
    search.assert_awaited_once_with("Acme news", WATCH_SEARCH_RESULTS)
    assert found == Page(
        "search:Acme news",
        "Acme news",
        (
            Line(
                "Acme sold", FEED_PATH, first.url, frozenset({first.url}), detail="May 2 For good"
            ),
            Line(second.url, FEED_PATH, second.url, frozenset({second.url})),
        ),
        is_feed=True,
    )


async def test_a_search_no_provider_could_run_is_not_an_answer_either() -> None:
    down = AsyncMock(side_effect=SearchUnavailableError())
    with patch.object(fetching, "search_for_watch", down):
        looked = await fetch(
            "u1", WatchSource(rung=WatchRung.FEED, label="Acme", query="Acme news")
        )
    assert looked == Unseen(BlindReason.UNREACHABLE, "the search didn't answer")


async def _config_for(user_id: str) -> dict[str, str]:
    return {"of": user_id}


@pytest.fixture
def dispatch() -> Iterator[AsyncMock]:
    with (
        patch.object(fetching, "dispatch_config_for", _config_for),
        patch.object(fetching, "dispatch_tool", AsyncMock()) as tool,
    ):
        yield tool


def _failed(kind: DispatchErrorKind) -> ToolExecutionResult:
    error = DispatchError(kind=kind, detail="", hint="")
    return ToolExecutionResult(ok=False, resolved_name="GMAIL_FETCH_EMAILS", error=error)


def _answered(output: str) -> ToolExecutionResult:
    return ToolExecutionResult(ok=True, resolved_name="GMAIL_FETCH_EMAILS", output=output)


async def test_a_connected_app_is_only_ever_read(dispatch: AsyncMock) -> None:
    dispatch.return_value = _answered('{"messages": [{"id": "1", "subject": "Hi"}]}')
    looked = await fetch("u1", _app())
    assert isinstance(looked, Page)
    assert [line.text for line in looked.lines] == ["1", "Hi"]
    assert looked.url == "app:GMAIL_FETCH_EMAILS"
    assert last_await(dispatch).kwargs == {
        "user_id": "u1",
        "tool_name": "GMAIL_FETCH_EMAILS",
        "data": {"query": "from:sam"},
        "config": {"of": "u1"},
        "space": ToolSpace(AllowedEffect.READ_ONLY, Exposure.INTERNAL, integration_only=True),
    }


@pytest.mark.parametrize(
    ("answer", "seen"),
    [
        (
            _failed(DispatchErrorKind.TIMEOUT),
            Unseen(BlindReason.UNREACHABLE, "the app didn't answer"),
        ),
        (
            _failed(DispatchErrorKind.READ_ONLY),
            Unseen(BlindReason.SIGNED_OUT, "I've lost access to the app"),
        ),
        (
            _failed(DispatchErrorKind.UNKNOWN_TOOL),
            Unseen(BlindReason.PAGE_CHANGED, "the app no longer offers it"),
        ),
        (
            _answered('{"successful": false, "error": "rate limited", "data": {}}'),
            Unseen(BlindReason.UNREACHABLE, "the app didn't answer"),
        ),
        (
            _answered("Error: rate limited, try again later"),
            Unseen(BlindReason.UNREACHABLE, "the app didn't answer"),
        ),
    ],
)
async def test_an_app_that_fails_is_never_read_as_an_empty_answer(
    dispatch: AsyncMock, answer: ToolExecutionResult, seen: Unseen
) -> None:
    dispatch.return_value = answer
    assert await fetch("u1", _app()) == seen


async def test_a_watch_that_names_nothing_to_read_is_a_fault_and_not_a_quiet_one() -> None:
    with pytest.raises(ValueError, match="names nothing to read"):
        await fetch("u1", WatchSource(rung=WatchRung.PAGE, label="Desk"))
