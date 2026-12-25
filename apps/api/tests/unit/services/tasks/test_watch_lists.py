"""The lists on a page: found by code, told apart from menus, and what is new on them."""

from datetime import UTC, datetime
import json

from hypothesis import given, strategies as st
import pytest

from app.services.tasks.watching.documents import FEED_PATH, read_page
from app.services.tasks.watching.list_look import entries_seen, fresh_entries
from app.services.tasks.watching.lists import Entry, EntryList, by_title, lists_on
from app.services.tasks.watching.seen import Seen

NOW = datetime(2027, 1, 4, tzinfo=UTC)
URL = "https://jobs.example/"


def _list(*entries: tuple[str, str]) -> EntryList:
    return EntryList("ul/li/a", tuple(Entry(title, link, link) for title, link in entries))


def _seen(each: EntryList) -> Seen:
    return Seen().with_these(entries_seen(each.entries), NOW)


def _fresh(before: EntryList, now: EntryList) -> list[str]:
    return [entry.key for entry in fresh_entries(now, _seen(before))]


def test_a_list_has_each_thing_with_what_stands_beside_it_and_a_menu_comes_last() -> None:
    menu = "".join(f"<li><a href='/menu/{n}'>A very long menu entry {n}</a></li>" for n in range(9))
    jobs = "".join(
        f"<div class='job'><h2><a href='/job/{n}'>Job {n}</a></h2><p>Pune</p><p>₹{n} lakh</p></div>"
        for n in range(1, 4)
    )
    found = lists_on(read_page(f"<nav><ul>{menu}</ul></nav><main>{jobs}</main>", URL))
    [jobs_found] = [each for each in found if each.entries[0].title == "Job 1"]
    assert [entry.title for entry in jobs_found.entries] == ["Job 1", "Job 2", "Job 3"]
    assert jobs_found.entries[0].link == "https://jobs.example/job/1"
    assert jobs_found.entries[0].detail == "Pune · ₹1 lakh"
    assert found[-1].entries[0].title.startswith("A very long menu entry")


def test_short_headings_come_before_longer_lists_of_notes_under_them() -> None:
    releases = "".join(
        f"<section><h2><a href='/v{n}'>0.{n}.0</a></h2><ul>"
        f"<li><a href='/pr/{n}'>Fix a long and winding thing number {n}</a></li></ul></section>"
        for n in range(1, 5)
    )
    first, second = lists_on(read_page(releases, URL))
    assert [entry.title for entry in first.entries] == ["0.1.0", "0.2.0", "0.3.0", "0.4.0"]
    assert second.entries[0].title.startswith("Fix a long")


def test_an_entry_whose_link_says_nothing_is_called_by_the_words_beside_it() -> None:
    cards = "".join(
        f"<li><a href='/n/{n}'><h3>Story number {n}</h3></a><a href='/n/{n}'>More</a></li>"
        for n in range(3)
    )
    [found] = lists_on(read_page(f"<ul>{cards}</ul>", URL))
    assert [entry.title for entry in found.entries] == [f"Story number {n}" for n in range(3)]


def test_a_tables_rows_are_a_list_too() -> None:
    rows = "".join(f"<tr><td>v{n}</td><td>2027-01-0{n}</td></tr>" for n in range(1, 5))
    [found] = lists_on(read_page(f"<table>{rows}</table>", URL))
    assert [entry.title for entry in found.entries][:2] == ["v1 | 2027-01-01", "v2 | 2027-01-02"]


def test_the_entries_of_a_json_answer_are_called_by_their_title_and_known_by_their_address() -> (
    None
):
    sent = (
        '{"count": 2, "results": ['
        '{"id": 1, "company": {"name": "Acme"}, "title": "Cook", "url": "https://x.example/1"},'
        '{"id": 2, "company": {"name": "Acme"}, "title": "Driver", "tags": ["night", "van"]}]}'
    )
    [found] = lists_on(read_page(sent, URL))
    assert [(entry.title, entry.key) for entry in found.entries] == [
        ("Cook", "https://x.example/1"),
        ("Driver", "json:results[].id:2"),
    ]
    assert "night" in found.entries[1].detail


def test_a_second_thing_with_the_same_title_is_told_apart() -> None:
    entries = [Entry("Cook", "1"), Entry("COOK ", "2"), Entry("Driver", "3")]
    assert [*by_title(entries).items()] == [
        ("cook", entries[0]),
        ("cook#2", entries[1]),
        ("driver", entries[2]),
    ]


def test_only_what_was_never_there_is_new() -> None:
    before = _list(("Cook", "/1"), ("Driver", "/2"), ("Baker", "/3"))
    assert _fresh(before, before) == []
    assert _fresh(before, _list(("Baker", "/3"), ("Cook", "/1"))) == []
    assert _fresh(before, _list(("Cook", "/9"), ("Driver", "/2"), ("Baker", "/3"))) == ["/9"]


def test_an_entry_that_was_only_renamed_is_not_new() -> None:
    before = _list(("Cook", "/1"), ("Driver", "/2"), ("Baker", "/3"))
    assert _fresh(before, _list(("Chef", "/1"), ("Driver", "/2"), ("Baker", "/3"))) == []


def test_when_a_site_moves_every_link_titles_tell_what_is_new() -> None:
    before = _list(("Cook", "/1"), ("Driver", "/2"), ("Baker", "/3"))
    moved = [("Cook", "/n/1"), ("Driver", "/n/2"), ("Baker", "/n/3")]
    assert _fresh(before, _list(*moved)) == []
    assert _fresh(before, _list(("Nurse", "/n/4"), *moved)) == ["/n/4"]


def test_when_links_moved_and_a_title_is_there_twice_now_either_may_be_the_new_one() -> None:
    before = _list(("Cook", "/1"), ("Driver", "/2"), ("Baker", "/3"))
    moved = [("Cook", "/n/1"), ("Driver", "/n/2"), ("Baker", "/n/3")]
    assert _fresh(before, _list(("Cook", "/n/4"), *moved)) == ["/n/4", "/n/1"]


@pytest.mark.parametrize(("links_kept", "has_moved"), [(1, True), (2, False)])
def test_a_site_moved_its_links_when_hardly_a_title_keeps_its_own(
    links_kept: int, has_moved: bool
) -> None:
    names = ["Cook", "Driver", "Baker", "Nurse"]
    before = _list(*((name, f"/{name}") for name in names))
    now = [(name, f"/{name}" if at < links_kept else f"/n/{name}") for at, name in enumerate(names)]
    assert _fresh(before, _list(*now)) == ([] if has_moved else ["/n/Baker", "/n/Nurse"])


def test_one_title_there_before_does_not_show_that_links_moved() -> None:
    before = _list(("Cook", "/1"), ("Driver", "/2"))
    assert _fresh(before, _list(("Cook", "/9"), ("Clerk", "/8"))) == ["/9", "/8"]


def _json(*entries: dict[str, object]) -> list[EntryList]:
    return lists_on(read_page(json.dumps({"results": entries}), URL))


def test_a_json_entry_is_its_title_its_link_its_id_and_what_is_worth_saying() -> None:
    long = "A small team by the river that " + "x" * 200
    [found] = _json(
        {
            "tags": [{"tag": "outdoors"}],
            "about": long,
            "links": {"image": "https://jobs.example/i.png"},
            "companyLogoUrl": "https://jobs.example/logo.png",
            "url_text": "Read more",
            "url": "https://jobs.example/1",
            "title": "Park ranger",
            "again": "Park ranger",
            "place": "Pune",
            "code": "IN",
            "size": 12,
            "open": True,
            "team": "Sky",
        },
        {"title": "Head gardener", "id": 7},
        {"title": "Night  Guard"},
    )
    link = "https://jobs.example/1"
    assert found == EntryList(
        "json:results[]",
        (
            Entry("Park ranger", link, link, f"Read more; Pune; Sky; {long}; outdoors"),
            Entry("Head gardener", "json:results[].id:7"),
            Entry("Night Guard", "night guard"),
        ),
    )


def test_a_field_as_long_as_what_stands_beside_a_title_may_be_keeps_its_place() -> None:
    [found] = _json({"title": "Park ranger", "about": "x" * 160, "place": "Pune"})
    assert found.entries[0].detail == f"{'x' * 160}; Pune"


@pytest.mark.parametrize(
    ("entries", "titles"),
    [
        # Named a title by most entries, even if it is short, and nested under its thing.
        (
            [
                {
                    "job": {"Name": f"Acme Corporation of Pune {n}", "Title": f"Cook {n}"},
                    "note": "x" * 50,
                }
                for n in range(3)
            ],
            ["Cook 0", "Cook 1", "Cook 2"],
        ),
        # Three of five have it: enough, and the two without it are no entries.
        (
            [
                {"note": f"A note about number {n}", **({"title": f"Cook {n}"} if n < 3 else {})}
                for n in range(5)
            ],
            ["Cook 0", "Cook 1", "Cook 2"],
        ),
        # One of five has it: something else is what they are called.
        (
            [
                {"note": f"Note {n}", **({"title": "Cook of the year"} if n == 0 else {})}
                for n in range(5)
            ],
            [f"Note {n}" for n in range(5)],
        ),
        # What half of them share is not a title, nor is an address or a whole text.
        (
            [
                {
                    "name": f"Acme Corporation {n // 2}",
                    "label": f"Cook number {n}",
                    "summary": f"{n} " + "x" * 200,
                    "slug_title": f"https://jobs.example/{n}/cook-number",
                }
                for n in range(4)
            ],
            [f"Cook number {n}" for n in range(4)],
        ),
        ([{"href": "https://jobs.example/1"}, {"href": "https://jobs.example/2"}], []),
    ],
)
def test_the_title_of_a_json_entry_is_the_field_people_would_read_as_one(
    entries: list[dict[str, object]], titles: list[str]
) -> None:
    assert [entry.title for each in _json(*entries) for entry in each.entries] == titles


def test_a_feeds_posts_are_known_by_their_id_else_by_their_words() -> None:
    feed = (
        "<rss version='2.0'><channel><title>News</title>"
        "<item><title>One</title><guid>g1</guid><link>https://jobs.example/1</link>"
        "<description>About one</description></item>"
        "<item><title>Two</title></item></channel></rss>"
    )
    [found] = lists_on(read_page(feed, URL))
    link = "https://jobs.example/1"
    entries = (Entry("One", "g1", link, "About one"), Entry("Two", "Two"))
    assert found == EntryList(FEED_PATH, entries)


def test_an_entry_of_a_page_has_what_stands_after_it_and_nothing_of_the_one_before() -> None:
    rows = "".join(
        f"<div><a href='/{n}'>Job {n}</a><p>Pune {n}</p><p>1{n}</p><p>₹{n}</p></div>"
        for n in range(3)
    )
    lists = lists_on(read_page(f"<main>{rows}</main>", URL))
    [found] = [each for each in lists if each.entries[0].link]
    assert found.entries == tuple(
        Entry(f"Job {n}", f"{URL}{n}", f"{URL}{n}", f"Pune {n} · ₹{n}") for n in range(3)
    )


def test_the_longest_words_of_a_link_are_its_title_unless_they_are_a_whole_text() -> None:
    def titles(*texts: str) -> list[int]:
        linked = "".join(f"<p><a href='/{n}'>{text}{n}</a></p>" for n in "12" for text in texts)
        [found, *_] = lists_on(read_page(f"<main>{linked}</main>", URL))
        return [len(entry.title) for entry in found.entries]

    assert titles("N" * 9, "T" * 59) == [60, 60]
    assert titles("T" * 59, "x" * 199) == [200, 200]
    assert titles("T" * 59, "x" * 200) == [60, 60]
    assert titles("x" * 200, "New") == [200, 200]


def test_a_link_far_down_again_is_not_the_entrys_title() -> None:
    def titles(between: int) -> list[str]:
        gap = "".join(f"<p>Line {n}</p>" for n in range(between))
        page = (
            f"<ul><li><a href='/1'>One</a></li></ul>{gap}<a href='/1'>One, told at length</a>"
            "<ul><li><a href='/2'>Two</a></li></ul>"
        )
        return [
            entry.title
            for each in lists_on(read_page(page, URL), at_least=1)
            for entry in each.entries
        ]

    assert "One, told at length" in titles(10)
    assert "One, told at length" not in titles(11)


def test_lists_are_told_apart_by_their_names_and_the_bigger_one_comes_first() -> None:
    links = "".join(
        f"<p><a class='more tiny link' href='/m/{n}'>More {n}</a></p>"
        f"<p><a class='job card title' href='/j/{n}'>A much longer title {n}</a></p>"
        f"<p><a class='some that change v{'abc'[n] * 3}' href='/v/{n}'>Vary {n}</a></p>"
        for n in range(3)
    )
    found = lists_on(read_page(f"<main>{links}</main>", URL))
    assert [(each.path, each.entries[0].title) for each in found] == [
        ("main/p/a card job title", "A much longer title 0"),
        ("main/p/a link more tiny", "More 0"),
        ("main/p/a", "Vary 0"),
    ]


def test_what_stands_beside_a_link_is_no_list_of_its_own() -> None:
    rows = "".join(f"<li><a href='/{n}'>Job {n}</a><p>Pune {n}</p></li>" for n in range(3))
    [found] = lists_on(read_page(f"<ul>{rows}</ul>", URL))
    assert [entry.title for entry in found.entries] == ["Job 0", "Job 1", "Job 2"]


def test_a_row_of_one_cell_is_no_entry_and_a_list_of_rows_is_named_by_the_first_cell() -> None:
    single = "".join(f"<tr><td>v{n}</td></tr>" for n in range(4))
    assert lists_on(read_page(f"<table>{single}</table>", URL)) == []
    double = "".join(f"<tr><th>v{n}</th><td>2027</td></tr>" for n in range(4))
    [found] = lists_on(read_page(f"<table>{double}</table>", URL))
    assert found.path.startswith("row:")
    assert found.path.endswith("th")
    assert found.entries[0] == Entry("v0 | 2027", "v0 | 2027")


_NAMES = st.sampled_from(["Cook", "cook", "Driver", "Night guard", "Vet"])
_ENTRIES = st.lists(st.builds(Entry, _NAMES, st.uuids().map(str)), max_size=8)


@given(_ENTRIES, _NAMES, st.integers(0, 8))
def test_whatever_is_on_a_list_an_entry_added_anywhere_is_the_only_one_that_is_new(
    entries: list[Entry], title: str, at: int
) -> None:
    before, new = EntryList("ul/li/a", tuple(entries)), Entry(title, "/new")
    now = EntryList("ul/li/a", (*entries[:at], new, *entries[at:]))
    assert _fresh(before, before) == []
    assert _fresh(before, now) == ["/new"]


def test_a_file_of_text_is_a_list_of_its_lines_and_code_on_a_page_is_none() -> None:
    long = "word " * 47
    page = read_page(f"# Changes\n## 2.0.0\n- {long}\n- {long}", URL, is_plain=True)
    [found] = lists_on(page)
    assert found == EntryList(
        "pre",
        (
            Entry("# Changes", "# changes"),
            Entry("## 2.0.0", "## 2.0.0"),
            Entry(f"- {long}".strip(), f"- {long}".strip()),
            Entry(f"- {long}".strip(), f"- {long}".strip()),
        ),
    )
    more = read_page(f"# Changes\n## 2.1.0\n## 2.0.0\n- {long}\n- {long}", URL, is_plain=True)
    assert _fresh(found, lists_on(more)[0]) == ["## 2.1.0"]
    assert lists_on(read_page("<main><pre>a = 1\nb = 2\nc = 3</pre></main>", URL)) == []
    listing = "<pre>Name\nSize\n<a href='/1'>one</a>\n<a href='/2'>two</a></pre>"
    assert [entry.link for entry in lists_on(read_page(listing, URL))[0].entries] == [
        f"{URL}1",
        f"{URL}2",
    ]


def test_a_long_text_of_an_entry_is_one_field_and_not_mistaken_for_its_title() -> None:
    def about(n: int) -> str:
        return " ".join(f"Flaw {n}.{at} lets an attacker run code on a phone." for at in range(6))

    entries: list[dict[str, object]] = [
        {"flawName": f"Apple flaw {n}", "about": about(n), "tags": ["day", "van"]} for n in range(3)
    ]
    [found] = _json(*entries)
    assert [entry.title for entry in found.entries] == [f"Apple flaw {n}" for n in range(3)]
    assert found.entries[1].detail == f"{about(1)[:300]}; day; van"
