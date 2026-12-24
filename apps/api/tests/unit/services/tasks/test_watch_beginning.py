"""Starting a watch: what is refused, what it starts from, and how often it looks."""

import httpx
import pytest

from app.schemas.tasks import WatchTriggerInput
from app.services.tasks.watching.beginning import Watching, begin_watching
from app.utils.errors import AppError
from tests.unit.services.tasks.public_web import public_web

PAGE = "https://shop.example/desk"
SHOWS = httpx.Response(200, html="<b id='p'>$120</b><li>One</li><li>Two</li>")
PICK: dict[str, object] = {"kind": "css", "at": "#p"}
UNDER_100: dict[str, object] = {"direction": "below", "value": 100}


def _asked(
    template: str = "threshold",
    condition: dict[str, object] | None = None,
    every: int = 1,
    **source: object,
) -> WatchTriggerInput:
    return WatchTriggerInput.model_validate(
        {
            "sentence": "tell me",
            "template": template,
            "source": {"rung": "page", "label": "Desk", "url": PAGE, "pick": PICK, **source},
            "condition": UNDER_100 if condition is None else condition,
            "every_minutes": every,
        }
    )


async def _begun(asked: WatchTriggerInput, answer: httpx.Response | Exception = SHOWS) -> Watching:
    with public_web({PAGE: answer}):
        return await begin_watching(asked)


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        (_asked(condition={"direction": "below"}), "Say what number to watch for, and which side"),
        (_asked(condition={"value": 100}), "Say what number to watch for, and which side"),
        (_asked("reply_by", {}, rung="agent"), "Say when the reply is due"),
        (_asked(url=None), "This watch needs the address of what it watches"),
        (_asked(url="http://127.0.0.1/admin"), "GAIA can only watch public web addresses"),
        (_asked(pick=None), "This watch doesn't say what to read there"),
        (_asked(rung="api"), "An API is read by a path into its answer"),
    ],
    ids=["no number", "no side", "no deadline", "no address", "inside", "nothing to read", "api"],
)
async def test_a_watch_that_leaves_out_what_it_needs_is_refused(
    asked: WatchTriggerInput, why: str
) -> None:
    with pytest.raises(AppError, match=f"^{why}"):
        await _begun(asked)


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (httpx.Response(401), "GAIA can't watch Desk: it asks for a sign-in"),
        (httpx.ConnectError("no route"), "GAIA can't watch Desk: it didn't answer"),
        (httpx.Response(200, html="<b id='p'>Call us</b>"), "Desk doesn't read as a number"),
    ],
    ids=["sign-in", "silent", "no number"],
)
async def test_a_page_gaia_cannot_read_is_refused_with_why(
    answer: httpx.Response | Exception, why: str
) -> None:
    with pytest.raises(AppError) as refused:
        await _begun(_asked(), answer)
    assert refused.value.message == why


@pytest.mark.parametrize(
    ("limit", "starts_from"),
    [
        ({"direction": "below", "value": 100}, "$120"),
        ({"direction": "below", "value": 120}, "$120"),
        ({"direction": "below", "value": 121}, None),
        ({"direction": "above", "value": 121}, "$120"),
        ({"direction": "above", "value": 120}, "$120"),
        ({"direction": "above", "value": 100}, None),
    ],
    ids=str,
)
async def test_a_limit_already_passed_is_left_for_the_first_check_to_tell(
    limit: dict[str, object], starts_from: str | None
) -> None:
    begun = await _begun(_asked(condition=limit))
    assert (begun.watch.last_value, begun.says) == (starts_from, "$120")


async def test_a_status_starts_from_what_it_is_now() -> None:
    assert (await _begun(_asked("state", {}))).watch.last_value == "$120"


async def test_a_list_starts_from_everything_already_on_it() -> None:
    begun = await _begun(_asked("new_items", {}, pick={"kind": "css", "at": "li"}))
    assert (begun.keys, begun.watch.last_value) == ({"One", "Two"}, None)


@pytest.mark.parametrize(
    ("template", "rung"),
    [("open", "page"), ("reply_by", "page"), ("threshold", "agent")],
)
async def test_what_only_gaia_can_look_at_is_not_read_and_looked_at_once_a_day(
    template: str, rung: str
) -> None:
    due = {**UNDER_100, "reply_by": "2027-01-08T18:00:00+05:30"}
    begun = await _begun(_asked(template, due, rung=rung, url=None), RuntimeError("was read"))
    assert (begun.says, begun.watch.every_minutes) == (None, 1440)
    assert not begun.watch.confirm_twice


@pytest.mark.parametrize(
    ("asked", "minutes", "twice"),
    [
        (_asked(), 15, True),
        (_asked(every=600), 600, True),
        (_asked("new_items", {}, pick={"kind": "css", "at": "li"}), 15, False),
        (_asked("uptime", {}, pick=None), 1, True),
        (_asked("uptime", {}, rung="api", pick=None), 1, True),
        (_asked("state", {}, rung="api", pick={"kind": "json", "at": "price"}), 1, False),
    ],
    ids=["a page", "a page now and then", "a list", "a site", "an api that is up", "an api"],
)
async def test_how_often_it_looks_and_whether_it_looks_twice_before_telling(
    asked: WatchTriggerInput, minutes: int, twice: bool
) -> None:
    answer = SHOWS if asked.source.rung.value == "page" else httpx.Response(200, json={"price": 5})
    watch = (await _begun(asked, answer)).watch
    assert (watch.every_minutes, watch.confirm_twice) == (minutes, twice)


async def test_a_feed_needs_no_place_to_read() -> None:
    feed = httpx.Response(200, text="<rss><channel><item><guid>1</guid></item></channel></rss>")
    begun = await _begun(_asked("new_items", {}, rung="feed", pick=None), feed)
    assert (begun.keys, begun.watch.every_minutes, begun.watch.confirm_twice) == ({"1"}, 1, False)


async def test_the_watch_keeps_what_was_asked() -> None:
    asked = _asked("state", {"target": "Sold"})
    watch = (await _begun(asked)).watch
    assert (watch.sentence, watch.source, watch.condition) == (
        "tell me",
        asked.source,
        asked.condition,
    )
