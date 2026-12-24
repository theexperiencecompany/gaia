"""Reading whatever a site sends into lines: what a person would read there, and where it stands."""

import json

import pytest

from app.services.tasks.watching import documents
from app.services.tasks.watching.documents import TooLongError, json_page, read_page
from app.services.tasks.watching.numbers import (
    currency_in,
    currency_of,
    numbers_in,
    shape,
    whole_prices,
)
from app.services.tasks.watching.page import Page

URL = "https://shop.example/desk"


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
        ("1.085 USD per euro", 1.085),
        ("-4.5°C", -4.5),
        ("−12", -12),
        ("1.234.567", 1234567),
        ("Now $49.", 49),
        ("It fell to 1.5.", 1.5),
        ("-0,125", -0.125),
        ("1,234,567.89", 1234567.89),
    ],
)
def test_a_number_is_read_the_way_a_person_reads_it(text: str, number: float) -> None:
    assert numbers_in(text) == [number]


@pytest.mark.parametrize("text", ["Sold out", "", "--"])
def test_words_hold_no_number(text: str) -> None:
    assert numbers_in(text) == []


def test_every_number_of_a_line_is_read_in_order() -> None:
    assert numbers_in("Was $1,299, now $999.50 (save 23%)") == [1299, 999.5, 23]


@pytest.mark.parametrize(
    ("text", "currency"),
    [
        ("$5", "$"),
        ("5 USD", "$"),
        ("EUR 5", "€"),
        ("5 €", "€"),
        ("Rs 500", "₹"),
        ("R$ 5", "R$"),
        ("5", None),
    ],
)
def test_a_currency_has_one_name_however_it_is_written(text: str, currency: str | None) -> None:
    assert currency_in(text) == currency


@pytest.mark.parametrize(
    ("text", "which", "currency"),
    [
        ("1.00 USD = 92.87 INR", 0, "$"),
        ("1.00 USD = 92.87 INR", 1, "₹"),
        ("$20 (about €18)", 1, "€"),
        ("Price in USD: 20", 0, "$"),
        ("$1 off, was €20, now 18", 2, None),
        ("20", 0, None),
        ("Free", 0, None),
    ],
)
def test_a_number_is_in_the_currency_written_against_it(
    text: str, which: int, currency: str | None
) -> None:
    assert currency_of(text, which) == currency


def test_the_last_digits_of_a_rate_drawn_smaller_belong_to_it() -> None:
    page = _html("<p>1.00 USD = <b>92.87<span>2069</span></b> INR</p><div>1.08<i>51</i> USD</div>")
    assert _texts(page) == ["1.00 USD = 92.872069 INR", "1.0851 USD"]
    assert _texts(_html("<p>$89.99<b>20% off</b></p>")) == ["$89.99 20% off"]


def test_a_price_drawn_in_pieces_is_one_price() -> None:
    assert whole_prices("$ 89 . 99") == "$89.99"


def test_a_line_keeps_its_shape_while_its_number_moves() -> None:
    assert shape("Now  $1,299.99") == shape("now $12")
    assert shape("Now $12") != shape("From $12")


def _texts(page: Page) -> list[str]:
    return [line.text for line in page.lines]


def _html(body: str, head: str = "<title>Desk</title>") -> Page:
    return read_page(f"<html><head>{head}</head><body>{body}</body></html>", URL)


def test_a_page_is_read_as_a_person_sees_it() -> None:
    page = _html(
        "<h1>Oak <em>desk</em></h1><script>var price = 1</script><style>.a{}</style>"
        "<p hidden>$1</p><p style='display: none'>$2</p><template><p>$3</p></template>"
        "<div><span>$</span><span>89</span><span>.99</span></div><p>In stock<br>Ships today</p>"
    )
    assert page.title == "Desk"
    assert _texts(page) == ["Oak desk", "$89.99", "In stock Ships today"]
    assert [line.heading for line in page.lines] == ["", "Oak desk", "Oak desk"]


def test_a_page_that_leaves_out_its_body_tag_is_read_all_the_same() -> None:
    page = read_page("<title>Desk</title><header>Shop</header><main><p>$90</p></main>", URL)
    assert _texts(page) == ["Shop", "$90"]


def test_what_react_sends_late_is_read_though_it_comes_hidden() -> None:
    page = _html("<p>Rates</p><div hidden id='S:0'><b>92.87</b></div><div hidden id='menu'>x</div>")
    assert _texts(page) == ["Rates", "92.87"]


def test_what_a_page_crosses_out_is_marked() -> None:
    page = _html("<p><s>$120</s> $90</p>")
    assert _texts(page) == ["~$120~ $90"]


def test_a_name_and_its_state_stand_in_one_row() -> None:
    page = _html(
        "<ul><li><b>API</b><p>Operational</p></li><li><b>Actions</b><p>Degraded</p></li></ul>"
    )
    rows = [line.row for line in page.lines]
    assert rows[0] == rows[1] != rows[2] == rows[3]
    assert min(rows) >= 0


def test_a_link_leads_to_one_address_whatever_tracking_hangs_on_it() -> None:
    page = _html(
        "<p><a href='/a?utm_source=x&id=7'>One</a></p>"
        "<p><a href='https://www.shop.example/a/?id=7&ref=home#top'>Two</a></p>"
        "<p><a href='javascript:void(0)'>Three</a></p>"
    )
    assert [line.link for line in page.lines] == [
        "https://shop.example/a?id=7",
        "https://shop.example/a?id=7",
        None,
    ]


@pytest.mark.parametrize(
    "described",
    [
        {"@type": "Product", "name": "Desk", "offers": {"price": "49.00"}},
        {"@graph": [{"@type": "WebPage"}, {"name": "Desk", "offers": [{"price": 49.00}]}]},
        [{"@type": "BreadcrumbList"}, {"name": "Desk", "offers": {"price": "49.00"}}],
    ],
)
def test_a_price_is_found_however_a_shop_describes_it(described: object) -> None:
    page = _html(
        "<p>Desk</p>",
        '<script type="application/ld+json">{broken</script>'
        f'<script type="application/ld+json">{json.dumps(described)}</script>',
    )
    [price] = [line for line in page.lines if line.path.endswith("price")]
    assert numbers_in(price.text) == [49]
    assert (price.is_data, price.heading, price.row) == (True, "Desk", -1)


def test_a_page_names_its_feeds() -> None:
    page = _html("<p>x</p>", "<link rel='alternate' type='application/rss+xml' href='/feed'>")
    assert page.feeds == ("https://shop.example/feed",)


@pytest.mark.parametrize("sent", ["", "   ", "<!-- nothing -->", "\x00"])
def test_a_page_with_nothing_on_it_has_no_lines(sent: str) -> None:
    assert read_page(sent, URL).lines == ()


def test_a_json_answer_is_read_field_by_field_its_entries_told_apart() -> None:
    page = read_page('{"jobs": [{"title": "Cook", "open": true}, {"title": "Driver"}]}', URL)
    assert page.is_json
    assert [(line.path, line.text, line.heading, line.row) for line in page.lines] == [
        ("json:jobs[].title", "Cook", "Cook", 0),
        ("json:jobs[].open", "true", "Cook", 0),
        ("json:jobs[].title", "Driver", "Driver", 1),
    ]


def test_a_json_list_with_nothing_in_it_is_seen_to_be_there() -> None:
    page = read_page('{"jobs": [], "page": 1}', URL)
    assert [(line.path, line.text) for line in page.lines] == [
        ("json:jobs[]", "(nothing)"),
        ("json:page", "1"),
    ]


def test_a_json_answer_too_long_to_read_whole_is_not_read_in_part(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(documents, "_JSON_LINES_MAX", 3)
    assert len(json_page([1, 2], URL).lines) == 2
    with pytest.raises(TooLongError):
        json_page([1, 2, 3], URL)


def test_a_feed_is_read_rss_or_atom_alike() -> None:
    rss = (
        "<rss><channel><title>Blog</title><item><guid>7</guid><title>Hello</title>"
        "<link>https://x.example/1</link><description>&lt;b&gt;All&lt;/b&gt; of it</description>"
        "</item></channel></rss>"
    )
    atom = (
        '<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Blog</title>'
        '<entry><id>7</id><title>Hello</title><link href="https://x.example/1"/>'
        "<summary>All of it</summary></entry></feed>"
    )
    for sent in (rss, atom):
        page = read_page(sent, URL)
        assert (page.is_feed, page.title) == (True, "Blog")
        [line] = page.lines
        assert (line.text, line.link, line.names, line.detail) == (
            "Hello",
            "https://x.example/1",
            {"7"},
            "All of it",
        )


def test_a_feed_without_a_title_does_not_take_its_first_entrys() -> None:
    sent = "<rss><channel><item><guid>1</guid><title>One</title></item></channel></rss>"
    assert read_page(sent, URL).title == ""


@pytest.mark.parametrize(
    ("entry", "said"),
    [
        ("<guid>g1</guid>", "g1"),
        ("<link>https://x.example/1</link>", "https://x.example/1"),
        ("<title>One</title>", "One"),
        ("<guid>g1</guid><description>Words only</description>", "Words only"),
    ],
)
def test_a_post_is_called_by_the_best_name_it_has_and_an_empty_one_is_none(
    entry: str, said: str
) -> None:
    page = read_page(f"<rss><channel><item>{entry}</item><item></item></channel></rss>", URL)
    assert _texts(page) == [said]


@pytest.mark.parametrize(
    "sent",
    [
        "<rss><channel></channel></rss>",
        '<feed xmlns="http://www.w3.org/2005/Atom"></feed>',
        '<?xml version="1.0"?><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"></rdf:RDF>',
    ],
)
def test_a_feed_with_no_posts_yet_is_a_feed(sent: str) -> None:
    page = read_page(sent, URL)
    assert (page.is_feed, page.lines) == (True, ())


def test_a_feed_that_attacks_the_reader_is_not_read_as_one() -> None:
    sent = '<!DOCTYPE x [<!ENTITY a "boom"><!ENTITY b "&a;&a;">]><rss><item><guid>&b;</guid></item></rss>'
    assert not read_page(sent, URL).is_feed
