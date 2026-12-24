"""What a reading means for a watch: nothing, a change to tell, or one to read again first."""

import pytest

from app.models.task_models import TaskWatch
from app.services.tasks.watching.judging import Verdict, judge
from app.services.tasks.watching.sources import Item, Seen

UNDER_100: dict[str, object] = {"direction": "below", "value": 100}
OVER_100: dict[str, object] = {"direction": "above", "value": 100}


def _watch(template: str, condition: dict[str, object] | None = None, **more: object) -> TaskWatch:
    return TaskWatch.model_validate(
        {
            "sentence": "x",
            "template": template,
            "source": {"rung": "page", "label": "Desk"},
            "condition": condition or {},
            "every_minutes": 15,
            **more,
        }
    )


@pytest.mark.parametrize(
    ("watch", "now", "told"),
    [
        (_watch("threshold", UNDER_100, last_value="$120"), "$90", "Desk: $90 (was $120)"),
        (_watch("threshold", UNDER_100, last_value="$120"), "$100", None),
        (_watch("threshold", UNDER_100, last_value="$90"), "$80", None),
        (_watch("threshold", UNDER_100), "$90", "Desk: $90"),
        (_watch("threshold", UNDER_100, last_value="$120"), "Sold out", None),
        (_watch("threshold", UNDER_100, last_value="Sold out"), "$90", "Desk: $90 (was Sold out)"),
        (_watch("threshold", OVER_100, last_value="$90"), "$110", "Desk: $110 (was $90)"),
        (_watch("threshold", OVER_100, last_value="$90"), "$100", None),
        (_watch("threshold", {"direction": "below"}, last_value="$120"), "$90", None),
        (_watch("state", last_value="Open"), "Closed", "Desk: Closed (was Open)"),
        (_watch("state", last_value="On  Time"), " on time", None),
        (_watch("state"), "Open", None),
        (_watch("state", {"target": "Landed"}, last_value="Open"), "Boarding", None),
        (
            _watch("state", {"target": "Landed"}, last_value="Open"),
            "landed",
            "Desk: landed (was Open)",
        ),
        (_watch("uptime", {"target": "x"}, last_value="up"), "down", "Desk: down (was up)"),
        (_watch("state", last_value="Open"), None, None),
    ],
    ids=[
        "falls under",
        "exactly the limit",
        "was under already",
        "under from the start",
        "no number",
        "a number again",
        "rises over",
        "exactly the upper limit",
        "no limit",
        "changes",
        "only spelled another way",
        "the first look",
        "not the one asked for",
        "the one asked for",
        "a site goes down",
        "nothing read",
    ],
)
def test_only_the_change_they_asked_for_is_told(
    watch: TaskWatch, now: str | None, told: str | None
) -> None:
    said = judge(watch, Seen(value=now), ())
    assert (said.needs_second_read, said.is_final) == (False, False)
    assert said.told == told


@pytest.mark.parametrize(
    ("watch", "now", "sure"),
    [
        (_watch("state", last_value="Open"), "Closed", False),
        (_watch("state", last_value="Open", unconfirmed_value=" closed"), "Closed", True),
        (_watch("state", last_value="Open", unconfirmed_value="Moved"), "Closed", False),
        # Two prices under the limit agree, even if they are not the same price.
        (_watch("threshold", UNDER_100, last_value="$120", unconfirmed_value="$80"), "$90", True),
        (_watch("threshold", UNDER_100, last_value="$120", unconfirmed_value="$130"), "$90", False),
    ],
    ids=["first seen", "seen twice", "something else", "low twice", "low once"],
)
def test_a_page_has_to_say_it_twice(watch: TaskWatch, now: str, sure: bool) -> None:
    said = judge(watch.model_copy(update={"confirm_twice": True}), Seen(value=now), ())
    assert (said.told is not None, said.needs_second_read) == (sure, not sure)


@pytest.mark.parametrize(("now", "is_final"), [("LANDED ", True), ("Boarding", False)])
def test_the_last_state_there_is_is_told_and_ends_it(now: str, is_final: bool) -> None:
    ends: dict[str, object] = {"target": "Boarding", "final_states": ["cancelled", "landed"]}
    said = judge(_watch("state", ends, last_value="Open"), Seen(value=now), ())
    assert (said.told, said.is_final) == (f"Desk: {now} (was Open)", is_final)


def _items(*titles: str) -> tuple[Item, ...]:
    return tuple(Item(title.lower(), title) for title in titles)


def test_only_what_is_new_on_a_list_is_told_and_everything_on_it_remembered() -> None:
    items = _items("One", "Two", "Three")
    said = judge(_watch("new_items"), Seen(items=items), {"two", "gone"})
    assert said == Verdict(
        told="Desk: One; Three",
        items=(items[0], items[2]),
        keys=frozenset({"one", "two", "three"}),
    )
    nothing = judge(_watch("new_items"), Seen(items=items), {"one", "two", "three"})
    assert nothing == Verdict(keys=frozenset({"one", "two", "three"}))


@pytest.mark.parametrize(
    ("count", "told"),
    [(5, "Desk: 0; 1; 2; 3; 4"), (6, "Desk: 0; 1; 2; 3; 4 and 1 more")],
)
def test_a_long_list_names_five_and_counts_the_rest(count: int, told: str) -> None:
    items = _items(*(str(number) for number in range(count)))
    said = judge(_watch("new_items"), Seen(items=items), ())
    assert (said.told, len(said.items)) == (told, count)


def test_an_entry_listed_twice_is_told_once() -> None:
    said = judge(_watch("new_items"), Seen(items=_items("One", "One")), ())
    assert said.told == "Desk: One"


def test_only_entries_about_what_was_asked_count() -> None:
    watch = _watch("new_items", {"about": ["Postgres", "psql"]})
    items = _items("PostgreSQL 19", "MySQL", "Using PSQL")
    said = judge(watch, Seen(items=items), ())
    assert said.told == "Desk: PostgreSQL 19; Using PSQL"
    assert said.keys == {"postgresql 19", "mysql", "using psql"}
