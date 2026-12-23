"""Reading numbers, lists and values out of whatever a site sends."""

import json

import pytest

from app.constants.tasks import BlindReason
from app.models.task_models import TaskWatch
from app.services.tasks.watching.judging import number_in
from app.services.tasks.watching.sources import Item, Seen, Unseen, pick_out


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
        ("zero", "0"),
        ("a", None),
        ("nothing", None),
        ("missing.deep", None),
        ("list[9].name", None),
        ("a.b.c", None),
    ],
)
def test_a_path_into_json(path: str, found: str | None) -> None:
    said = {
        "a": {"b": 7},
        "list": [{"name": "one"}, {"name": "two"}],
        "yes": True,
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
        {"@type": "Product", "offers": [{"price": "49.00"}, {"price": "99.00"}]},
        [{"@type": "BreadcrumbList"}, {"@type": "Product", "offers": {"price": "49.00"}}],
        {"@graph": [{"@type": "WebPage"}, {"@type": "Product", "offers": {"price": "49.00"}}]},
    ],
)
def test_a_price_is_found_however_a_shop_describes_it(described: object) -> None:
    page = (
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
