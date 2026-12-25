"""What a watch remembers having seen, packed small and forgotten only when long gone."""

from datetime import UTC, datetime, timedelta

from hypothesis import given, strategies as st
import pytest

from app.services.tasks.watching import seen
from app.services.tasks.watching.seen import KEPT_DAYS, Seen

NOW = datetime(2027, 1, 4, tzinfo=UTC)


@given(st.sets(st.text(max_size=40), max_size=30))
def test_what_is_packed_comes_back_whole(things: set[str]) -> None:
    kept = Seen().with_these(things, NOW)
    back = Seen.unpack(kept.pack())
    assert back == kept
    assert all(thing in back for thing in things)
    assert "something never seen" not in back


def test_ten_bytes_a_thing() -> None:
    assert len(Seen().with_these(["a", "b", "c"], NOW).pack()) == 30


def test_it_is_the_same_only_with_the_same_things() -> None:
    kept = Seen().with_these(["a"], NOW)
    assert kept == Seen().with_these(["a"], NOW)
    assert kept != Seen()
    assert kept != {"a"}


def test_half_a_character_from_a_broken_answer_is_seen_like_any_other() -> None:
    assert "price \ud83d" in Seen().with_these(["price \ud83d"], NOW)


@pytest.mark.parametrize(("days", "is_kept"), [(KEPT_DAYS, True), (KEPT_DAYS + 1, False)])
def test_a_year_is_the_last_day_it_is_kept(days: int, is_kept: bool) -> None:
    later = Seen().with_these(["goes"], NOW).with_these([], NOW + timedelta(days=days))
    assert ("goes" in later) is is_kept


def test_a_thing_is_forgotten_a_year_after_it_was_last_there() -> None:
    kept = Seen().with_these(["stays", "goes"], NOW)
    for day in range(30, KEPT_DAYS + 31, 30):
        kept = kept.with_these(["stays"], NOW + timedelta(days=day))
    assert "stays" in kept
    assert "goes" not in kept


def test_past_the_most_it_keeps_the_longest_unseen_go_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(seen, "KEPT_MOST", 5)
    old, new = [f"old {n}" for n in range(5)], [f"new {n}" for n in range(5)]
    kept = Seen().with_these(old, NOW).with_these(new, NOW + timedelta(days=1))
    assert [thing in kept for thing in (*old, *new)] == [False] * 5 + [True] * 5
