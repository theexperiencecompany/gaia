"""Which lines of a long page the model is shown: never without the one that was asked about."""

import pytest

from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.page import Line, Page
from app.services.tasks.watching.relevant import lines_worth_showing, worth_of_lines

URL = "https://shop.example/"


def _long_page() -> str:
    fill = "".join(f"<p>Paragraph {n} about nothing in particular at all</p>" for n in range(300))
    return f"<h1>Shop</h1>{fill}<h2>Desks</h2><p>Oak desk</p><p>$120</p><p>In stock</p>{fill}"


def test_of_a_long_page_what_was_asked_about_is_shown_with_what_stands_beside_it() -> None:
    page = read_page(_long_page(), URL)
    shown = lines_worth_showing(page, "tell me when the oak desk is under $100", limit=2000)
    texts = [page.lines[at].text for at in shown]
    assert {"Oak desk", "$120", "In stock"} <= set(texts)
    assert shown == sorted(shown)
    assert sum(map(len, texts)) < 3000


def test_of_a_long_answer_its_own_facts_are_shown_before_those_of_its_lists() -> None:
    files = ", ".join(f'{{"file": "x-{n}.whl", "digest": "{n:064}"}}' for n in range(400))
    page = read_page(
        f'{{"files": [{files}], "info": {{"license": "MIT", "version": "0.29"}}}}', URL
    )
    shown = lines_worth_showing(page, "tell me when 1.0 is out", limit=1500)
    assert {"MIT", "0.29"} <= {page.lines[at].text for at in shown}


def test_a_line_in_doubt_is_always_shown_and_a_short_page_is_shown_whole() -> None:
    page = read_page(_long_page(), URL)
    shown = lines_worth_showing(page, "the oak desk", limit=500, always=[250, len(page.lines)])
    assert 250 in shown
    assert len(page.lines) not in shown
    short = read_page("<p>One</p><p>Two</p>", URL)
    assert lines_worth_showing(short, "something else", limit=500) == [0, 1]


def _page(*texts: str) -> Page:
    return Page(URL, "", tuple(Line(text, "p") for text in texts))


#: A line of this many letters counts for twenty.
NOTHING, DESK = "nothing here", "oak desk one"


@pytest.mark.parametrize(
    ("desks_at", "limit", "shown"),
    [
        # With both of its neighbours, whatever the limit is.
        ([5], 10, [4, 5, 6]),
        ([0], 10, [0, 1]),
        ([1], 10, [0, 1, 2]),
        ([11], 10, [10, 11]),
        # What says nothing of it fills up to half of the limit, and no more.
        ([5], 100, [4, 5, 6]),
        ([5], 120, [0, 1, 4, 5, 6]),
        # What does say it goes on to the limit.
        ([5, 9], 59, [4, 5, 6]),
        ([5, 9], 60, [4, 5, 6, 8, 9, 10]),
        ([5, 9], 100, [4, 5, 6, 8, 9, 10]),
        # A page that fits is shown whole.
        ([5], 239, [0, 1, 2, 4, 5, 6]),
        ([5], 240, list(range(12))),
    ],
)
def test_what_says_it_is_shown_with_its_neighbours_up_to_the_limit(
    desks_at: list[int], limit: int, shown: list[int]
) -> None:
    page = _page(*(DESK if at in desks_at else NOTHING for at in range(12)))
    assert lines_worth_showing(page, "tell me about the desk", limit=limit) == shown


def test_what_only_stands_under_it_is_still_worth_more_than_nothing() -> None:
    lines = [Line(NOTHING, "p", heading="Desk" if at in (5, 9) else "") for at in range(12)]
    shown = lines_worth_showing(Page(URL, "", tuple(lines)), "about the desk", limit=100)
    assert shown == [4, 5, 6, 8, 9, 10]


def test_a_line_is_worth_what_it_says_where_it_stands_and_what_it_is() -> None:
    page = Page(
        URL,
        "",
        (
            Line("Lamp", "p"),
            Line("Oak desk", "main/h1"),
            Line("Desk of oak", "p"),
            Line("Now $120", "p", heading="Oak"),
            Line("Price on request", "p"),
            Line("Desk " + "x" * 195, "p"),
            Line("Desk " + "x" * 196, "p"),
            Line("120", "json:price", row=-1),
            Line("120", "json:a.b.price", row=-1),
            Line("red", "json:colour", row=0),
            Line("red", "json:colour", row=-1),
            Line("oak", "json:price", row=0),
        ),
    )
    # "desk" is said by four lines, "oak" by three.
    desk, oak = 1 / 3, 1 / (1 + 3**0.5)
    assert worth_of_lines(page, "tell me when it is under $100", "oak", "desk") == pytest.approx(
        [
            0,
            3 * (desk + oak) + 2,
            3 * (desk + oak) + 1.95,
            0.6 * oak + 1.2 + 1.9,
            1.85,
            3 * desk + 1.8,
            0.6 * (3 * desk + 1.75),
            3 + 1.7,
            2 + 1.65,
            1.6,
            1 + 1.55,
            3 * oak + 2 + 1.5,
        ]
    )
    assert worth_of_lines(page, "tell me about the oak desk")[3] == pytest.approx(0.6 * oak + 1.9)


def test_what_a_watch_is_called_counts_beside_what_was_asked() -> None:
    page = _page(*(DESK if at == 5 else NOTHING for at in range(12)))
    assert lines_worth_showing(page, "tell me", "the desk", limit=10) == [4, 5, 6]


def test_only_what_follows_closely_is_what_a_heading_is_about() -> None:
    lines = [Line("Desk", "h1"), *(Line("x", "p") for _ in range(27))]
    worth = worth_of_lines(Page(URL, "", tuple(lines)), "about lamps")
    assert worth[25] == pytest.approx(0.75)
    assert worth[26:] == [0, 0]
    assert worth_of_lines(_page("x", "y"), "about lamps") == [0, 0]
