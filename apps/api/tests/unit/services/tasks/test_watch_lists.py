"""The lists on a page: found by code, told apart from menus, and what is new on them."""

from datetime import UTC, datetime

import pytest

from app.services.tasks.watching.documents import read_page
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
