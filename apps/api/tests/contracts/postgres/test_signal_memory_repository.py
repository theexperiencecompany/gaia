"""SignalMemoryRepository on real Postgres: what the brief remembers per user, integration and item."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser

from app.db.repositories.signal_memory import SignalMemoryRepository
from app.models.scout_models import Signal

OWNER = "6812f0b3c9a14e2b7d5a9401"
OTHER = "6812f0b3c9a14e2b7d5a9402"
_FIRST = datetime(2026, 10, 20, 7, 0, tzinfo=UTC)
_LATER = _FIRST + timedelta(days=1)

pytestmark = pytest.mark.usefixtures("pg_engine")


@dataclass(frozen=True)
class Seen:
    integration_id: str | None
    external_id: str
    state: str | None = None


@pytest.fixture
async def repo(make_user: MakeUser, make_integration: MakeIntegration) -> SignalMemoryRepository:
    for user_id in (OWNER, OTHER):
        await make_user(user_id)
    for integration_id in ("linear", "github"):
        await make_integration(integration_id)
    return SignalMemoryRepository()


async def _ids(
    repo: SignalMemoryRepository, user_id: str, *signals: Seen
) -> set[tuple[str | None, str]]:
    return {(m.integration_id, m.external_id) for m in await repo.find_for(user_id, signals)}


async def test_a_lookup_finds_only_the_named_items_of_that_integration(repo):
    await repo.record_seen(
        OWNER,
        [Seen("linear", "42"), Seen("github", "42"), Seen(None, "42"), Seen("linear", "7")],
        _FIRST,
    )

    assert await _ids(repo, OWNER, Seen("linear", "42")) == {("linear", "42")}
    assert await _ids(repo, OWNER, Seen(None, "42")) == {(None, "42")}
    assert await _ids(repo, OWNER, Seen("github", "42"), Seen("linear", "7")) == {
        ("github", "42"),
        ("linear", "7"),
    }


async def test_a_lookup_never_returns_another_users_memory(repo):
    await repo.record_seen(OTHER, [Seen("linear", "42")], _FIRST)

    assert await _ids(repo, OWNER, Seen("linear", "42")) == set()


async def test_a_lookup_of_nothing_finds_nothing(repo):
    await repo.record_seen(OWNER, [Seen("linear", "42")], _FIRST)

    assert await repo.find_for(OWNER, []) == []


async def test_a_second_sighting_keeps_first_seen_and_moves_last_seen_and_state(repo):
    await repo.record_seen(OWNER, [Seen("linear", "42", "Todo")], _FIRST)
    await repo.record_seen(
        OWNER, [Seen("linear", "42", "Done"), Seen("linear", "42", "Done")], _LATER
    )

    [memory] = await repo.find_for(OWNER, [Seen("linear", "42")])

    assert (memory.first_seen, memory.last_seen, memory.last_state) == (_FIRST, _LATER, "Done")


async def test_showing_a_signal_counts_it_for_that_user_only(repo):
    await repo.record_seen(OWNER, [Seen("linear", "42"), Seen("linear", "7")], _FIRST)
    await repo.record_seen(OTHER, [Seen("linear", "42")], _FIRST)

    await repo.mark_shown(OWNER, [Seen("linear", "42")], _LATER)

    shown = {
        m.external_id: (m.times_shown, m.last_shown)
        for m in await repo.find_for(OWNER, [Seen("linear", "42"), Seen("linear", "7")])
    }
    assert shown == {"42": (1, _LATER), "7": (0, None)}
    [others] = await repo.find_for(OTHER, [Seen("linear", "42")])
    assert others.times_shown == 0


async def test_forgetting_an_integration_leaves_other_integrations_and_users(repo):
    await repo.record_seen(
        OWNER, [Seen("linear", "1"), Seen("github", "2"), Seen(None, "3")], _FIRST
    )
    await repo.record_seen(OTHER, [Seen("linear", "1")], _FIRST)

    assert await repo.delete_for_integration(OWNER, "linear") == 1

    assert await _ids(repo, OWNER, Seen("linear", "1"), Seen("github", "2"), Seen(None, "3")) == {
        ("github", "2"),
        (None, "3"),
    }
    assert await _ids(repo, OTHER, Seen("linear", "1")) == {("linear", "1")}


def _row(external_id: str, **fields: object) -> Signal:
    return Signal.model_validate(
        {
            "integration_id": "linear",
            "app": "Linear",
            "external_id": external_id,
            "kind": "issue",
            "title": f"Issue {external_id}",
            "state": "Todo",
        }
        | fields
    )


async def test_a_scout_rows_tracked_fields_are_kept_and_changed_at_moves_only_when_one_changes(
    repo,
):
    """Founder ask (Dec 16): what changed since the last brief needs each row's last due, title, assignee and amount."""
    due = _FIRST + timedelta(days=3)
    await repo.record_signals(
        OWNER,
        [_row("1", due_at=due, people=["Ana"], people_role="assignee", amount=120.0)],
        _FIRST,
    )
    await repo.record_signals(
        OWNER,
        [_row("1", due_at=due, people=["Ana"], people_role="assignee", amount=120.0)],
        _LATER,
    )
    [same] = await repo.find_for(OWNER, [Seen("linear", "1")])
    later = _LATER + timedelta(days=1)
    await repo.record_signals(OWNER, [_row("1", title="Renamed", amount=85.0)], later)
    [moved] = await repo.find_for(OWNER, [Seen("linear", "1")])

    assert (same.last_due_at, same.last_title, same.last_assignees, same.last_amount) == (
        due,
        "Issue 1",
        ["Ana"],
        120.0,
    )
    assert same.changed_at is None
    assert (moved.last_due_at, moved.last_title, moved.last_assignees, moved.last_amount) == (
        None,
        "Renamed",
        [],
        85.0,
    )
    assert moved.changed_at == later

    await repo.record_signals(
        OWNER, [_row("1", title="Renamed", amount=85.0)], later + timedelta(days=1)
    )
    [resighted] = await repo.find_for(OWNER, [Seen("linear", "1")])

    assert resighted.changed_at == later


async def test_a_complete_read_marks_gone_only_that_apps_unseen_rows_and_a_sighting_brings_one_back(
    repo,
):
    await repo.record_signals(OWNER, [_row("1"), _row("2", state="In Review")], _FIRST)
    await repo.record_seen(OWNER, [Seen("github", "9")], _FIRST)
    await repo.record_signals(OTHER, [_row("2")], _FIRST)
    await repo.record_signals(OWNER, [_row("1")], _LATER)

    assert await repo.mark_gone(OWNER, "linear", _LATER, _LATER, since=_FIRST) == 1
    assert await repo.mark_gone(OWNER, "linear", _LATER, _LATER, since=_FIRST) == 0
    [gone] = await repo.find_gone_since(OWNER, _FIRST)
    assert (gone.external_id, gone.gone_at, gone.gone_state) == ("2", _LATER, "In Review")
    assert [g.external_id for g in await repo.find_gone_since(OWNER, _LATER)] == ["2"]
    assert await repo.find_gone_since(OWNER, _LATER + timedelta(seconds=1)) == []
    assert await repo.find_gone_since(OTHER, _FIRST) == []

    await repo.record_signals(OWNER, [_row("2")], _LATER + timedelta(days=1))

    assert await repo.find_gone_since(OWNER, _FIRST) == []


async def test_rows_gone_since_come_oldest_going_first(repo):
    await repo.record_signals(OWNER, [_row("1"), _row("2"), _row("3")], _FIRST)
    await repo.record_signals(OWNER, [_row("1"), _row("3")], _LATER)
    await repo.mark_gone(OWNER, "linear", _LATER, _LATER + timedelta(hours=5), since=_FIRST)
    await repo.record_signals(OWNER, [_row("1")], _LATER + timedelta(days=1))
    await repo.mark_gone(
        OWNER, "linear", _LATER + timedelta(days=1), _LATER + timedelta(hours=1), since=_FIRST
    )

    assert [g.external_id for g in await repo.find_gone_since(OWNER, _FIRST)] == ["3", "2"]


async def test_a_row_only_an_earlier_wider_watch_saw_is_never_gone_to_a_narrower_one(repo):
    """#2317 review: a relearn narrowed the watch and every row outside it read as closed."""
    await repo.record_signals(OWNER, [_row("1"), _row("2")], _FIRST)
    relearned = _FIRST + timedelta(hours=1)
    await repo.record_signals(OWNER, [_row("1")], _LATER)

    assert await repo.mark_gone(OWNER, "linear", _LATER, _LATER, since=relearned) == 0
    assert await repo.find_gone_since(OWNER, _FIRST) == []
