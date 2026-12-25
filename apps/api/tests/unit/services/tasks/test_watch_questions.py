"""What the small model is shown of a page, and that no answer of its is taken for more than it says."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

from pydantic import BaseModel
import pytest

from app.agents.prompts.watch_prompts import (
    WATCH_COUNT_PROMPT,
    WATCH_LIST_PROMPT,
    WATCH_LOOK_PROMPT,
    WATCH_NEWS_PROMPT,
    WATCH_PAGE_FOUND,
    WATCH_PAGE_NAMED,
    WATCH_PLAN_PROMPT,
    WATCH_SETUP_PROMPT,
)
from app.models.task_models import TaskWatch, WatchCondition
from app.models.watch_models import WatchPick
from app.services.tasks.watching import questions
from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.lists import Entry, EntryList
from app.services.tasks.watching.page import Line, Page
from app.services.tasks.watching.spots import Company, spot_at
from tests.helpers import last_await
from tests.watched_web import Web

URL = "https://shop.example/"
NOW = datetime(2027, 1, 4, 9, 30, 15, tzinfo=UTC)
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


FENCE = "=====a1b2"
OAK = (
    "<title>Oak desk</title><h1>Oak desk</h1><p>$120</p>"
    "<ul><li><a href='/1'>Lamp</a></li><li><a href='/2'>Chair</a></li></ul>"
)
OAK_LINES = "0: Oak desk\n1: $120\n2: Lamp | 3: Chair"
OAK_LISTS = "A (2 entries): 'Lamp'; 'Chair'"
FILLER = "".join(f"<p>Paragraph {n} about the weather in spring</p>" for n in range(500))


@pytest.fixture
def fence() -> Iterator[None]:
    with patch.object(questions, "untrusted_fence", lambda: FENCE):
        yield


@pytest.mark.usefixtures("fence")
async def test_what_to_watch_is_asked_with_the_whole_page_and_who_named_it(web: Web) -> None:
    page = read_page(OAK, URL)
    for is_named, whose in ((True, WATCH_PAGE_NAMED), (False, WATCH_PAGE_FOUND)):
        await questions.what_to_watch("u1", "tell me", page, NOW, is_named=is_named)
        assert web.model.asked[-1][1] == WATCH_SETUP_PROMPT.format(
            now="2027-01-04T09:30+00:00",
            sentence="tell me",
            title="Oak desk",
            url=URL,
            whose=whose,
            fence=FENCE,
            lines=OAK_LINES,
            lists=OAK_LISTS,
        )


@pytest.mark.parametrize("says", ["Walnut bench", "Oak desk"])
async def test_of_a_long_page_what_was_asked_and_what_it_is_called_is_shown(
    web: Web, says: str
) -> None:
    page = read_page(f"<main>{FILLER}</main><p>{says}</p><main>{FILLER}</main>", URL)
    asked = WATCH.model_copy(update={"sentence": "tell me about the walnut bench"})
    at = next(at for at, line in enumerate(page.lines) if line.text == says)
    await questions.look_again("u1", asked, WatchPick(), page, doubt="", about=[])
    await questions.find_the_list("u1", asked, WatchPick(), page)
    if says == "Walnut bench":
        await questions.what_to_watch("u1", asked.sentence, page, NOW, is_named=True)
    assert all(f"\n{at}: {says}\n" in prompt for _, prompt in web.model.asked)


async def test_a_line_in_doubt_is_shown_wherever_it_stands(web: Web) -> None:
    page = read_page(f"<main>{FILLER}{FILLER}</main>", URL)
    await questions.look_again("u1", WATCH, WatchPick(), page, doubt="", about=[700])
    assert "\n700: Paragraph 200 " in web.model.asked[-1][1]


async def test_every_list_shown_has_a_line_of_its_own(web: Web) -> None:
    lists = "".join(
        f"<{tag}><li><a href='/{tag}1'>One {tag}</a></li><li><a href='/{tag}2'>Two</a></li></{tag}>"
        for tag in ("ul", "ol")
    )
    await questions.find_the_list("u1", WATCH, WatchPick(), read_page(lists, URL))
    said = "\nA (2 entries): 'One ul'; 'Two'\nB (2 entries): 'One ol'; 'Two'\n"
    assert said in web.model.asked[-1][1]


async def test_where_to_look_is_asked_with_the_time_and_the_words(web: Web) -> None:
    await questions.plan_for("u1", "tell me", NOW)
    [(_, prompt)] = web.model.asked
    assert prompt == WATCH_PLAN_PROMPT.format(now="2027-01-04T09:30+00:00", sentence="tell me")


@pytest.mark.usefixtures("fence")
async def test_a_value_in_doubt_is_asked_about_with_what_it_was(web: Web) -> None:
    before, now = read_page(OAK, URL), read_page(OAK.replace("<title>Oak desk</title>", ""), URL)
    pick = WatchPick(title="Oak desk", spots=[spot_at(Company(before), 1)])
    in_stock = WATCH.model_copy(update={"condition": WatchCondition(target="in stock")})
    said = {"sentence": WATCH.sentence, "label": "Oak desk", "url": URL, "fence": FENCE}
    await questions.look_again("u1", in_stock, pick, before, doubt="It moved.", about=[])
    assert web.model.asked[-1][1] == WATCH_LOOK_PROMPT.format(
        then="'Oak desk'",
        was="'$120'",
        doubt="It moved.",
        title="Oak desk",
        lines=OAK_LINES,
        counts=" (in stock)",
        **said,
    )
    await questions.look_again("u1", WATCH, WatchPick(), now, doubt="It moved.", about=[])
    assert web.model.asked[-1][1] == WATCH_LOOK_PROMPT.format(
        then="'(no title)'",
        was="nothing",
        doubt="It moved.",
        title="(no title)",
        lines=OAK_LINES,
        counts="",
        **said,
    )


@pytest.mark.usefixtures("fence")
async def test_a_lost_list_is_asked_about_with_the_lists_there_are(web: Web) -> None:
    said = {"sentence": WATCH.sentence, "label": "Oak desk", "url": URL, "fence": FENCE}
    page = read_page(OAK, URL)
    await questions.find_the_list("u1", WATCH, WatchPick(title="Lamps"), page)
    assert web.model.asked[-1][1] == WATCH_LIST_PROMPT.format(
        then="'Lamps'", title="Oak desk", lines=OAK_LINES, lists=OAK_LISTS, **said
    )
    await questions.find_the_list("u1", WATCH, WatchPick(), read_page("<p>Hm</p>", URL))
    assert web.model.asked[-1][1] == WATCH_LIST_PROMPT.format(
        then="'(no title)'", title="(no title)", lines="0: Hm", lists="(none)", **said
    )


@pytest.mark.usefixtures("fence")
async def test_new_entries_are_asked_about_with_what_counts_and_what_stands_beside_them(
    web: Web,
) -> None:
    beside = "x" * 1000
    many = [Entry(f"Desk {at}", f"/{at}", detail=beside) for at in range(50)]
    for entries, each in ((many[:1], 700), (many[:20], 350), (many, 160)):
        await questions.which_count("u1", WATCH, entries)
        lines = "\n".join(f"{101 + at}: Desk {at} ({'x' * each})" for at in range(len(entries)))
        assert web.model.asked[-1][1] == WATCH_COUNT_PROMPT.format(
            sentence=WATCH.sentence, counts="about desks", fence=FENCE, lines=lines
        )


async def test_every_entry_may_count_and_every_one_may_be_it(web: Web) -> None:
    assert await _counted(web, counts=[101, 102, 103], maybe=[]) == (["/1", "/2", "/3"], [])
    assert web.model.count("task_watch_count") == 1


@pytest.mark.usefixtures("fence")
async def test_news_is_asked_about_with_what_the_usual_place_reads(web: Web) -> None:
    page = read_page(OAK.replace("$120", "x" * 240), URL)
    await questions.is_it_news("u1", WATCH, page, "y" * 240, [1, 3])
    assert web.model.asked[-1][1] == WATCH_NEWS_PROMPT.format(
        sentence=WATCH.sentence,
        label="Oak desk",
        title="Oak desk",
        value=repr("y" * 240),
        fence=FENCE,
        lines=f'1: under "Oak desk": {"x" * 240}\n3: under "Oak desk": Chair (its row: Lamp | Chair)',
    )


def _row_of(cells: int, at: int) -> Page:
    """Return a page of two rows with one line that is a price."""
    lines = [Line(f"cell {n}", "td", row=n // cells) for n in range(cells * 2)]
    lines[at] = Line("$5", "td", heading="H" * 60, row=at // cells)
    return Page(URL, "", tuple(lines))


@pytest.mark.parametrize(
    ("cells", "at", "row"),
    [
        (3, 0, "$5 | cell 1 | cell 2"),
        (3, 4, "cell 3 | $5 | cell 5"),
        (20, 19, " | ".join([*(f"cell {n}" for n in range(11, 19)), "$5"])),
        (20, 20, " | ".join(["$5", *(f"cell {n}" for n in range(21, 29))])),
    ],
)
async def test_a_new_line_has_the_cells_of_its_row_that_stand_near(
    web: Web, cells: int, at: int, row: str
) -> None:
    await questions.is_it_news("u1", WATCH, _row_of(cells, at), "", [at])
    assert f'\n{at}: under "{"H" * 50}": $5 (its row: {row})\n' in web.model.asked[-1][1]


async def test_a_line_alone_in_its_row_or_in_none_is_shown_alone(web: Web) -> None:
    lines = (Line("$5", "td", row=0), Line("$6", "p"), Line("$7", "p"))
    await questions.is_it_news("u1", WATCH, Page(URL, "", lines), "", [0, 1, 2])
    assert "\n0: $5\n1: $6\n2: $7\n" in web.model.asked[-1][1]


@pytest.mark.usefixtures("fence")
async def test_lines_of_no_row_are_shown_apart_and_a_field_by_its_whole_path(web: Web) -> None:
    lines = (Line("5", "json:a:b.price"), Line("6", "p"), Line("7", "p"), Line("8", "li", row=0))
    await questions.look_again("u1", WATCH, WatchPick(), Page(URL, "", lines), doubt="", about=[])
    assert "\n0: data a:b.price = 5\n1: 6\n2: 7\n3: 8\n" in web.model.asked[-1][1]


async def test_each_answer_is_held_to_its_form(web: Web) -> None:
    held = AsyncMock(return_value=web.model.says)
    with patch.object(questions, "ainvoke_structured", held):
        await questions.plan_for("u1", "tell me", NOW)
    asked = last_await(held).kwargs
    assert asked["options"].schema_held
