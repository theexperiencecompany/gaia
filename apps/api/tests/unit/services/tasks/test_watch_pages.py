"""Reading whatever a site sends into lines: what a person would read there, and where it stands."""

import json

import pytest

from app.services.tasks.watching import documents
from app.services.tasks.watching.documents import FEED_PATH, TooLongError, json_page, read_page
from app.services.tasks.watching.lists import lists_on
from app.services.tasks.watching.numbers import (
    currency_in,
    currency_of,
    is_same_number,
    numbers_in,
    shape,
    whole_prices,
)
from app.services.tasks.watching.page import LINE_MAX_CHARS, Line, Page, data_lines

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
        # Nobody's number, and no reason to fail.
        ("1.2,3.4", 12.34),
    ],
)
def test_a_number_is_read_the_way_a_person_reads_it(text: str, number: float) -> None:
    assert numbers_in(text) == [number]


@pytest.mark.parametrize("text", ["Sold out", "", "--"])
def test_words_hold_no_number(text: str) -> None:
    assert numbers_in(text) == []


def test_nothing_quoted_is_no_number_and_no_currency() -> None:
    assert (numbers_in(None), currency_in(None)) == ([], None)


@pytest.mark.parametrize(
    ("one", "other", "is_same"),
    [(0, 0.005, True), (0, 0.006, False), (43210.0, 43214.0, True), (43210.0, 43215.0, False)],
)
def test_two_readings_are_one_number_however_each_was_rounded(
    one: float, other: float, is_same: bool
) -> None:
    assert is_same_number(one, other) is is_same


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
    assert shape("Now  $1,299.99") == shape("now $12") == "now $#"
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


@pytest.mark.parametrize(
    "opened", ["<div><p>Row</p>", "<b>Row", "<font><p>Row</p>", "<span><a href='/x'>Row</a>"]
)
def test_a_tag_left_open_all_through_a_page_hides_nothing_after_it(opened: str) -> None:
    """Each thing then lies inside the one before, a thousand deep, and what is new comes last."""
    page = _html(f"<h1>Desk</h1>{opened * 1000}<p>Now $49</p><p>In stock</p>")
    texts = _texts(page)
    assert (texts[0], texts[-2:]) == ("Desk", ["Now $49", "In stock"])
    assert " ".join(texts).count("Row") == 1000 or max(map(len, texts)) == LINE_MAX_CHARS


def test_what_lies_very_deep_keeps_its_order() -> None:
    page = _html("<div>" * 400 + "One<p>Two</p>Three<p>Four</p>" + "</div>Five" * 400)
    assert " ".join(_texts(page)) == " ".join(["One", "Two", "Three", "Four", *["Five"] * 400])


TERMS = "Your use of the shop is subject to these terms, which may change. " * 40


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (f"<p>{TERMS}</p>", f"<p>{TERMS} Disputes go to arbitration.</p>"),
        (json.dumps({"body": TERMS}), json.dumps({"body": f"{TERMS} Disputes go to arbitration."})),
    ],
    ids=["a page", "an answer"],
)
def test_what_is_added_at_the_end_of_a_long_text_is_seen(before: str, after: str) -> None:
    was, now = set(_texts(read_page(before, URL))), _texts(read_page(after, URL))
    assert " ".join(now) == f"{TERMS} Disputes go to arbitration.".replace("  ", " ")
    [new] = [text for text in now if text not in was]
    goes_on = [line.is_rest for line in read_page(after, URL).lines]
    assert goes_on == [False] + [True] * (len(now) - 1)
    assert new.endswith("which may change. Disputes go to arbitration.")
    assert max(map(len, now)) <= LINE_MAX_CHARS


def test_a_text_without_ends_is_cut_between_words_and_one_without_words_anywhere() -> None:
    words, letters = _texts(_html(f"<p>{'word ' * 100}</p>")), _texts(_html(f"<p>{'x' * 500}</p>"))
    assert [len(text.split()) for text in words] == [48, 48, 4]
    assert [len(text) for text in letters] == [240, 240, 20]


def test_a_file_of_text_is_read_line_by_line() -> None:
    sent = "# Changes\n\n## 2.1.0\n- <b> is kept & new\n\t- deeper\r\n## 2.0.0\n"
    page = read_page(sent, URL, is_plain=True)
    assert _texts(page) == ["# Changes", "## 2.1.0", "- <b> is kept & new", "- deeper", "## 2.0.0"]
    assert read_page('{"a": 1}', URL, is_plain=True).is_json
    assert _texts(read_page("<!DOCTYPE html><p>Hi</p>", URL, is_plain=True)) == ["Hi"]


def test_a_directorys_listing_is_a_list_of_its_files() -> None:
    rows = "\n".join(f'<a\nhref="v{n}.iso">v{n}.iso</a>  2027-01-0{n}  5M' for n in range(1, 4))
    page = _html(f"<h1>Index of /iso</h1><pre>Name  Size\n{rows}</pre><p>nginx</p>")
    assert _texts(page) == [
        "Index of /iso",
        "Name Size",
        "v1.iso 2027-01-01 5M",
        "v2.iso 2027-01-02 5M",
        "v3.iso 2027-01-03 5M",
        "nginx",
    ]
    [found] = [each for each in lists_on(page) if each.entries[0].link]
    assert [entry.link for entry in found.entries] == [
        f"https://shop.example/v{n}.iso" for n in range(1, 4)
    ]


@pytest.mark.parametrize("deep", range(115, 126))
def test_what_stands_after_a_box_at_any_depth_is_read_after_it(deep: int) -> None:
    page = _html("<div>" * deep + "<div>One<p>Two</p></div><p>Three</p>" + "</div>" * deep)
    assert _texts(page) == ["One", "Two", "Three"]


def test_a_page_is_in_the_letters_it_was_sent_in_whatever_it_says_of_itself() -> None:
    assert _texts(_html("<p>49 €</p>", "<meta charset='windows-1252'>")) == ["49 €"]


def test_all_that_lies_in_a_link_leads_where_it_leads() -> None:
    page = _html(
        "<a href='/1'><div><h3>Oak desk</h3><p>Pune <a>now</a></p></div></a><p>Terms</p>"
        "<a><div><p>Nowhere</p></div></a>"
    )
    assert [(line.text, line.link) for line in page.lines] == [
        ("Oak desk", "https://shop.example/1"),
        ("Pune now", "https://shop.example/1"),
        ("Terms", None),
        ("Nowhere", None),
    ]


def test_what_react_sends_late_is_read_though_it_comes_hidden() -> None:
    page = _html("<p>Rates</p><div hidden id='S:0'><b>92.87</b></div><div hidden id='menu'>x</div>")
    assert _texts(page) == ["Rates", "92.87"]


def test_a_line_knows_its_place_its_link_and_the_words_that_name_it() -> None:
    names = f"{'n' * 23} {'m' * 24} x2"
    page = _html(
        "<section id='outer'><main id='Shop'><div class='card buyBox'>"
        f"<p data-testid='price-now' class='{names}'>$49 <b>a month</b> <a href='/d'>Terms</a></p>"
        "</div></main></section><p>Oak</p><span><i class='tag'>New</i></span>"
    )
    assert page.lines == (
        Line(
            "$49 a month Terms",
            "section/main/div/p",
            "https://shop.example/d",
            frozenset({"price", "now", "n" * 23, "card", "buybox", "shop"}),
            row=0,
        ),
        Line("Oak", "p", row=0),
        Line("New", "span", row=0),
    )


def test_an_inline_thing_of_its_own_is_called_by_its_own_tag() -> None:
    page = _html("<p><b class='price'>$49</b></p><my-card>In <my-price>stock</my-price></my-card>")
    assert [(line.text, line.path) for line in page.lines] == [
        ("$49", "p/b"),
        ("In stock", "my-card"),
    ]


def test_the_words_of_nested_tags_are_one_line_and_its_first_link_counts() -> None:
    page = _html(
        "<p><b>Oak <i>desk</i> by <u hidden>nobody</u><x-by href='/no'>Ann</x-by>"
        "<a>, </a><a href='/yes'>new</a> <a href='/later'>here</a></b></p>"
    )
    [line] = page.lines
    assert (line.text, line.link) == ("Oak desk by Ann , new here", "https://shop.example/yes")


@pytest.mark.parametrize(
    ("row", "texts"),
    [
        ("<a href='/1'>One</a> | <a href='/2'>Two</a>", ["One", "Two"]),
        ("<a href='/1'>One</a><b>and</b><a href='/2'>Two</a>", ["One", "and", "Two"]),
        ("See <a href='/1'>One</a> and <a href='/2'>Two</a>", ["See One and Two"]),
        ("<a href='/1'>One</a> or", ["One or"]),
        ("<a href='/1'>One</a> |", ["One |"]),
        ("<b>One</b> | <b>Two</b>", ["One | Two"]),
    ],
)
def test_a_row_of_links_is_several_lines_and_a_sentence_with_links_is_one(
    row: str, texts: list[str]
) -> None:
    assert _texts(_html(f"<p>{row}</p>")) == texts


def test_a_line_stands_under_the_last_heading_that_said_something() -> None:
    page = _html(
        "<h1><div>Oak</div><div>desk</div></h1><p>One</p><h2></h2><p>Two</p>"
        f"<h3>{'x' * 90}</h3><p>Three</p>"
    )
    assert [line.heading for line in page.lines if line.path == "p"] == [
        "Oak desk",
        "Oak desk",
        "x" * 80,
    ]


def test_a_small_box_is_one_row_and_a_row_is_never_taken_into_another() -> None:
    def rows(body: str) -> list[int]:
        return [line.row for line in _html(body).lines]

    item = "<li><p>{}</p><p>Up</p></li>"
    three = "".join(item.format(x) for x in ("API", "Mail", "Web"))
    assert rows(f"<ul>{three}</ul><p>End</p>") == [0, 0, 1, 1, 2, 2, -1]
    assert rows(f"<ul>{item.format('API')}</ul><p>End</p>") == [0, 0, -1]
    assert rows(f"<div><p>{'x' * 158}</p><p>Up</p></div>") == [0, 0]
    assert rows(f"<div><p>{'x' * 159}</p><p>Up</p></div>") == [-1, -1]
    assert rows("<div>" + "<p>x</p>" * 9 + "</div>") == [-1] * 9


@pytest.mark.parametrize("style", ["display: none", "DISPLAY:NONE", "visibility: hidden"])
def test_what_is_hidden_by_its_style_is_not_read(style: str) -> None:
    page = _html(f"<div style='{style}'><p>$1</p></div><p>Now <b style='{style}'>$2</b>$3</p>")
    assert _texts(page) == ["Now $3"]


def test_what_a_page_says_of_itself_in_its_head_is_read_as_fields() -> None:
    head = (
        "<title> Oak   desk </title><meta charset='utf-8'><link rel='price' content='1'>"
        "<meta property='product:price:amount' name='x' content=' 49.00 '>"
        "<meta itemprop='priceCurrency' content='USD'><meta name='Availability' content='in stock'>"
        "<meta property='og:title' content=''><meta name='author' content='Ann'>"
        "<meta content='price'>"
    )
    page = _html("<p property='price' content='5'>Hi</p>", head)
    assert page.title == "Oak desk"
    assert page.lines[:-1] == (
        Line(
            "49.00",
            "meta:product:price:amount",
            None,
            frozenset({"product", "price", "amount"}),
            "Oak desk",
        ),
        Line("USD", "meta:pricecurrency", None, frozenset({"pricecurrency"}), "Oak desk"),
        Line("in stock", "meta:availability", None, frozenset({"availability"}), "Oak desk"),
    )


def test_all_that_a_page_describes_is_read_though_some_of_it_is_broken_or_escaped() -> None:
    kind = "type='Application/LD+json'"
    page = _html(
        f'<div {kind}>{{"price": 1}}</div>',
        f"<script>var price = 2</script><script {kind}></script><script {kind}>{{no}}</script>"
        f"<script {kind}>{{&quot;price&quot;: 3, &quot;image&quot;: &quot;x.png&quot;}}</script>"
        f'<script {kind}>{{"name": "Oak", "offers": [{{"price": 4}}]}}</script>',
    )
    fields = [(line.text, line.path, line.heading, line.row) for line in page.lines if line.is_data]
    assert fields == [
        ("3", "ld:price", "", -1),
        ("Oak", "ld:name", "Oak", -1),
        ("4", "ld:offers[].price", "Oak", -1),
    ]


def test_a_page_with_nothing_in_it_is_a_page_without_lines() -> None:
    assert read_page("", URL) == Page(URL, "", ())
    assert _html("<p>Hi</p>", "").title == ""


def test_half_a_character_does_not_stop_a_page_from_being_read() -> None:
    assert _texts(_html("<p>Now \ud83d $49</p>")) == ["Now ? $49"]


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
        "<p><a href='javascript:void(0)'>Three</a></p><p><a href='#top'>Four</a></p>"
        "<p><a href='https://WWW.oak.example'>Five</a></p><p><a href='http://[bad'>Six</a></p>"
    )
    assert [line.link for line in page.lines] == [
        "https://shop.example/a?id=7",
        "https://shop.example/a?id=7",
        None,
        None,
        "https://oak.example/",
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
    kind = "type='application/rss+xml'"
    head = (
        f"<link rel='stylesheet' href='/style'><link {kind}><link {kind.upper()} href='/feed'>"
        f"<link {kind} href='/feed'>" + "".join(f"<link {kind} href='/{n}'>" for n in range(9))
    )
    assert _html(f"<a {kind} href='/not'>x</a>").feeds == ()
    page = _html("<p>x</p>", head)
    assert page.url == URL
    assert page.feeds == tuple(f"https://shop.example/{x}" for x in ("feed", 0, 1, 2, 3))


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


def test_every_field_of_an_answer_knows_its_thing_its_row_and_its_words() -> None:
    sent = {
        "shop": {"name": "Oak and co", "openNow": False},
        "jobs": [
            {
                "title": "Cook",
                "about": "<b>Big</b><i>busy</i> &amp; warm",
                "rule": "5 &lt; 6",
                "tags": ["day", {"kind": "van"}],
                "perks": [],
                "gone": None,
            },
            {"title": "Driver"},
        ],
        "cities": ["Pune"],
        "news": [],
    }
    jobs = frozenset({"json", "jobs"})
    assert data_lines(sent, "json:", limit=100) == [
        Line(
            "Oak and co", "json:shop.name", None, frozenset({"json", "shop", "name"}), "Oak and co"
        ),
        Line(
            "false", "json:shop.openNow", None, frozenset({"json", "shop", "opennow"}), "Oak and co"
        ),
        Line("Cook", "json:jobs[].title", None, jobs | {"title"}, "Cook", 0),
        Line("Big busy & warm", "json:jobs[].about", None, jobs | {"about"}, "Cook", 0),
        Line("5 &lt; 6", "json:jobs[].rule", None, jobs | {"rule"}, "Cook", 0),
        Line("day", "json:jobs[].tags[]", None, jobs | {"tags"}, "Cook", 0),
        Line("van", "json:jobs[].tags[].kind", None, jobs | {"tags", "kind"}, "Cook", 0),
        Line("Driver", "json:jobs[].title", None, jobs | {"title"}, "Driver", 1),
        Line("Pune", "json:cities[]", None, frozenset({"json", "cities"})),
        Line("(nothing)", "json:news[]", None, frozenset({"json", "news"})),
    ]
    assert len(data_lines(sent, "json:", limit=2)) == 2


def test_an_empty_list_is_named_by_the_thing_it_is_of() -> None:
    [_, empty] = data_lines({"shop": {"name": "Oak", "jobs": []}}, "json:", limit=9)
    assert (empty.text, empty.heading) == ("(nothing)", "Oak")


def test_the_headline_of_a_page_is_its_h1_however_deep() -> None:
    page = _html("<main><div><h1>Oak desk</h1></div><h2>Notes</h2></main>")
    assert [line.is_headline for line in page.lines] == [True, False]
    assert not any(line.is_headline for line in data_lines({"month1": 5}, "json:", limit=9))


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
    with pytest.raises(TooLongError, match="desk says more than 3 things"):
        json_page([1, 2, 3], URL)


@pytest.mark.parametrize("before", ["", "\ufeff", " \n\r\t\ufeff"])
def test_what_stands_before_an_answer_does_not_hide_what_it_is(before: str) -> None:
    listed = read_page(f'{before}["Cook"]{before}', URL)
    assert (listed.url, listed.title, listed.is_json, _texts(listed)) == (URL, "", True, ["Cook"])
    feed = read_page(f"{before}<?xml version='1.0'?><rss><item><guid>1</guid></item></rss>", URL)
    assert (feed.url, feed.is_feed, [line.path for line in feed.lines]) == (URL, True, [FEED_PATH])


def test_what_only_looks_like_an_answer_or_a_feed_is_read_as_a_page() -> None:
    broken = read_page("{broken", URL)
    assert (broken.is_json, broken.is_feed, _texts(broken)) == (False, False, ["{broken"])
    page = read_page("<?xml version='1.0'?><html><body><p>Hi</p></body></html>", URL)
    assert (page.is_feed, _texts(page)) == (False, ["Hi"])
    unknown = read_page("<?xml version='1.0'?><news><item><title>One</title></item></news>", URL)
    assert (unknown.is_feed, _texts(unknown)) == (True, ["One"])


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
        ("<link>/1</link><description>Words only</description>", "Words only"),
        ("<title>One</title><link>/1</link><description>Words</description>", "One"),
        ("<guid>g1</guid><link>/1</link>", "/1"),
        ("<title>One <b>two</b></title><description>Words</description>", "One two"),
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
