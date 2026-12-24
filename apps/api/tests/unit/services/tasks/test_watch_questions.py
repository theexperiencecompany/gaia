"""What the small model is shown of a page, and that no answer of its is taken for more than it says."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

from pydantic import BaseModel
import pytest

from app.models.task_models import TaskWatch
from app.models.watch_models import WatchPick
from app.services.tasks.watching import questions
from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.lists import Entry, EntryList
from app.services.tasks.watching.relevant import lines_worth_showing
from tests.watched_web import Web

URL = "https://shop.example/"
WATCH = TaskWatch.model_validate(
    {
        "sentence": "tell me when the oak desk is under $100",
        "template": "new_items",
        "source": {"rung": "page", "label": "Oak desk", "url": URL},
        "condition": {"counts": "about desks"},
        "every_minutes": 60,
    }
)
ENTRIES = [Entry("Oak desk", "/1", "/1", "$120"), Entry("Lamp", "/2", "/2"), Entry("Desk", "/3")]


@pytest.fixture
def web() -> Iterator[Web]:
    web = Web()
    with web.open():
        yield web


async def _counted(web: Web, **says: object) -> tuple[list[str], list[str]]:
    web.model.says["task_watch_count"] = says
    sure, may_be = await questions.which_count("u1", WATCH, ENTRIES)
    return [entry.key for entry in sure], [entry.key for entry in may_be]


async def test_entries_are_named_by_numbers_no_page_ranks_them_by(web: Web) -> None:
    assert await _counted(web, counts=[101, 101], maybe=[103, 101]) == (["/1"], ["/3"])
    [(_, prompt)] = web.model.asked
    assert "101: Oak desk ($120)\n102: Lamp\n103: Desk" in prompt


async def test_numbers_that_were_never_shown_are_asked_for_again(web: Web) -> None:
    answers: list[dict[str, object]] = [
        {"counts": [1], "maybe": []},
        {"counts": [103], "maybe": []},
    ]

    async def _says(schema: type[BaseModel], *_: Any, **__: Any) -> BaseModel:
        return schema.model_validate(answers.pop(0))

    with patch.object(questions, "ainvoke_structured", _says):
        sure, may_be = await questions.which_count("u1", WATCH, ENTRIES)
    assert ([entry.key for entry in sure], may_be, answers) == (["/3"], [], [])


async def test_nonsense_twice_makes_every_entry_a_maybe_and_never_silence(web: Web) -> None:
    assert await _counted(web, counts=[1, 2], maybe=[]) == ([], ["/1", "/2", "/3"])
    assert web.model.count("task_watch_count") == 2


@pytest.mark.parametrize(
    ("letter", "at"),
    [("A", 0), ("b", 1), ("B (3 entries)", 1), ("C", None), ("?", None), ("", None), (None, None)],
)
def test_a_list_is_named_by_a_letter_that_was_shown(letter: str | None, at: int | None) -> None:
    lists = [EntryList("ul", ()), EntryList("ol", ())]
    assert questions.list_named(letter, lists) == (None if at is None else lists[at])


async def test_a_row_is_shown_together_and_a_field_with_its_name(web: Web) -> None:
    page = read_page(
        "<title>Status</title><script type='application/ld+json'>{\"price\": 5}</script>"
        "<ul><li><b>API</b><p>Up</p></li><li><b>Mail</b><p>Down</p></li></ul>",
        URL,
    )
    await questions.look_again("u1", WATCH, WatchPick(), page, doubt="It moved.", about=[])
    [(_, prompt)] = web.model.asked
    assert "0: data price = 5\n1: API | 2: Up\n3: Mail | 4: Down\n" in prompt
    assert "It moved." in prompt


async def test_a_new_line_is_shown_with_what_it_is_about(web: Web) -> None:
    page = read_page(
        "<h1>Flats</h1><ul><li><a href='/1'>Nob Hill</a><p>$2,850</p></li>"
        "<li><a href='/2'>Mission</a><p>$4,000</p></li></ul>",
        URL,
    )
    await questions.is_it_news("u1", WATCH, page, "2 there now", [2])
    [(_, prompt)] = web.model.asked
    assert '2: under "Flats": $2,850 (its row: Nob Hill | $2,850)\n' in prompt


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
    shown = lines_worth_showing(page, "the oak desk", limit=500, always=[250, 99_999])
    assert 250 in shown
    assert 99_999 not in shown
    short = read_page("<p>One</p><p>Two</p>", URL)
    assert lines_worth_showing(short, "something else", limit=500) == [0, 1]
