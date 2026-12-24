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


def test_a_thing_is_forgotten_a_year_after_it_was_last_there() -> None:
    kept = Seen().with_these(["stays", "goes"], NOW)
    for day in range(30, KEPT_DAYS + 31, 30):
        kept = kept.with_these(["stays"], NOW + timedelta(days=day))
    assert "stays" in kept
    assert "goes" not in kept


def test_past_the_most_it_keeps_the_longest_unseen_go_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(seen, "KEPT_MOST", 2)
    kept = Seen().with_these(["old"], NOW).with_these(["a", "b"], NOW + timedelta(days=1))
    assert [thing in kept for thing in ("old", "a", "b")] == [False, True, True]
