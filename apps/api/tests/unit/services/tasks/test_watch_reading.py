"""Reading numbers, lists and values out of whatever a site sends."""

from collections.abc import AsyncGenerator
import json

import httpx
import pytest

from app.constants.tasks import (
    WATCH_ITEMS_MAX,
    WATCH_READ_MAX_BYTES,
    WATCH_READ_SECONDS,
    WATCH_VALUE_MAX_CHARS,
    BlindReason,
)
from app.models.task_models import TaskWatch
from app.services.tasks.watching.judging import number_in
from app.services.tasks.watching.sources import Item, Reading, Seen, Unseen, pick_out, read
from app.utils.favicon_utils import BROWSER_UA
from tests.unit.services.tasks.public_web import INSIDE, public_web

#: A page read by whichever parser is installed would read differently on another machine.
pytestmark = pytest.mark.filterwarnings("error::bs4.GuessedAtParserWarning")


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("$1,299.99", 1299.99),
        ("1.299,99 €", 1299.99),
        ("1.299 €", 1299),
        ("€ 12,50", 12.5),
        ("₹1,24,999", 124999),
        ("₹1,24,999.50", 124999.5),
        ("CHF 1'299.00", 1299),
        ("1 299,00 kr", 1299),
        ("1\u202f299,00 €", 1299),
        ("R$ 3.499,90", 3499.9),
        ("$1,299", 1299),
        ("0.125 BTC", 0.125),
        ("0,125", 0.125),
        ("-0,125", -0.125),
        ("1.085 USD per euro", 1.085),
        ("-4.5°C", -4.5),
        ("−12", -12),
        ("1.234.567", 1234567),
        ("Now $49.", 49),
        ("It fell to 1.5.", 1.5),
        ("1,234,567.89", 1234567.89),
        ("From 20 to 30", 20),
        ("Sold out", None),
        ("", None),
        ("--", None),
    ],
)
def test_a_number_is_read_the_way_a_person_reads_it(text: str, number: float | None) -> None:
    assert number_in(text) == number


def _watch(rung: str, pick: dict[str, object] | None, template: str = "state") -> TaskWatch:
    source = {"rung": rung, "label": "x", "url": "https://x.example/", "pick": pick}
    return TaskWatch.model_validate(
        {
            "sentence": "x",
            "template": template,
            "source": source,
            "condition": {},
            "every_minutes": 5,
        }
    )


@pytest.mark.parametrize(
    ("path", "found"),
    [
        ("a.b", "7"),
        ("list[1].name", "two"),
        ("list.name", "one"),
        ("yes", "true"),
        ("no", "false"),
        ("zero", "0"),
        ("a", None),
        ("nothing", None),
        ("missing.deep", None),
        ("list[2].name", None),
        ("a[0]", None),
        ("a.b.c", None),
    ],
)
def test_a_path_into_json(path: str, found: str | None) -> None:
    said = {
        "a": {"b": 7},
        "list": [{"name": "one"}, {"name": "two"}],
        "yes": True,
        "no": False,
        "zero": 0,
        "nothing": None,
    }
    seen = pick_out(_watch("api", {"kind": "json", "at": path}), json.dumps(said))
    if found is None:
        assert seen == Unseen(BlindReason.PAGE_CHANGED)
    else:
        assert seen == Seen(value=found)


@pytest.mark.parametrize(
    "described",
    [
        {"@type": "Product", "offers": {"price": "49.00"}},
        {"@type": "Product", "offers": [{"price": "49.00"}]},
        {"@type": "Product", "offers": [{"price": "49.00"}, {"price": "99.00"}]},
        [{"@type": "BreadcrumbList"}, {"@type": "Product", "offers": {"price": "49.00"}}],
        {"@graph": [{"@type": "WebPage"}, {"@type": "Product", "offers": {"price": "49.00"}}]},
    ],
)
def test_a_price_is_found_however_a_shop_describes_it(described: object) -> None:
    page = (
        '<script>{"offers": {"price": "1.00"}}</script>'
        '<script type="application/ld+json">{broken</script>'
        f'<script type="application/ld+json">{json.dumps(described)}</script>'
    )
    watch = _watch("page", {"kind": "json_ld", "at": "offers.price"})
    assert pick_out(watch, page) == Seen(value="49.00")


def test_a_list_on_a_page_names_each_thing_by_its_link() -> None:
    page = "<ul><li><a href='/a'>Flat A</a></li><li><a href='/b'>Flat  B</a></li></ul>"
    watch = _watch("page", {"kind": "css", "at": "li"}, "new_items")
    assert pick_out(watch, page) == Seen(
        items=(Item("/a", "Flat A", "/a"), Item("/b", "Flat B", "/b"))
    )


def test_an_atom_feed_is_read_like_an_rss_one() -> None:
    feed = (
        '<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><id>tag:1</id>'
        '<title>Hello</title><link href="https://x.example/1"/></entry></feed>'
    )
    assert pick_out(_watch("feed", None, "new_items"), feed) == Seen(
        items=(Item("tag:1", "Hello", "https://x.example/1"),)
    )


@pytest.mark.parametrize(
    "sent",
    [
        "<html><body>Not a feed</body></html>",
        "",
        '<!DOCTYPE x [<!ENTITY a "boom"><!ENTITY b "&a;&a;">]><rss><item><guid>&b;</guid></item></rss>',
    ],
)
def test_what_is_not_a_feed_or_attacks_the_reader_is_out_of_sight(sent: str) -> None:
    assert pick_out(_watch("feed", None, "new_items"), sent) == Unseen(BlindReason.PAGE_CHANGED)


PAGE = "https://shop.example/desk"
PRICE = _watch("page", {"kind": "css", "at": "#p"})
UPTIME = _watch("page", None, "uptime")


async def _read(answer: httpx.Response | Exception, watch: TaskWatch = PRICE) -> Reading:
    with public_web({"https://x.example/": answer}):
        return await read(watch)


async def test_a_page_is_asked_for_the_way_a_browser_does_and_not_waited_on_forever() -> None:
    moved = httpx.Response(301, headers={"location": PAGE})
    here = httpx.Response(200, html="<b id='p'>$49</b>")
    with public_web({"https://x.example/": moved, PAGE: here}) as web:
        assert await read(PRICE) == Seen(value="$49")
        asked = [call.request for call in web.calls]
    assert [(each.method, str(each.url)) for each in asked] == [
        ("GET", "https://x.example/"),
        ("GET", PAGE),
    ]
    assert {each.headers["user-agent"] for each in asked} == {BROWSER_UA}
    assert asked[0].extensions["timeout"]["read"] == WATCH_READ_SECONDS


async def test_a_page_that_points_inside_the_house_is_never_opened() -> None:
    moved = httpx.Response(302, headers={"location": f"http://{INSIDE}/secrets"})
    assert await _read(moved) == Unseen(BlindReason.UNREACHABLE)


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (httpx.Response(400), BlindReason.UNREACHABLE),
        (httpx.Response(401), BlindReason.SIGNED_OUT),
        (httpx.Response(403), BlindReason.BLOCKED),
        (httpx.Response(404), BlindReason.PAGE_CHANGED),
        (httpx.Response(410), BlindReason.PAGE_CHANGED),
        (httpx.Response(429), BlindReason.BLOCKED),
        (httpx.Response(503), BlindReason.UNREACHABLE),
        (httpx.Response(999), BlindReason.BLOCKED),
        (httpx.ConnectTimeout("slow"), BlindReason.UNREACHABLE),
    ],
    ids=lambda case: str(getattr(case, "status_code", case)),
)
async def test_a_page_that_gives_no_answer_says_why(
    answer: httpx.Response | Exception, why: BlindReason
) -> None:
    assert await _read(answer) == Unseen(why)


@pytest.mark.parametrize(
    ("answer", "state"),
    [
        (httpx.Response(200), "up"),
        (httpx.Response(404), "up"),
        (httpx.Response(500), "down"),
        (httpx.Response(503), "down"),
        (httpx.ConnectError("no route"), "down"),
    ],
    ids=lambda case: str(getattr(case, "status_code", case)),
)
async def test_a_site_is_down_when_it_breaks_or_does_not_answer(
    answer: httpx.Response | Exception, state: str
) -> None:
    assert await _read(answer, UPTIME) == Seen(value=state)


@pytest.mark.parametrize(
    ("sent", "kind", "said"),
    [
        ("49 €".encode("cp1252"), "text/html; charset=windows-1252", "49 €"),
        ("49 €".encode(), "text/html", "49 €"),
        ("49 €".encode(), "text/html; charset=nonsense", "49 €"),
        (b"49 \xff", "text/html; charset=utf-8", "49 \ufffd"),
    ],
)
async def test_a_page_is_read_in_the_letters_it_is_written_in(
    sent: bytes, kind: str, said: str
) -> None:
    page = httpx.Response(
        200, content=b"<b id='p'>" + sent + b"</b>", headers={"content-type": kind}
    )
    assert await _read(page) == Seen(value=said)


async def test_only_the_start_of_a_huge_page_is_taken_in() -> None:
    async def _endless() -> AsyncGenerator[bytes]:
        yield (price := b"<b id='p'>$49</b>")
        yield b" " * (WATCH_READ_MAX_BYTES - len(price))
        raise httpx.ReadError("still sending")

    assert await _read(httpx.Response(200, content=_endless())) == Seen(value="$49")


async def test_what_is_past_the_start_of_a_huge_page_is_not_there() -> None:
    late = b" " * WATCH_READ_MAX_BYTES + b"<b id='p'>$49</b>"
    assert await _read(httpx.Response(200, content=late)) == Unseen(BlindReason.PAGE_CHANGED)


async def test_a_watch_that_does_not_say_what_to_read_is_a_mistake_in_the_code() -> None:
    nowhere = PRICE.model_copy(update={"source": PRICE.source.model_copy(update={"url": None})})
    with pytest.raises(ValueError, match="on x names no address"):
        await read(nowhere)
    with pytest.raises(ValueError, match="on x does not say what to read"):
        pick_out(_watch("page", None), "<p>hello</p>")


@pytest.mark.parametrize(
    ("page", "said"),
    [
        ("<meta id='p' content='49.00'>", "49.00"),
        ("<b id='p'>$<i>49</i>\n  <s>99</s></b>", "$ 49 99"),
        (f"<b id='p'>{'9' * 500}</b>", "9" * WATCH_VALUE_MAX_CHARS),
    ],
)
def test_a_value_reads_as_it_does_on_the_page(page: str, said: str) -> None:
    assert pick_out(PRICE, page) == Seen(value=said)


@pytest.mark.parametrize(
    ("page", "why"),
    [
        ("<p>Are you</p>\n <p>a human?</p>", BlindReason.BLOCKED),
        ("<p>Access <b>denied</b></p>", BlindReason.BLOCKED),
        ("<p>This desk is gone</p>", BlindReason.PAGE_CHANGED),
        # Long enough to be a page that only mentions one.
        ("captcha" + "x" * 2992, BlindReason.BLOCKED),
        ("captcha" + "x" * 2993, BlindReason.PAGE_CHANGED),
    ],
    ids=["words apart", "words together", "no wall", "short", "long"],
)
def test_a_wall_in_front_of_a_page_is_told_from_a_page_that_changed(
    page: str, why: BlindReason
) -> None:
    assert pick_out(PRICE, page) == Unseen(why)


def test_a_page_that_describes_nothing_has_no_price() -> None:
    watch = _watch("page", {"kind": "json_ld", "at": "offers.price"})
    assert pick_out(watch, "<p>$49</p>") == Unseen(BlindReason.PAGE_CHANGED)


@pytest.mark.parametrize(
    ("entries", "items"),
    [
        (["a", 2], (Item("a", "a"), Item("2", "2"))),
        ([{"id": 7, "name": "Cook"}], (Item("7", "Cook"),)),
        ([{"id": 7}, {"name": "Cook"}], (Item("7", "7"), Item("Cook", "Cook"))),
        ([{"other": 1}, None, ["x"]], ()),
        ([], ()),
        (list(range(500)), tuple(Item(str(n), str(n)) for n in range(WATCH_ITEMS_MAX))),
    ],
    ids=["words", "id and name", "one of them", "neither", "empty", "endless"],
)
def test_a_list_an_api_sends(entries: list[object], items: tuple[Item, ...]) -> None:
    pick: dict[str, object] = {
        "kind": "json",
        "at": "jobs",
        "id_key": "id",
        "title_key": "name",
    }
    assert pick_out(_watch("api", pick, "new_items"), json.dumps({"jobs": entries})) == Seen(
        items=items
    )


def test_a_list_nobody_named_the_parts_of_has_only_its_plain_entries() -> None:
    watch = _watch("api", {"kind": "json", "at": "jobs"}, "new_items")
    sent = json.dumps({"jobs": [{"null": "x"}, "Cook"]})
    assert pick_out(watch, sent) == Seen(items=(Item("Cook", "Cook"),))


@pytest.mark.parametrize("sent", ['{"jobs": "none"}', "{}"])
def test_what_is_not_a_list_is_out_of_sight(sent: str) -> None:
    watch = _watch("api", {"kind": "json", "at": "jobs"}, "new_items")
    assert pick_out(watch, sent) == Unseen(BlindReason.PAGE_CHANGED)


@pytest.mark.parametrize(
    ("at", "page", "items"),
    [
        ("a", "<a href='/a'>Flat A</a>", (Item("/a", "Flat A", "/a"),)),
        ("li", "<li><a id='top'></a><a href='/a'>Flat A</a></li>", (Item("/a", "Flat A", "/a"),)),
        ("li", "<li><a href='/a'><img></a></li>", (Item("/a", "/a", "/a"),)),
        ("li", "<li>Flat A</li>", (Item("Flat A", "Flat A"),)),
        # A gap in a list is not something new to tell.
        ("li", "<li>Flat A</li><li> </li>", (Item("Flat A", "Flat A"),)),
    ],
    ids=["a link", "a link inside", "only a picture", "no link", "a gap"],
)
def test_each_entry_of_a_list_on_a_page(at: str, page: str, items: tuple[Item, ...]) -> None:
    watch = _watch("page", {"kind": "css", "at": at}, "new_items")
    assert pick_out(watch, page) == Seen(items=items)


def test_a_page_without_the_list_is_out_of_sight() -> None:
    watch = _watch("page", {"kind": "css", "at": "li"}, "new_items")
    assert pick_out(watch, "<p>Moved</p>") == Unseen(BlindReason.PAGE_CHANGED)


@pytest.mark.parametrize(
    ("entry", "item"),
    [
        (
            "<guid>g1</guid><title>One\n  <b>two</b></title><link>https://x.example/1</link>",
            Item("g1", "One two", "https://x.example/1"),
        ),
        (
            "<title>One</title><link>https://x.example/1</link>",
            Item("https://x.example/1", "One", "https://x.example/1"),
        ),
        (
            "<link>https://x.example/1</link>",
            Item("https://x.example/1", "https://x.example/1", "https://x.example/1"),
        ),
        ("<title>One</title>", Item("One", "One")),
        ("<guid>g1</guid>", Item("g1", "g1")),
    ],
    ids=["all", "no id", "only a link", "only a title", "only an id"],
)
def test_a_post_is_known_by_the_best_name_it_has(entry: str, item: Item) -> None:
    sent = f"<rss><channel><item>{entry}</item><item></item></channel></rss>"
    assert pick_out(_watch("feed", None, "new_items"), sent) == Seen(items=(item,))


@pytest.mark.parametrize(
    "sent",
    [
        "<rss><channel></channel></rss>",
        '<feed xmlns="http://www.w3.org/2005/Atom"></feed>',
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"></rdf:RDF>',
    ],
)
def test_a_feed_with_no_posts_yet_is_a_feed(sent: str) -> None:
    assert pick_out(_watch("feed", None, "new_items"), sent) == Seen(items=())


def test_posts_count_whatever_holds_them_and_only_the_newest_are_taken() -> None:
    posts = "".join(f"<item><guid>{n}</guid></item>" for n in range(WATCH_ITEMS_MAX + 1))
    seen = pick_out(_watch("feed", None, "new_items"), f"<channel>{posts}</channel>")
    assert isinstance(seen, Seen)
    assert len(seen.items) == WATCH_ITEMS_MAX
