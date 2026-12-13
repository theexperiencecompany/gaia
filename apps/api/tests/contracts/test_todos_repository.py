"""Contract + finder tests for TodosRepository against real Mongo + Redis.

Todos is the migration's stress test, so this file also exercises the base
primitives it forced into existence: _apply_ops (array/positional/$unset),
_bulk_set/_bulk_delete, and their user-scope enforcement.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import hashlib
import json
import time
from unittest.mock import AsyncMock

from bson import ObjectId
import pytest

from app.constants.todos import BLOCKING_LABEL, GAIA_TRACKED_LABEL, InboxDeskAsk
from app.constants.trigger_gates import GATE_RECENT_SKIPS_KEPT, GateAuthor, SystemGatePreset
from app.db.mongodb import indexes
from app.db.repositories import todos as todos_repository_module
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.todos import TodosRepository, todo_repository
from app.models import todo_models
from app.models.scheduler_models import DeactivationReason
from app.models.todo_models import (
    Priority,
    SearchMode,
    SubTask,
    TodoDayWindow,
    TodoDocument,
    TodoLabelCount,
    TodoSearchParams,
    TodoUpdate,
)
from app.models.trigger_gate_models import AuthoredGate, GateSkipRecord, SystemGate
from app.models.trigger_subscription_models import (
    ConditionMatch,
    ConditionOperator,
    RepeatCooldown,
    SubscriptionAction,
    SubscriptionCondition,
    SubscriptionResolution,
    TriggerSubscription,
    TriggerSubscriptionStatus,
)
from app.services.triggers import subscription_dispatch
from app.services.triggers.subscription_dispatch import dispatch_to_subscribed_todos
from app.utils.timezone import Timezone
from tests.contracts.base_contract import UserScopedRepositoryContract

_DESK_GATE = SystemGate(preset=SystemGatePreset.INBOX_DESK)


@pytest.fixture
def repo(raw_collection) -> TodosRepository:
    return TodosRepository()


@pytest.fixture
def make_doc() -> Callable[..., TodoDocument]:
    def _make(**overrides: object) -> TodoDocument:
        return TodoDocument.model_validate({"user_id": "user-1", "title": "Task", **overrides})

    return _make


@pytest.fixture
def make_update() -> Callable[..., TodoUpdate]:
    def _make(**fields: object) -> TodoUpdate:
        return TodoUpdate.model_validate(fields or {"title": "edited"})

    return _make


def _subscription(**overrides: object) -> TriggerSubscription:
    return TriggerSubscription.model_validate(
        {
            "trigger_name": "gmail_new_message",
            "action": SubscriptionAction.EXECUTE,
            "resolution": SubscriptionResolution.ACCOUNT,
            **overrides,
        }
    )


def _condition(field_name: str, value: str) -> SubscriptionCondition:
    return SubscriptionCondition(
        field_name=field_name, operator=ConditionOperator.EQUALS, value=value
    )


_ONE_MS = timedelta(milliseconds=1)


def _utc_window() -> TodoDayWindow:
    return TodoDayWindow.for_timezone(Timezone.utc(), datetime.now(UTC))


def _ist_window() -> TodoDayWindow:
    return TodoDayWindow.for_timezone(Timezone.parse("Asia/Kolkata"), datetime.now(UTC))


def _all_params(**overrides: object) -> TodoSearchParams:
    return TodoSearchParams.model_validate({"mode": SearchMode.TEXT, **overrides})


@contextmanager
def _host_zone_ahead_of_utc(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Run the block on a host clock 5h30 ahead of UTC, so a naive local stamp is caught."""
    monkeypatch.setenv("TZ", "Asia/Kolkata")
    time.tzset()
    try:
        yield
    finally:
        monkeypatch.undo()
        time.tzset()


def _skips(count: int) -> list[GateSkipRecord]:
    start = datetime(2026, 11, 1, tzinfo=UTC)
    return [
        GateSkipRecord(
            event=f'Bank <alerts@bank.example>, "Statement {n}"',
            certainty=0.99,
            at=start + timedelta(minutes=n),
        )
        for n in range(count)
    ]


class TestGateSkipRecord:
    async def test_a_hundred_skips_keep_the_newest_few_and_count_all_and_leave_activity_alone(
        self, repo, make_doc
    ):
        gate = AuthoredGate(condition="the email needs me", author=GateAuthor.GAIA)
        watch, other = _subscription(gate=gate), _subscription(gate=gate)
        doc = await repo.create(
            make_doc(user_id="u", activity_content="- ran", trigger_subscriptions=[watch, other])
        )
        skips = _skips(100)

        for skip in skips:
            await repo.remember_subscription_gate_skip(
                user_id="u", subscription_id=watch.id, skip=skip
            )

        stored = await repo.get(doc.id, user_id="u")
        kept, untouched = (w.gate for w in stored.trigger_subscriptions)
        assert kept.recent_skips == skips[-GATE_RECENT_SKIPS_KEPT:]
        assert GATE_RECENT_SKIPS_KEPT == 5
        assert kept.skipped_count == 100
        assert (untouched.recent_skips, untouched.skipped_count) == ([], 0)
        assert stored.activity_content == "- ran"

    async def test_a_skip_is_never_written_to_another_users_watch(self, repo, make_doc):
        gate = AuthoredGate(condition="the email needs me", author=GateAuthor.GAIA)
        watch = _subscription(gate=gate)
        doc = await repo.create(make_doc(user_id="u", trigger_subscriptions=[watch]))

        await repo.remember_subscription_gate_skip(
            user_id="intruder", subscription_id=watch.id, skip=_skips(1)[0]
        )

        stored = await repo.get(doc.id, user_id="u")
        assert stored.trigger_subscriptions[0].gate.skipped_count == 0

    async def test_a_watch_without_a_gate_is_left_without_one(self, repo, make_doc):
        watch = _subscription(gate=None)
        doc = await repo.create(make_doc(user_id="u", trigger_subscriptions=[watch]))

        await repo.remember_subscription_gate_skip(
            user_id="u", subscription_id=watch.id, skip=_skips(1)[0]
        )

        stored = await repo.get(doc.id, user_id="u")
        assert stored.trigger_subscriptions[0].gate is None


class TestTodosRepository(UserScopedRepositoryContract):
    """Runs the full user-scoped contract against the real todos repository."""

    async def list_via_cache(self, repo, user_id: str) -> list:
        page = await repo.list_page(user_id=user_id, params=_all_params(), inbox_project_id=None)
        return page.items

    @pytest.mark.parametrize("write", ["add_labels", "bulk_update", "delete_all_for_user"])
    async def test_each_write_path_orphans_only_its_users_query_caches(
        self, repo, make_doc, raw_collection, write
    ):
        mine = await repo.create(make_doc(user_id="writer"))
        await repo.create(make_doc(user_id="bystander"))
        writer_before = await self.list_via_cache(repo, "writer")
        assert len(await self.list_via_cache(repo, "bystander")) == 1
        for user in ("writer", "bystander"):
            await raw_collection.insert_one(make_doc(user_id=user).model_dump(exclude={"id"}))

        if write == "add_labels":
            await repo.add_labels(mine.id, user_id="writer", labels=["x"])
        elif write == "bulk_update":
            await repo.bulk_update("writer", [mine.id], TodoUpdate(title="renamed"))
        else:
            await repo.delete_all_for_user("writer")

        assert await self.list_via_cache(repo, "writer") != writer_before
        assert len(await self.list_via_cache(repo, "bystander")) == 1

    # ---- list_page ---------------------------------------------------------

    async def test_list_page_filters_and_paginates(self, repo, make_doc):
        for i in range(3):
            await repo.create(make_doc(user_id="u", title=f"a{i}", project_id="p1"))
        await repo.create(make_doc(user_id="u", title="b", project_id="p2", completed=True))
        page = await repo.list_page(
            user_id="u", params=_all_params(project_id="p1"), inbox_project_id=None
        )
        assert page.total == 3
        assert {t.project_id for t in page.items} == {"p1"}

        done = await repo.list_page(
            user_id="u", params=_all_params(completed=True), inbox_project_id=None
        )
        assert done.total == 1
        assert done.items[0].title == "b"

    async def test_list_page_defaults_to_inbox_when_unfiltered(self, repo, make_doc):
        await repo.create(make_doc(user_id="u", title="inbox", project_id="inbox-1"))
        await repo.create(make_doc(user_id="u", title="other", project_id="p2"))
        page = await repo.list_page(user_id="u", params=_all_params(), inbox_project_id="inbox-1")
        assert page.total == 1
        assert page.items[0].title == "inbox"

    @pytest.mark.parametrize(
        "only_filter",
        [
            {"q": "milk"},
            {"completed": False},
            {"priority": Priority.HIGH},
            {"labels": ["errand"]},
        ],
        ids=["text", "completed", "priority", "labels"],
    )
    async def test_list_page_any_one_filter_lifts_the_inbox_default(
        self, repo, make_doc, only_filter
    ):
        for project_id in ("inbox-1", "p2"):
            await repo.create(
                make_doc(
                    user_id="u",
                    title=f"Buy milk {project_id}",
                    project_id=project_id,
                    priority=Priority.HIGH,
                    labels=["errand"],
                )
            )

        page = await repo.list_page(
            user_id="u", params=_all_params(**only_filter), inbox_project_id="inbox-1"
        )

        assert sorted(t.project_id for t in page.items) == ["inbox-1", "p2"]

    async def test_list_page_text_search(self, repo, make_doc):
        await repo.create(make_doc(user_id="u", title="Buy milk"))
        await repo.create(make_doc(user_id="u", title="Call bank"))
        page = await repo.list_page(
            user_id="u", params=_all_params(q="milk"), inbox_project_id=None
        )
        assert [t.title for t in page.items] == ["Buy milk"]

    async def test_list_page_orders_newest_first(self, repo, make_doc):
        """created_at descending — the order the todo list is rendered in."""
        now = datetime.now(UTC)
        # Inserted oldest-first so a stable-but-unsorted read would fail here.
        for title, age in (("Oldest", 3), ("Middle", 1), ("Newest", 0)):
            await repo.create(
                make_doc(user_id="u", title=title, created_at=now - timedelta(hours=age))
            )

        page = await repo.list_page(user_id="u", params=_all_params(), inbox_project_id=None)

        assert [t.title for t in page.items] == ["Newest", "Middle", "Oldest"]

    async def test_list_page_filters_by_priority(self, repo, make_doc):
        await repo.create(make_doc(user_id="u", title="High prio", priority=Priority.HIGH))
        await repo.create(make_doc(user_id="u", title="Low prio", priority=Priority.LOW))
        await repo.create(make_doc(user_id="u", title="Another high", priority=Priority.HIGH))

        page = await repo.list_page(
            user_id="u", params=_all_params(priority=Priority.HIGH), inbox_project_id=None
        )

        assert page.total == 2
        assert all(t.priority is Priority.HIGH for t in page.items)

    async def test_list_page_slices_pages_without_overlap(self, repo, make_doc):
        """page/per_page walk disjoint windows, and every page reports the unpaginated total for the same filter."""
        now = datetime.now(UTC)
        for i in range(5):
            await repo.create(
                make_doc(user_id="u", title=f"Todo {i}", created_at=now - timedelta(seconds=i))
            )

        pages = [
            await repo.list_page(
                user_id="u", params=_all_params(page=n, per_page=2), inbox_project_id=None
            )
            for n in (1, 2, 3)
        ]

        assert [len(p.items) for p in pages] == [2, 2, 1]
        assert {p.total for p in pages} == {5}
        seen = [t.id for page in pages for t in page.items]
        assert len(set(seen)) == 5
        # Pages are consecutive slices of the newest-first ordering.
        assert [t.title for t in pages[0].items] == ["Todo 0", "Todo 1"]
        assert [t.title for t in pages[2].items] == ["Todo 4"]

    async def test_list_page_scopes_to_the_caller(self, repo, make_doc):
        await repo.create(make_doc(user_id="user-A", title="A's todo"))
        await repo.create(make_doc(user_id="user-A", title="A's other todo"))
        await repo.create(make_doc(user_id="user-B", title="B's todo"))

        page_a = await repo.list_page(user_id="user-A", params=_all_params(), inbox_project_id=None)
        page_b = await repo.list_page(user_id="user-B", params=_all_params(), inbox_project_id=None)

        assert page_a.total == 2 and page_b.total == 1
        assert all(t.user_id == "user-A" for t in page_a.items)
        assert all(t.user_id == "user-B" for t in page_b.items)

    async def test_list_page_overdue_filter(self, repo, make_doc):
        """Overdue is past-due AND incomplete — a completed past-due todo is not."""
        now = datetime.now(UTC)
        await repo.create(
            make_doc(
                user_id="u", title="Overdue", completed=False, due_date=now - timedelta(days=1)
            )
        )
        await repo.create(
            make_doc(user_id="u", title="Future", completed=False, due_date=now + timedelta(days=1))
        )
        await repo.create(
            make_doc(
                user_id="u",
                title="Completed overdue",
                completed=True,
                due_date=now - timedelta(days=2),
            )
        )

        page = await repo.list_page(
            user_id="u",
            params=_all_params(overdue=True, day_window=_utc_window()),
            inbox_project_id=None,
        )

        assert page.total == 1
        assert page.items[0].title == "Overdue"

    # ---- id finders --------------------------------------------------------

    async def test_get_by_id_is_unscoped(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="owner"))
        fetched = await repo.get_by_id(created.id)
        assert fetched is not None and fetched.id == created.id
        assert await repo.get_by_id("0" * 24) is None

    async def test_find_by_ids_returns_only_matching_user_docs(self, repo, make_doc):
        a = await repo.create(make_doc(user_id="owner", title="a"))
        b = await repo.create(make_doc(user_id="owner", title="b"))
        other = await repo.create(make_doc(user_id="attacker", title="c"))
        found = await repo.find_by_ids("owner", [a.id, b.id, other.id])
        assert sorted(t.title for t in found) == ["a", "b"]

    async def test_count_in_project(self, repo, make_doc):
        await repo.create(make_doc(user_id="u", project_id="p1"))
        await repo.create(make_doc(user_id="u", project_id="p1"))
        await repo.create(make_doc(user_id="u", project_id="p2"))
        assert await repo.count_in_project("u", "p1") == 2

    # ---- aggregations ------------------------------------------------------

    async def test_compute_stats(self, repo, make_doc):
        await repo.create(make_doc(user_id="u", completed=True, priority=Priority.HIGH))
        await repo.create(
            make_doc(user_id="u", completed=False, priority=Priority.LOW, labels=["x"])
        )
        await repo.create(
            make_doc(user_id="u", completed=False, priority=Priority.LOW, labels=["x"])
        )
        stats = await repo.compute_stats(user_id="u", window=_utc_window())
        assert stats.total == 3
        assert stats.completed == 1
        assert stats.pending == 2
        assert stats.by_priority == {"high": 1, "low": 2}
        assert stats.labels == [TodoLabelCount(name="x", count=2)]

    async def test_compute_counts(self, repo, make_doc):
        now = datetime.now(UTC)
        await repo.create(make_doc(user_id="u", project_id="inbox-1", completed=False))
        await repo.create(make_doc(user_id="u", completed=True))
        await repo.create(make_doc(user_id="u", due_date=now - timedelta(days=1), completed=False))
        counts = await repo.compute_counts(
            user_id="u", inbox_project_id="inbox-1", window=_utc_window()
        )
        assert counts.inbox == 1
        assert counts.completed == 1
        assert counts.overdue == 1

    # ---- the user's todo day (TodoDayWindow) -------------------------------

    async def test_counts_bucket_open_todos_on_the_users_local_day(self, repo, make_doc):
        window = _ist_window()
        for due in (window.today_start, window.today.end):
            await repo.create(make_doc(user_id="u", due_date=due))
        for due in (window.upcoming.start, window.upcoming.end):
            await repo.create(make_doc(user_id="u", due_date=due))
        await repo.create(make_doc(user_id="u", due_date=window.upcoming_end))
        await repo.create(make_doc(user_id="u", due_date=window.today_start - _ONE_MS))
        for due in (window.today_start, window.tomorrow_start, window.today_start - _ONE_MS):
            await repo.create(make_doc(user_id="u", due_date=due, completed=True))

        counts = await repo.compute_counts(user_id="u", inbox_project_id="none", window=window)

        assert (counts.today, counts.upcoming, counts.overdue) == (2, 2, 1)
        assert counts.completed == 3

    async def test_stats_count_overdue_and_open_todos_per_project(self, repo, make_doc):
        window = _ist_window()
        await repo.create(make_doc(user_id="u", project_id="p1", due_date=window.today_start))
        await repo.create(
            make_doc(user_id="u", project_id="p1", due_date=window.today_start - _ONE_MS)
        )
        await repo.create(
            make_doc(
                user_id="u",
                project_id="p1",
                due_date=window.today_start - _ONE_MS,
                completed=True,
            )
        )
        await repo.create(make_doc(user_id="u", project_id="p2", completed=True))

        stats = await repo.compute_stats(user_id="u", window=window)

        assert stats.overdue == 1
        assert stats.by_project == {"p1": 3, "p2": 1}
        assert stats.pending_by_project == {"p1": 2}

    async def test_not_overdue_filter_keeps_todos_due_from_local_today_on(self, repo, make_doc):
        window = _ist_window()
        await repo.create(make_doc(user_id="u", title="undated"))
        await repo.create(make_doc(user_id="u", title="today", due_date=window.today_start))
        await repo.create(
            make_doc(user_id="u", title="yesterday", due_date=window.today_start - _ONE_MS)
        )

        page = await repo.list_page(
            user_id="u",
            params=_all_params(overdue=False, day_window=window),
            inbox_project_id=None,
        )

        assert sorted(t.title for t in page.items) == ["today", "undated"]

    async def test_completed_after_lists_todos_completed_from_that_instant(self, repo, make_doc):
        window = _ist_window()
        await repo.create(
            make_doc(user_id="u", title="at", completed=True, completed_at=window.today_start)
        )
        await repo.create(
            make_doc(
                user_id="u",
                title="before",
                completed=True,
                completed_at=window.today_start - _ONE_MS,
            )
        )

        page = await repo.list_page(
            user_id="u",
            params=_all_params(completed=True, completed_after=window.today_start),
            inbox_project_id=None,
        )

        assert [t.title for t in page.items] == ["at"]

    async def test_next_due_is_the_soonest_open_todo_after_the_instant(self, repo, make_doc):
        after = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
        await repo.create(make_doc(user_id="u", title="past", due_date=after))
        await repo.create(make_doc(user_id="u", title="later", due_date=after + timedelta(days=2)))
        await repo.create(
            make_doc(user_id="u", title="soonest", due_date=after + timedelta(hours=1))
        )
        await repo.create(
            make_doc(
                user_id="u",
                title="done",
                due_date=after + timedelta(minutes=1),
                completed=True,
            )
        )
        await repo.create(
            make_doc(user_id="other", title="theirs", due_date=after + timedelta(minutes=1))
        )

        found = await repo.next_due("u", after=after)

        assert found is not None and found.title == "soonest"
        assert await repo.next_due("u", after=after + timedelta(days=3)) is None

    async def test_top_labels(self, repo, make_doc):
        await repo.create(make_doc(user_id="u", labels=["a", "b"]))
        await repo.create(make_doc(user_id="u", labels=["a"]))
        labels = await repo.top_labels(user_id="u", limit=10)
        assert labels[0].name == "a" and labels[0].count == 2

    # ---- tracked / system finders -----------------------------------------

    async def test_list_active_tracked_only_open_tracked(self, repo, make_doc):
        await repo.create(make_doc(user_id="u", title="open", labels=[GAIA_TRACKED_LABEL]))
        await repo.create(
            make_doc(user_id="u", title="done", labels=[GAIA_TRACKED_LABEL], completed=True)
        )
        await repo.create(make_doc(user_id="u", title="plain"))
        active = await repo.list_active_tracked("u", limit=10)
        assert [t.title for t in active] == ["open"]

    async def test_list_active_tracked_returns_the_freshest_up_to_the_limit(
        self, repo, make_doc, raw_collection
    ):
        now = datetime.now(UTC)
        # Inserted out of freshness order so an unsorted read would fail here.
        for title, age in (("stale", 3), ("fresh", 0), ("middle", 1)):
            todo = await repo.create(
                make_doc(user_id="u", title=title, labels=[GAIA_TRACKED_LABEL])
            )
            await raw_collection.update_one(
                {"_id": ObjectId(todo.id)}, {"$set": {"updated_at": now - timedelta(hours=age)}}
            )

        found = await repo.list_active_tracked("u", limit=2)

        assert [t.title for t in found] == ["fresh", "middle"]

    async def test_list_active_tracked_is_generation_cached(self, repo, make_doc, raw_collection):
        """The active-tracked list is served from Redis until a write bumps the generation."""
        user = "tracked-cache-user"
        await repo.create(make_doc(user_id=user, labels=[GAIA_TRACKED_LABEL], title="a"))
        assert [t.title for t in await repo.list_active_tracked(user, limit=10)] == ["a"]

        # Direct insert with no generation bump — the cached list must not see it.
        await raw_collection.insert_one(
            make_doc(user_id=user, labels=[GAIA_TRACKED_LABEL], title="b").model_dump(
                exclude={"id"}
            )
        )
        assert [t.title for t in await repo.list_active_tracked(user, limit=10)] == ["a"]

        # A repo write bumps the generation → the finder re-queries and sees both.
        await repo.create(make_doc(user_id=user, labels=[GAIA_TRACKED_LABEL], title="c"))
        assert sorted(t.title for t in await repo.list_active_tracked(user, limit=10)) == [
            "a",
            "b",
            "c",
        ]

    async def test_list_active_tracked_keeps_todos_carrying_every_given_label(self, repo, make_doc):
        tracked = GAIA_TRACKED_LABEL
        await repo.create(make_doc(user_id="u", title="both", labels=[tracked, "a", "b"]))
        await repo.create(make_doc(user_id="u", title="only a", labels=[tracked, "a"]))
        await repo.create(make_doc(user_id="u", title="untracked", labels=["a", "b"]))
        await repo.create(
            make_doc(user_id="u", title="done", labels=[tracked, "a", "b"], completed=True)
        )
        # Primes the cache for this generation: a filtered read must not be served from it.
        assert len(await repo.list_active_tracked("u", limit=10)) == 2

        found = await repo.list_active_tracked("u", limit=10, labels=["b", "a"])

        assert [t.title for t in found] == ["both"]

    async def test_list_active_tracked_keeps_the_todo_owning_an_external_ref(self, repo, make_doc):
        thread = todo_models.ExternalRef(
            source=todo_models.ExternalRefSource.GMAIL_THREAD, id="thread-1"
        )
        other = todo_models.ExternalRef(
            source=todo_models.ExternalRefSource.GMAIL_THREAD, id="thread-2"
        )
        tracked = [GAIA_TRACKED_LABEL]
        done = await repo.create(
            make_doc(user_id="u", title="done", labels=tracked, external_ref=thread)
        )
        await repo.update(done.id, user_id="u", update=TodoUpdate(completed=True))
        await repo.create(make_doc(user_id="u", title="owner", labels=tracked, external_ref=thread))
        await repo.create(make_doc(user_id="u", title="other", labels=tracked, external_ref=other))
        await repo.create(make_doc(user_id="u", title="plain", labels=tracked))
        await repo.create(
            make_doc(user_id="u2", title="theirs", labels=tracked, external_ref=thread)
        )

        found = await repo.list_active_tracked("u", limit=10, external_ref=thread)

        assert [t.title for t in found] == ["owner"]

    async def test_find_latest_by_external_ref_is_the_users_newest_open_or_completed(
        self, repo, make_doc, raw_collection
    ):
        desk = todo_models.ExternalRef(source=todo_models.ExternalRefSource.INBOX_DESK, id="gmail")
        thread = todo_models.ExternalRef(
            source=todo_models.ExternalRefSource.GMAIL_THREAD, id="gmail"
        )
        now = datetime.now(UTC)
        # The oldest goes in first, so a read in insertion order would answer it.
        for title, owner, ref, age, completed in (
            ("first", "u", desk, 3, True),
            ("stopped", "u", desk, 1, True),
            ("theirs", "u2", desk, 0, False),
            ("thread", "u", thread, 0, False),
        ):
            todo = await repo.create(
                make_doc(user_id=owner, title=title, external_ref=ref, completed=completed)
            )
            await raw_collection.update_one(
                {"_id": ObjectId(todo.id)}, {"$set": {"created_at": now - timedelta(hours=age)}}
            )

        latest = await repo.find_latest_by_external_ref("u", desk)
        nothing = await repo.find_latest_by_external_ref("u3", desk)

        assert latest is not None
        assert (latest.title, latest.completed) == ("stopped", True)
        assert nothing is None

    async def test_list_open_by_external_ref_source_is_every_users_open_todo_of_that_kind(
        self, repo, make_doc
    ):
        desk = todo_models.ExternalRef(source=todo_models.ExternalRefSource.INBOX_DESK, id="gmail")
        thread = todo_models.ExternalRef(
            source=todo_models.ExternalRefSource.GMAIL_THREAD, id="18c2f0a9b7d4e611"
        )
        for title, owner, ref, completed in (
            ("open desk", "u", desk, False),
            ("their desk", "u2", desk, False),
            ("stopped desk", "u3", desk, True),
            ("thread", "u", thread, False),
            ("no ref", "u", None, False),
        ):
            await repo.create(
                make_doc(user_id=owner, title=title, external_ref=ref, completed=completed)
            )

        found = await repo.list_open_by_external_ref_source(
            todo_models.ExternalRefSource.INBOX_DESK
        )

        assert sorted(t.title for t in found) == ["open desk", "their desk"]

    # ---- sub-todos ----------------------------------------------------------

    async def test_top_level_listing_leaves_out_every_sub_todo(self, repo, make_doc):
        tracked = [GAIA_TRACKED_LABEL]
        desk = await repo.create(make_doc(user_id="u", title="desk", labels=tracked))
        await repo.create(
            make_doc(user_id="u", title="thread", labels=tracked, parent_todo_id=desk.id)
        )
        # A document written before sub-todos existed has no parent_todo_id field at all.
        await repo.create(make_doc(user_id="u", title="legacy", labels=tracked))

        found = await repo.list_active_tracked("u", limit=10, top_level=True)

        assert sorted(t.title for t in found) == ["desk", "legacy"]

    async def test_the_default_listing_keeps_sub_todos(self, repo, make_doc):
        tracked = [GAIA_TRACKED_LABEL]
        desk = await repo.create(make_doc(user_id="u", title="desk", labels=tracked))
        await repo.create(
            make_doc(user_id="u", title="thread", labels=tracked, parent_todo_id=desk.id)
        )

        found = await repo.list_active_tracked("u", limit=10)

        assert sorted(t.title for t in found) == ["desk", "thread"]

    async def test_one_parents_open_sub_todos_are_listed(self, repo, make_doc):
        tracked = [GAIA_TRACKED_LABEL]
        desk = await repo.create(make_doc(user_id="u", title="desk", labels=tracked))
        other = await repo.create(make_doc(user_id="u", title="other", labels=tracked))
        await repo.create(
            make_doc(user_id="u", title="open", labels=tracked, parent_todo_id=desk.id)
        )
        await repo.create(
            make_doc(
                user_id="u", title="done", labels=tracked, parent_todo_id=desk.id, completed=True
            )
        )
        await repo.create(
            make_doc(user_id="u", title="elsewhere", labels=tracked, parent_todo_id=other.id)
        )

        found = await repo.list_active_tracked("u", limit=10, parent_todo_id=desk.id)

        assert [t.title for t in found] == ["open"]

    async def test_open_sub_todos_are_counted_per_parent_for_the_caller_only(self, repo, make_doc):
        tracked = [GAIA_TRACKED_LABEL]
        desk = await repo.create(make_doc(user_id="u", title="desk", labels=tracked))
        lone = await repo.create(make_doc(user_id="u", title="lone", labels=tracked))
        for i in range(3):
            await repo.create(make_doc(user_id="u", title=f"t{i}", parent_todo_id=desk.id))
        await repo.create(
            make_doc(user_id="u", title="done", parent_todo_id=desk.id, completed=True)
        )
        await repo.create(make_doc(user_id="u2", title="theirs", parent_todo_id=desk.id))

        counts = await repo.count_open_sub_todos("u", [desk.id, lone.id])

        assert counts == {desk.id: 3}

    async def test_find_sub_todos_returns_open_and_completed_of_every_given_parent(
        self, repo, make_doc
    ):
        a = await repo.create(make_doc(user_id="u", title="a"))
        b = await repo.create(make_doc(user_id="u", title="b"))
        await repo.create(make_doc(user_id="u", title="a1", parent_todo_id=a.id))
        await repo.create(make_doc(user_id="u", title="b1", parent_todo_id=b.id, completed=True))
        await repo.create(make_doc(user_id="u", title="loose"))
        await repo.create(make_doc(user_id="u2", title="theirs", parent_todo_id=a.id))

        found = await repo.find_sub_todos("u", [a.id, b.id])

        assert sorted(t.title for t in found) == ["a1", "b1"]

    async def test_list_page_filters_by_parent_across_projects(self, repo, make_doc):
        await repo.create(
            make_doc(user_id="u", title="in inbox", project_id="inbox-1", parent_todo_id="p")
        )
        await repo.create(
            make_doc(user_id="u", title="elsewhere", project_id="p2", parent_todo_id="p")
        )
        await repo.create(make_doc(user_id="u", title="unrelated", project_id="inbox-1"))

        page = await repo.list_page(
            user_id="u", params=_all_params(parent_todo_id="p"), inbox_project_id="inbox-1"
        )

        assert sorted(t.title for t in page.items) == ["elsewhere", "in inbox"]

    async def test_vfs_partitions_by_tracked_label(self, repo, make_doc):
        cutoff = datetime.now(UTC) - timedelta(days=7)
        await repo.create(make_doc(user_id="u", title="tracked", labels=[GAIA_TRACKED_LABEL]))
        await repo.create(make_doc(user_id="u", title="user", labels=[]))
        gaia = await repo.list_active_gaia_tracked_since("u", completed_since=cutoff)
        users = await repo.list_active_user_todos_since("u", completed_since=cutoff)
        assert [t.title for t in gaia] == ["tracked"]
        assert [t.title for t in users] == ["user"]

    async def test_all_users_tracked_finders_span_users(self, repo, make_doc):
        now = datetime.now(UTC)
        await repo.create(make_doc(user_id="u1", labels=[GAIA_TRACKED_LABEL]))
        await repo.create(
            make_doc(
                user_id="u2",
                labels=[GAIA_TRACKED_LABEL],
                scheduled_at=now - timedelta(minutes=5),
                gaia_retry_count=0,
            )
        )
        everyone = await repo.list_active_tracked_all_users(limit=100)
        assert len(everyone) == 2
        due = await repo.find_due_tracked_all_users(now=now, max_retries=3, limit=100)
        assert len(due) == 1
        assert due[0].user_id == "u2"

    async def test_a_paused_tracked_todo_is_never_due_and_is_found_by_its_reason(
        self, repo, make_doc
    ):
        now = datetime.now(UTC)
        created = await repo.create(
            make_doc(
                user_id="u-paused",
                labels=[GAIA_TRACKED_LABEL],
                scheduled_at=now - timedelta(minutes=5),
                gaia_retry_count=0,
            )
        )
        await repo.update(
            created.id,
            user_id="u-paused",
            update=TodoUpdate(pause_reason=DeactivationReason.SUBSCRIPTION_LAPSED),
        )

        due = await repo.find_due_tracked_all_users(now=now, max_retries=3, limit=100)
        assert created.id not in [t.id for t in due]
        paused = await repo.find_paused_for_reason(
            "u-paused", DeactivationReason.SUBSCRIPTION_LAPSED
        )
        assert [t.id for t in paused] == [created.id]

    # ---- trigger-subscription finders --------------------------------------

    async def test_distinct_users_with_active_subscription_skips_paused_done_and_other_triggers(
        self, repo, make_doc
    ):
        soon = "calendar_event_starting_soon"
        await repo.create(
            make_doc(user_id="u1", trigger_subscriptions=[_subscription(trigger_name=soon)])
        )
        await repo.create(
            make_doc(user_id="u1", trigger_subscriptions=[_subscription(trigger_name=soon)])
        )
        await repo.create(
            make_doc(
                user_id="u2",
                trigger_subscriptions=[
                    _subscription(trigger_name=soon, status=TriggerSubscriptionStatus.PAUSED)
                ],
            )
        )
        await repo.create(
            make_doc(
                user_id="u3",
                completed=True,
                trigger_subscriptions=[_subscription(trigger_name=soon)],
            )
        )
        await repo.create(make_doc(user_id="u4", trigger_subscriptions=[_subscription()]))

        assert await repo.distinct_users_with_active_subscription(soon) == ["u1"]

    async def test_find_active_by_composio_trigger_spans_users(self, repo, make_doc):
        shared = _subscription(
            trigger_name="slack_new_message",
            resolution=SubscriptionResolution.TRIGGER_ID,
            composio_trigger_ids=["ti_shared"],
        )
        await repo.create(make_doc(user_id="u1", title="a", trigger_subscriptions=[shared]))
        await repo.create(make_doc(user_id="u2", title="b", trigger_subscriptions=[shared]))
        await repo.create(
            make_doc(
                user_id="u3",
                title="other",
                trigger_subscriptions=[
                    _subscription(
                        trigger_name="slack_new_message",
                        resolution=SubscriptionResolution.TRIGGER_ID,
                        composio_trigger_ids=["ti_other"],
                    )
                ],
            )
        )

        found = await repo.find_active_by_composio_trigger("ti_shared")

        assert sorted(t.title for t in found) == ["a", "b"]

    async def test_find_active_by_composio_trigger_skips_completed_and_paused(self, repo, make_doc):
        live = _subscription(
            resolution=SubscriptionResolution.TRIGGER_ID, composio_trigger_ids=["ti_1"]
        )
        paused = _subscription(
            resolution=SubscriptionResolution.TRIGGER_ID,
            composio_trigger_ids=["ti_1"],
            status=TriggerSubscriptionStatus.PAUSED,
        )
        await repo.create(make_doc(user_id="u", title="live", trigger_subscriptions=[live]))
        await repo.create(
            make_doc(user_id="u", title="done", trigger_subscriptions=[live], completed=True)
        )
        await repo.create(make_doc(user_id="u", title="paused", trigger_subscriptions=[paused]))

        found = await repo.find_active_by_composio_trigger("ti_1")

        assert [t.title for t in found] == ["live"]

    async def test_find_active_by_user_and_trigger_is_user_scoped(self, repo, make_doc):
        gmail = _subscription()
        await repo.create(make_doc(user_id="u1", title="mine", trigger_subscriptions=[gmail]))
        await repo.create(make_doc(user_id="u2", title="theirs", trigger_subscriptions=[gmail]))

        found = await repo.find_active_by_user_and_trigger("u1", "gmail_new_message")

        assert [t.title for t in found] == ["mine"]

    async def test_find_active_by_user_and_trigger_filters_by_trigger_name(self, repo, make_doc):
        await repo.create(
            make_doc(user_id="u", title="gmail", trigger_subscriptions=[_subscription()])
        )
        await repo.create(
            make_doc(
                user_id="u",
                title="calendar",
                trigger_subscriptions=[_subscription(trigger_name="calendar_event_starting_soon")],
            )
        )

        found = await repo.find_active_by_user_and_trigger("u", "gmail_new_message")

        assert [t.title for t in found] == ["gmail"]

    async def test_an_appended_subscription_is_findable(self, repo, make_doc):
        """Regression: a write that dropped default-valued nested subscription fields (including status) left dispatch finders matching nothing."""
        doc = await repo.create(make_doc(user_id="u"))
        subscription = _subscription()

        await repo.add_trigger_subscription(doc.id, user_id="u", subscription=subscription)

        found = await repo.find_active_by_user_and_trigger("u", "gmail_new_message")
        assert [t.id for t in found] == [doc.id]

        stored = await repo.get(doc.id, user_id="u")
        written = stored.trigger_subscriptions[0]
        assert written.id == subscription.id
        assert written.status is TriggerSubscriptionStatus.ACTIVE
        assert written.created_at is not None

    async def test_an_appended_trigger_id_subscription_is_findable(self, repo, make_doc):
        doc = await repo.create(make_doc(user_id="u"))
        subscription = _subscription(
            resolution=SubscriptionResolution.TRIGGER_ID, composio_trigger_ids=["ti_upd"]
        )

        await repo.add_trigger_subscription(doc.id, user_id="u", subscription=subscription)

        found = await repo.find_active_by_composio_trigger("ti_upd")
        assert [t.id for t in found] == [doc.id]

    async def test_a_gate_is_set_on_the_one_run_watch_it_names(
        self, repo, make_doc, raw_collection
    ):
        desk_mail, other = (
            _subscription(gate=_DESK_GATE),
            _subscription(trigger_name="gmail_email_sent"),
        )
        doc = await repo.create(make_doc(user_id="u", trigger_subscriptions=[desk_mail, other]))
        off = _DESK_GATE.model_copy(update={"enabled": False})

        written = await repo.set_subscription_gate(
            doc.id, user_id="u", subscription_id=desk_mail.id, gate=off
        )

        assert written is not None
        assert [w.gate for w in written.trigger_subscriptions] == [off, None]
        raw = await raw_collection.find_one({"_id": ObjectId(doc.id)})
        assert raw["trigger_subscriptions"][0]["gate"] == {
            "kind": "system",
            "recent_skips": [],
            "skipped_count": 0,
            "preset": "inbox_desk",
            "enabled": False,
        }

    async def test_a_gate_write_refreshes_the_cached_copy(self, repo, make_doc):
        watch = _subscription(gate=_DESK_GATE)
        doc = await repo.create(make_doc(user_id="u", trigger_subscriptions=[watch]))
        await repo.get(doc.id, user_id="u")  # warm the entity cache
        off = _DESK_GATE.model_copy(update={"enabled": False})

        await repo.set_subscription_gate(doc.id, user_id="u", subscription_id=watch.id, gate=off)

        cached = await repo.get(doc.id, user_id="u")
        assert cached is not None
        assert [w.gate for w in cached.trigger_subscriptions] == [off]

    @pytest.mark.parametrize(
        ("owner", "action"),
        [("intruder", SubscriptionAction.EXECUTE), ("u", SubscriptionAction.NOTIFY)],
        ids=["another_users_todo", "a_watch_that_starts_no_run"],
    )
    async def test_a_gate_write_it_may_not_make_writes_nothing(
        self, repo, make_doc, raw_collection, owner, action
    ):
        watch = _subscription(action=action)
        doc = await repo.create(make_doc(user_id="u", trigger_subscriptions=[watch]))
        before = await raw_collection.find_one({"_id": ObjectId(doc.id)})

        written = await repo.set_subscription_gate(
            doc.id, user_id=owner, subscription_id=watch.id, gate=_DESK_GATE
        )

        assert written is None
        assert await raw_collection.find_one({"_id": ObjectId(doc.id)}) == before

    async def test_count_trigger_references_counts_across_users(self, repo, make_doc):
        sub = _subscription(
            resolution=SubscriptionResolution.TRIGGER_ID, composio_trigger_ids=["ti_1"]
        )
        await repo.create(make_doc(user_id="u1", trigger_subscriptions=[sub]))
        await repo.create(make_doc(user_id="u2", trigger_subscriptions=[sub]))

        assert await repo.count_trigger_references("ti_1") == 2
        assert await repo.count_trigger_references("ti_missing") == 0

    async def test_count_trigger_references_counts_paused_subscriptions(self, repo, make_doc):
        # A paused subscription resumes on reconnect, so its trigger must survive.
        paused = _subscription(
            resolution=SubscriptionResolution.TRIGGER_ID,
            composio_trigger_ids=["ti_1"],
            status=TriggerSubscriptionStatus.PAUSED,
        )
        await repo.create(make_doc(user_id="u", trigger_subscriptions=[paused]))

        assert await repo.count_trigger_references("ti_1") == 1

    async def test_count_trigger_references_can_exclude_the_todo_being_deleted(
        self, repo, make_doc
    ):
        sub = _subscription(
            resolution=SubscriptionResolution.TRIGGER_ID, composio_trigger_ids=["ti_1"]
        )
        doc = await repo.create(make_doc(user_id="u", trigger_subscriptions=[sub]))

        assert await repo.count_trigger_references("ti_1", excluding_todo_id=doc.id) == 0

    # ---- inbox desk state ---------------------------------------------------

    async def test_a_desks_progress_survives_a_rewrite_of_its_canvas(self, repo, make_doc):
        desk_ref = todo_models.ExternalRef(
            source=todo_models.ExternalRefSource.INBOX_DESK, id="gmail"
        )
        desk = await repo.create(make_doc(external_ref=desk_ref, canvas_content="# Inbox desk"))

        await repo.record_inbox_desk_progress(
            desk.id,
            user_id="user-1",
            processed_at={"acct_a": 1796182412},
            asked={InboxDeskAsk.TODOS: "2026-12-02"},
        )
        await repo.update(desk.id, user_id="user-1", update=TodoUpdate(canvas_content="# Rewrite"))
        stored = await repo.get(desk.id, user_id="user-1")

        assert stored is not None and stored.inbox_desk is not None
        assert stored.inbox_desk.processed_at == {"acct_a": 1796182412}
        assert stored.inbox_desk.asked == {InboxDeskAsk.TODOS: "2026-12-02"}

    async def test_a_desk_cursor_only_moves_forward_and_an_ask_keeps_its_first_day(
        self, repo, make_doc
    ):
        desk_ref = todo_models.ExternalRef(
            source=todo_models.ExternalRefSource.INBOX_DESK, id="gmail"
        )
        desk = await repo.create(make_doc(external_ref=desk_ref))
        first = {InboxDeskAsk.TODOS: "2026-12-02"}
        await repo.record_inbox_desk_progress(
            desk.id, user_id="user-1", processed_at={"acct_a": 200, "acct_b": 50}, asked=first
        )

        stored = await repo.record_inbox_desk_progress(
            desk.id,
            user_id="user-1",
            processed_at={"acct_a": 100, "acct_b": 70},
            asked={InboxDeskAsk.TODOS: "2026-12-05"},
        )

        assert stored is not None and stored.inbox_desk is not None
        assert stored.inbox_desk.processed_at == {"acct_a": 200, "acct_b": 70}
        assert stored.inbox_desk.asked == first

    async def test_a_desk_write_with_nothing_to_record_is_refused(self, repo, make_doc):
        with pytest.raises(ValueError) as refused:
            await repo.record_inbox_desk_progress(
                "desk-1", user_id="user-1", processed_at={}, asked={}
            )

        assert str(refused.value) == "record_inbox_desk_progress needs a cursor or an ask to record"

    async def test_only_an_inbox_desk_records_desk_progress(self, repo, make_doc):
        todo = await repo.create(make_doc())

        recorded = await repo.record_inbox_desk_progress(
            todo.id, user_id="user-1", processed_at={"acct_a": 1}, asked={}
        )

        assert recorded is None
        stored = await repo.get(todo.id, user_id="user-1")
        assert stored is not None and stored.inbox_desk is None

    # ---- bulk (base primitives) -------------------------------------------

    async def test_bulk_update_scopes_to_user(self, repo, make_doc):
        a = await repo.create(make_doc(user_id="owner", title="a"))
        b = await repo.create(make_doc(user_id="owner", title="b"))
        intruder = await repo.create(make_doc(user_id="attacker", title="c"))
        modified = await repo.bulk_update(
            "owner", [a.id, b.id, intruder.id], TodoUpdate(completed=True)
        )
        assert modified == 2  # attacker's doc untouched despite being in the id list
        assert (await repo.get_by_id(intruder.id)).completed is False

    async def test_bulk_delete_scopes_to_user(self, repo, make_doc):
        a = await repo.create(make_doc(user_id="owner", title="a"))
        intruder = await repo.create(make_doc(user_id="attacker", title="c"))
        deleted = await repo.bulk_delete("owner", [a.id, intruder.id])
        assert deleted == 1
        assert await repo.get_by_id(intruder.id) is not None
        assert await repo.get_by_id(a.id) is None

    # ---- array / positional / $unset via _apply_ops -----------------------

    async def test_add_labels_dedupes(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u", labels=["keep"]))
        updated = await repo.add_labels(created.id, user_id="u", labels=["keep", "failed"])
        assert updated is not None
        assert sorted(updated.labels) == ["failed", "keep"]

    async def test_add_references_appends(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u"))
        updated = await repo.add_references(created.id, user_id="u", references=["r1", "r2"])
        assert updated is not None and sorted(updated.references) == ["r1", "r2"]

    async def test_subtask_lifecycle(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u"))
        sub = SubTask(id="s1", title="step")
        after_add = await repo.add_subtask(created.id, user_id="u", subtask=sub)
        assert after_add is not None and after_add.subtasks[0].id == "s1"

        toggled = await repo.set_subtask_fields(
            created.id, user_id="u", subtask_id="s1", completed=True
        )
        assert toggled is not None and toggled.subtasks[0].completed is True

        removed = await repo.remove_subtask(created.id, user_id="u", subtask_id="s1")
        assert removed is not None and removed.subtasks == []

    async def test_clear_workflow_id(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u", workflow_id="wf1"))
        cleared = await repo.clear_workflow_id(created.id, user_id="u")
        assert cleared is not None and cleared.workflow_id is None

    async def test_apply_ops_is_user_scoped(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="owner", labels=["keep"]))
        assert await repo.add_labels(created.id, user_id="attacker", labels=["x"]) is None
        untouched = await repo.get_by_id(created.id)
        assert untouched is not None and untouched.labels == ["keep"]


class TestAppendTextField:
    """append_text_field is one atomic concatenation - concurrent appends can't clobber each other."""

    @pytest.mark.regression
    async def test_append_onto_missing_field(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1"))

        updated = await repo.append_text_field(
            created.id, "u1", field="activity_content", suffix="\n- first"
        )

        assert updated is not None
        assert updated.activity_content == "- first"

    @pytest.mark.regression
    async def test_append_uses_newline_separator(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1", activity_content="- a"))

        updated = await repo.append_text_field(
            created.id, "u1", field="activity_content", suffix="\n- b"
        )

        assert updated is not None
        assert updated.activity_content == "- a\n- b"

    async def test_a_keyed_append_retried_after_a_lost_ack_lands_once(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1"))

        for _ in range(2):
            updated = await repo.append_text_field(
                created.id, "u1", field="activity_content", suffix="\nrun r1: b", once="run r1:"
            )

        assert updated is not None
        assert updated.activity_content == "run r1: b"

    async def test_an_append_trims_only_leading_newlines(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1"))

        updated = await repo.append_text_field(
            created.id, "u1", field="log_content", suffix="\n\nXmas list"
        )

        assert updated is not None
        assert updated.log_content == "Xmas list"

    async def test_an_append_stamps_updated_at_in_utc_whatever_the_host_zone(
        self, repo, make_doc, monkeypatch
    ):
        """Writers compare-and-set on updated_at, so an append must move it, in UTC."""
        created = await repo.create(make_doc(user_id="u1"))
        with _host_zone_ahead_of_utc(monkeypatch):
            updated = await repo.append_text_field(
                created.id, "u1", field="activity_content", suffix="\n- a"
            )

        assert updated is not None
        assert abs(updated.updated_at - datetime.now(UTC)) < timedelta(minutes=1)
        assert updated.updated_at > created.updated_at

    async def test_an_append_refreshes_the_cached_copy(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1", activity_content="- a"))
        await repo.get(created.id, user_id="u1")  # warm the entity cache

        await repo.append_text_field(created.id, "u1", field="activity_content", suffix="\n- b")

        cached = await repo.get(created.id, user_id="u1")
        assert cached is not None and cached.activity_content == "- a\n- b"

    async def test_append_missing_todo_returns_none(self, repo):
        assert (
            await repo.append_text_field("0" * 24, "u1", field="log_content", suffix="\n- x")
            is None
        )

    async def test_append_is_user_scoped(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="owner", activity_content="- a"))

        assert (
            await repo.append_text_field(
                created.id, "attacker", field="activity_content", suffix="\n- b"
            )
            is None
        )
        untouched = await repo.get_by_id(created.id)
        assert untouched is not None and untouched.activity_content == "- a"


class TestReplaceNoteFields:
    """replace_note_fields is compare-and-set: a revision write only lands if nothing else won the race."""

    @pytest.mark.regression
    async def test_replace_with_matching_revision(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1", canvas_content="v1"))
        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None and stored.updated_at is not None

        updated = await repo.replace_note_fields(
            created.id,
            "u1",
            update=TodoUpdate(canvas_content="v2"),
            expected_updated_at=stored.updated_at,
        )

        assert updated is not None and updated.canvas_content == "v2"

    @pytest.mark.regression
    async def test_replace_with_stale_revision_returns_none(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1", canvas_content="v1"))

        assert (
            await repo.replace_note_fields(
                created.id,
                "u1",
                update=TodoUpdate(canvas_content="v2"),
                expected_updated_at=datetime(2020, 1, 1, tzinfo=UTC),
            )
            is None
        )
        untouched = await repo.get_by_id(created.id)
        assert untouched is not None and untouched.canvas_content == "v1"

    @pytest.mark.regression
    async def test_a_refused_write_leaves_no_stale_copy_cached(
        self, repo, make_doc, raw_collection
    ):
        """A revision that moved behind the cache must not refuse every retry that re-reads it."""
        created = await repo.create(make_doc(user_id="u1", canvas_content="v1"))
        stale = await repo.get(created.id, user_id="u1")
        assert stale is not None and stale.updated_at is not None
        await raw_collection.update_one(
            {"_id": repo._id_value(created.id)},
            {
                "$set": {
                    "canvas_content": "v1b",
                    "updated_at": stale.updated_at + timedelta(seconds=1),
                }
            },
        )
        refused = await repo.replace_note_fields(
            created.id,
            "u1",
            update=TodoUpdate(canvas_content="v2"),
            expected_updated_at=stale.updated_at,
        )
        assert refused is None

        reread = await repo.get(created.id, user_id="u1")
        assert reread is not None and reread.canvas_content == "v1b"
        retried = await repo.replace_note_fields(
            created.id,
            "u1",
            update=TodoUpdate(canvas_content="v2"),
            expected_updated_at=reread.updated_at,
        )
        assert retried is not None and retried.canvas_content == "v2"

    async def test_replace_without_revision_always_writes(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1", canvas_content="v1"))

        updated = await repo.replace_note_fields(
            created.id,
            "u1",
            update=TodoUpdate(canvas_content="v2"),
            expected_updated_at=None,
        )

        assert updated is not None and updated.canvas_content == "v2"

    @pytest.mark.regression
    async def test_untouched_replace_keeps_updated_at(self, repo, make_doc, raw_collection):
        """A canvas repair is not activity: dormancy and recency read updated_at."""
        created = await repo.create(make_doc(user_id="u1", canvas_content="v1"))
        idle_since = datetime(2026, 9, 1, tzinfo=UTC)
        await raw_collection.update_one(
            {"_id": repo._id_value(created.id)}, {"$set": {"updated_at": idle_since}}
        )

        updated = await repo.replace_note_fields(
            created.id,
            "u1",
            update=TodoUpdate(canvas_content="v2"),
            expected_updated_at=idle_since,
            touch=False,
        )

        assert updated is not None and updated.canvas_content == "v2"
        stored = await repo.get_by_id(created.id)
        assert stored is not None and stored.updated_at == idle_since

    async def test_untouched_replace_still_refuses_a_stale_revision(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1", canvas_content="v1"))

        assert (
            await repo.replace_note_fields(
                created.id,
                "u1",
                update=TodoUpdate(canvas_content="v2"),
                expected_updated_at=datetime(2020, 1, 1, tzinfo=UTC),
                touch=False,
            )
            is None
        )


class TestUpdateIfScheduledAt:
    """A finished run moves the schedule on only if nothing rescheduled the todo while it ran."""

    async def test_moves_the_schedule_when_it_is_unchanged(self, repo, make_doc):
        due = datetime(2026, 9, 27, 9, 0, tzinfo=UTC)
        created = await repo.create(make_doc(user_id="u1", scheduled_at=due))
        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None

        updated = await repo.update_if_scheduled_at(
            created.id,
            "u1",
            expected=stored.scheduled_at,
            update=TodoUpdate(scheduled_at=due + timedelta(days=1)),
        )

        assert updated is not None and updated.scheduled_at == due + timedelta(days=1)
        # Read back through the user's cache scope, which the earlier get populated.
        reread = await repo.get(created.id, user_id="u1")
        assert reread is not None and reread.scheduled_at == due + timedelta(days=1)

    async def test_a_schedule_set_meanwhile_is_kept(self, repo, make_doc):
        due = datetime(2026, 9, 27, 9, 0, tzinfo=UTC)
        created = await repo.create(make_doc(user_id="u1", scheduled_at=due))
        follow_up = due + timedelta(hours=3)
        await repo.update(created.id, user_id="u1", update=TodoUpdate(scheduled_at=follow_up))

        assert (
            await repo.update_if_scheduled_at(
                created.id, "u1", expected=due, update=TodoUpdate(scheduled_at=None)
            )
            is None
        )
        kept = await repo.get(created.id, user_id="u1")
        assert kept is not None and kept.scheduled_at == follow_up

    async def test_an_unscheduled_todo_matches_an_expected_none(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1"))

        updated = await repo.update_if_scheduled_at(
            created.id, "u1", expected=None, update=TodoUpdate(gaia_retry_count=0)
        )

        assert updated is not None


class TestClaimSubscriptionFire:
    """The fire claim is one atomic $inc that never counts past max_fires or a deadline."""

    async def _claim(self, repo, todo_id: str, watch: TriggerSubscription, now: datetime):
        return await repo.claim_subscription_fire(
            todo_id, user_id="u1", subscription_id=watch.id, max_fires=watch.max_fires, now=now
        )

    async def test_concurrent_fires_never_count_past_the_cap(self, repo, make_doc):
        watch = _subscription(max_fires=3)
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))
        now = datetime.now(UTC)

        counts = await asyncio.gather(
            *(self._claim(repo, created.id, watch, now) for _ in range(12))
        )

        assert sorted(c for c in counts if c is not None) == [1, 2, 3]
        assert counts.count(None) == 9
        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None
        assert stored.trigger_subscriptions[0].fire_count == 3

    async def test_an_uncapped_watch_counts_every_fire(self, repo, make_doc):
        watch = _subscription()
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))
        now = datetime.now(UTC)

        assert await self._claim(repo, created.id, watch, now) == 1
        assert await self._claim(repo, created.id, watch, now) == 2

    async def test_only_the_named_watch_is_counted(self, repo, make_doc):
        watch, other = _subscription(max_fires=2), _subscription(trigger_name="slack_new_message")
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch, other]))

        await self._claim(repo, created.id, watch, datetime.now(UTC))

        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None
        assert [w.fire_count for w in stored.trigger_subscriptions] == [1, 0]

    async def test_a_watch_past_its_deadline_cannot_be_claimed(self, repo, make_doc):
        deadline = datetime(2026, 12, 2, 18, tzinfo=UTC)
        watch = _subscription(expires_at=deadline)
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))

        assert await self._claim(repo, created.id, watch, deadline) is None
        assert await self._claim(repo, created.id, watch, deadline - _ONE_MS) == 1

    async def test_another_users_todo_cannot_be_claimed(self, repo, make_doc):
        watch = _subscription()
        created = await repo.create(make_doc(user_id="u2", trigger_subscriptions=[watch]))

        assert await self._claim(repo, created.id, watch, datetime.now(UTC)) is None

    async def test_a_watch_stored_before_lifetimes_counts_from_zero(
        self, repo, make_doc, raw_collection
    ):
        watch = _subscription()
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))
        await raw_collection.update_one(
            {"_id": ObjectId(created.id)},
            {
                "$unset": {
                    "trigger_subscriptions.0.max_fires": "",
                    "trigger_subscriptions.0.expires_at": "",
                    "trigger_subscriptions.0.fire_count": "",
                }
            },
        )

        assert await self._claim(repo, created.id, watch, datetime.now(UTC)) == 1

    async def test_a_released_fire_can_be_claimed_again(self, repo, make_doc):
        watch = _subscription(max_fires=1)
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))
        now = datetime.now(UTC)
        await self._claim(repo, created.id, watch, now)

        released = await repo.release_subscription_fire(
            created.id, user_id="u1", subscription_id=watch.id
        )

        assert released is True
        assert await self._claim(repo, created.id, watch, now) == 1

    async def test_an_uncounted_watch_has_nothing_to_release(self, repo, make_doc):
        watch = _subscription(max_fires=1)
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))

        released = await repo.release_subscription_fire(
            created.id, user_id="u1", subscription_id=watch.id
        )

        assert released is False
        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None
        assert stored.trigger_subscriptions[0].fire_count == 0


class TestClaimSubscriptionRepeat:
    """The repeat claim is one atomic stamp per subject that holds off its repeats for a while."""

    HOLD = timedelta(days=5)

    async def _claim(
        self, repo, todo_id: str, watch: TriggerSubscription, now: datetime, subject: str = "acct-a"
    ) -> bool:
        return await repo.claim_subscription_repeat(
            todo_id,
            user_id="u1",
            subscription_id=watch.id,
            subject=subject,
            now=now,
            holds_off=self.HOLD,
        )

    async def test_concurrent_events_about_one_subject_claim_it_once(self, repo, make_doc):
        watch = _subscription()
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))
        now = datetime.now(UTC)

        claims = await asyncio.gather(
            *(self._claim(repo, created.id, watch, now) for _ in range(8))
        )

        assert claims.count(True) == 1

    async def test_a_repeat_is_held_off_until_the_hold_has_passed(self, repo, make_doc):
        watch = _subscription()
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))
        first = datetime(2026, 12, 1, 9, tzinfo=UTC)
        await self._claim(repo, created.id, watch, first)

        assert await self._claim(repo, created.id, watch, first + self.HOLD - _ONE_MS) is False
        assert await self._claim(repo, created.id, watch, first + self.HOLD) is True

    async def test_another_subject_is_not_held_off(self, repo, make_doc):
        watch = _subscription()
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))
        now = datetime.now(UTC)
        await self._claim(repo, created.id, watch, now)

        assert await self._claim(repo, created.id, watch, now, subject="acct-b") is True

    async def test_the_claim_is_kept_on_the_named_watch(self, repo, make_doc):
        watch, other = _subscription(), _subscription(trigger_name="slack_new_message")
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch, other]))
        now = datetime(2026, 12, 1, 9, tzinfo=UTC)

        await self._claim(repo, created.id, watch, now)

        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None
        assert [w.repeat_claims for w in stored.trigger_subscriptions] == [{"acct-a": now}, {}]

    async def test_another_users_todo_cannot_be_claimed(self, repo, make_doc):
        watch = _subscription()
        created = await repo.create(make_doc(user_id="u2", trigger_subscriptions=[watch]))

        assert await self._claim(repo, created.id, watch, datetime.now(UTC)) is False

    async def test_a_claim_that_can_no_longer_hold_anything_off_is_dropped(
        self, repo, make_doc
    ) -> None:
        """Otherwise the map grows one entry per account the user ever connected, forever."""
        watch = _subscription()
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))
        first = datetime(2026, 12, 1, 9, tzinfo=UTC)
        await self._claim(repo, created.id, watch, first)

        later = first + self.HOLD
        await self._claim(repo, created.id, watch, later, subject="acct-b")

        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None
        assert stored.trigger_subscriptions[0].repeat_claims == {"acct-b": later}

    async def test_pruning_one_watch_leaves_another_watchs_claims_alone(self, repo, make_doc):
        """A claim past its hold on a different watch is that watch's to expire, not this one's."""
        watch, other = _subscription(), _subscription(trigger_name="slack_new_message")
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch, other]))
        first = datetime(2026, 12, 1, 9, tzinfo=UTC)
        await self._claim(repo, created.id, watch, first)
        await self._claim(repo, created.id, other, first)

        later = first + self.HOLD
        await self._claim(repo, created.id, watch, later, subject="acct-b")

        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None
        assert [w.repeat_claims for w in stored.trigger_subscriptions] == [
            {"acct-b": later},
            {"acct-a": first},
        ]

    async def test_a_held_repeat_does_not_touch_updated_at(self, repo, make_doc):
        """Pruning runs before the claim is refused, so it must not read as fresh activity."""
        watch = _subscription()
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))
        first = datetime(2026, 12, 1, 9, tzinfo=UTC)
        assert await self._claim(repo, created.id, watch, first) is True
        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None

        assert await self._claim(repo, created.id, watch, first + _ONE_MS) is False

        after = await repo.get(created.id, user_id="u1")
        assert after is not None
        assert after.updated_at == stored.updated_at

    async def test_a_prune_that_fails_leaves_no_claim_behind(
        self, repo, make_doc, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A claim stored by a call that then raised is a slot nobody can ever give back."""

        async def _explode(*_: object, **__: object) -> None:
            raise RuntimeError("mongo down")

        watch = _subscription()
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))
        monkeypatch.setattr(repo, "_prune_repeat_claims", _explode)

        with pytest.raises(RuntimeError):
            await self._claim(repo, created.id, watch, datetime(2026, 12, 1, 9, tzinfo=UTC))

        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None
        assert stored.trigger_subscriptions[0].repeat_claims == {}


class TestReleaseSubscriptionRepeat:
    """Giving a repeat slot back only undoes the claim the event that took it actually made."""

    HOLD = timedelta(days=5)

    @staticmethod
    async def _claim(repo, todo_id: str, watch: TriggerSubscription, now: datetime) -> None:
        assert (
            await repo.claim_subscription_repeat(
                todo_id,
                user_id="u1",
                subscription_id=watch.id,
                subject="acct-a",
                now=now,
                holds_off=TestReleaseSubscriptionRepeat.HOLD,
            )
            is True
        )

    async def test_the_event_that_took_the_slot_gives_it_back(self, repo, make_doc):
        watch = _subscription()
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))
        now = datetime(2026, 12, 1, 9, tzinfo=UTC)
        await self._claim(repo, created.id, watch, now)

        released = await repo.release_subscription_repeat(
            created.id, user_id="u1", subscription_id=watch.id, subject="acct-a", claimed_at=now
        )

        assert released is True
        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None
        assert stored.trigger_subscriptions[0].repeat_claims == {}

    async def test_a_slot_a_newer_event_holds_is_not_given_back(self, repo, make_doc):
        watch = _subscription()
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))
        older = datetime(2026, 12, 1, 9, tzinfo=UTC)
        await self._claim(repo, created.id, watch, older)
        newer = older + self.HOLD
        assert (
            await repo.claim_subscription_repeat(
                created.id,
                user_id="u1",
                subscription_id=watch.id,
                subject="acct-a",
                now=newer,
                holds_off=self.HOLD,
            )
            is True
        )

        released = await repo.release_subscription_repeat(
            created.id,
            user_id="u1",
            subscription_id=watch.id,
            subject="acct-a",
            claimed_at=older,
        )

        assert released is False
        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None
        assert stored.trigger_subscriptions[0].repeat_claims == {"acct-a": newer}


_REPEAT_PAYLOAD: dict[str, object] = {"integration_id": "splitwise"}


class TestAPruneFailureDoesNotSuppressTheNextEvent:
    """A failed claim skips one event, not every event about that subject for the whole window.

    The repository contract proves the claim is not stored. This drives the real dispatch
    over the real repository to prove the consequence: the next event still runs.
    """

    HOLD = timedelta(days=5)

    @staticmethod
    async def _watchful_todo(repo, make_doc) -> TodoDocument:
        watch = _subscription(
            action=SubscriptionAction.NOTIFY,
            cooldown_seconds=0,
            repeat_cooldown=RepeatCooldown(
                key_fields=["integration_id"],
                seconds=int(TestAPruneFailureDoesNotSuppressTheNextEvent.HOLD.total_seconds()),
            ),
        )
        return await repo.create(make_doc(user_id="u1", trigger_subscriptions=[watch]))

    async def test_a_failed_claim_costs_one_event_and_never_the_next(
        self, repo, make_doc, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        created = await self._watchful_todo(repo, make_doc)
        fired = AsyncMock(return_value=True)
        monkeypatch.setattr(subscription_dispatch, "fire_subscription", fired)
        prune = todo_repository._prune_repeat_claims
        monkeypatch.setattr(
            todo_repository, "_prune_repeat_claims", AsyncMock(side_effect=RuntimeError("down"))
        )

        assert (
            await dispatch_to_subscribed_todos("gmail_new_message", None, "u1", _REPEAT_PAYLOAD)
            == 0
        )
        assert fired.await_count == 0
        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None
        assert stored.trigger_subscriptions[0].repeat_claims == {}

        monkeypatch.setattr(todo_repository, "_prune_repeat_claims", prune)

        assert (
            await dispatch_to_subscribed_todos("gmail_new_message", None, "u1", _REPEAT_PAYLOAD)
            == 1
        )
        assert fired.await_count == 1
        stored = await repo.get(created.id, user_id="u1")
        assert stored is not None
        assert list(stored.trigger_subscriptions[0].repeat_claims) == [
            hashlib.sha256(json.dumps([_REPEAT_PAYLOAD["integration_id"]]).encode()).hexdigest()
        ]


class TestListWithExpiredSubscriptions:
    """The expiry safety net reads every user's open todos with a watch past its deadline."""

    async def test_it_finds_open_todos_past_a_deadline_across_users(self, repo, make_doc):
        cutoff = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
        past = _subscription(expires_at=cutoff - timedelta(minutes=1))
        due = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[past]))
        other_user = await repo.create(make_doc(user_id="u2", trigger_subscriptions=[past]))
        await repo.create(make_doc(user_id="u1", trigger_subscriptions=[past], completed=True))
        await repo.create(
            make_doc(
                user_id="u1",
                trigger_subscriptions=[_subscription(expires_at=cutoff + timedelta(minutes=1))],
            )
        )
        await repo.create(make_doc(user_id="u1", trigger_subscriptions=[_subscription()]))

        found = await repo.list_with_expired_subscriptions(before=cutoff, limit=10)

        assert {todo.id for todo in found} == {due.id, other_user.id}

    async def test_it_reads_no_more_than_its_limit(self, repo, make_doc):
        cutoff = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
        for _ in range(3):
            await repo.create(make_doc(trigger_subscriptions=[_subscription(expires_at=cutoff)]))

        assert len(await repo.list_with_expired_subscriptions(before=cutoff, limit=2)) == 2


class TestAddTriggerSubscription:
    """The watch append is one atomic update that dedupes in Mongo, never a read-modify-write."""

    async def test_a_new_watch_joins_the_ones_already_there(self, repo, make_doc):
        first = _subscription(trigger_name="slack_new_message")
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[first]))
        second = _subscription()

        updated = await repo.add_trigger_subscription(created.id, user_id="u1", subscription=second)

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [first.id, second.id]
        assert updated.updated_at > created.updated_at
        cached = await repo.get(created.id, user_id="u1")
        assert cached is not None
        assert [sub.id for sub in cached.trigger_subscriptions] == [first.id, second.id]

    @pytest.mark.regression
    async def test_an_identical_active_watch_is_kept_and_nothing_is_appended(self, repo, make_doc):
        existing = _subscription(
            conditions=[_condition("thread_id", "t-1"), _condition("from", "a@b.c")],
            trigger_data={"window": "1h", "channel": "C1"},
        )
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[existing]))
        # The same watch, its conditions and trigger_data keys in another order.
        twin = _subscription(
            conditions=[_condition("from", "a@b.c"), _condition("thread_id", "t-1")],
            trigger_data={"channel": "C1", "window": "1h"},
        )

        updated = await repo.add_trigger_subscription(created.id, user_id="u1", subscription=twin)

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [existing.id]
        assert updated.updated_at == created.updated_at

    @pytest.mark.regression
    async def test_a_paused_twin_is_not_a_duplicate(self, repo, make_doc):
        """Regression: a re-added watch returned its paused twin, which cannot fire."""
        paused = _subscription(status=TriggerSubscriptionStatus.PAUSED)
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[paused]))
        live = _subscription()

        updated = await repo.add_trigger_subscription(created.id, user_id="u1", subscription=live)

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [paused.id, live.id]

    async def test_a_paused_watch_is_appended_beside_its_active_twin(self, repo, make_doc):
        live = _subscription()
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[live]))
        paused = _subscription(status=TriggerSubscriptionStatus.PAUSED)

        updated = await repo.add_trigger_subscription(created.id, user_id="u1", subscription=paused)

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [live.id, paused.id]

    async def test_an_append_stamps_updated_at_in_utc_whatever_the_host_zone(
        self, repo, make_doc, monkeypatch
    ):
        created = await repo.create(make_doc(user_id="u1"))
        with _host_zone_ahead_of_utc(monkeypatch):
            updated = await repo.add_trigger_subscription(
                created.id, user_id="u1", subscription=_subscription()
            )

        assert updated is not None
        assert abs(updated.updated_at - datetime.now(UTC)) < timedelta(minutes=1)

    @pytest.mark.parametrize(
        "different",
        [
            {"cooldown_seconds": 3600},
            {"trigger_data": {"window": "15m"}},
            {"account_id": "acct_home"},
            {"action": SubscriptionAction.NOTIFY},
            {"match": ConditionMatch.ANY},
            {"conditions": [_condition("thread_id", "t-2")]},
            {"repeat_cooldown": RepeatCooldown(key_fields=["thread_id"], seconds=3600)},
            {"trigger_name": "gmail_email_sent"},
        ],
    )
    async def test_a_watch_with_other_settings_is_another_watch(self, repo, make_doc, different):
        existing = _subscription(
            account_id="acct_work",
            conditions=[_condition("thread_id", "t-1")],
            trigger_data={"window": "1h"},
        )
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[existing]))
        other = existing.model_copy(update={"id": "other", **different})

        updated = await repo.add_trigger_subscription(created.id, user_id="u1", subscription=other)

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [existing.id, "other"]

    async def test_a_twin_that_ends_differently_is_the_same_watch(self, repo, make_doc):
        existing = _subscription(max_fires=1, expires_at=datetime(2030, 1, 1, 23, tzinfo=UTC))
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[existing]))
        retried = existing.model_copy(
            update={"id": "retry", "expires_at": datetime(2030, 1, 1, 23, 0, 4, tzinfo=UTC)}
        )

        updated = await repo.add_trigger_subscription(
            created.id, user_id="u1", subscription=retried
        )

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [existing.id]

    async def test_a_value_shaped_like_a_field_path_is_stored_as_written(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1"))
        watch = _subscription(
            conditions=[_condition("subject", "$title")], trigger_data={"tag": "$labels"}
        )

        updated = await repo.add_trigger_subscription(created.id, user_id="u1", subscription=watch)

        assert updated is not None
        (stored,) = updated.trigger_subscriptions
        assert stored.conditions[0].value == "$title"
        assert stored.trigger_data == {"tag": "$labels"}

    async def test_the_append_is_scoped_to_the_todos_owner(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1"))

        assert (
            await repo.add_trigger_subscription(
                created.id, user_id="u2", subscription=_subscription()
            )
            is None
        )
        unchanged = await repo.get(created.id, user_id="u1")
        assert unchanged is not None and unchanged.trigger_subscriptions == []


class TestRemoveTriggerSubscriptions:
    async def test_pulls_only_the_named_watch_and_returns_the_todo_before(self, repo, make_doc):
        kept, gone = _subscription(trigger_name="slack_new_message"), _subscription()
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[kept, gone]))
        await repo.get(created.id, user_id="u1")  # warm the entity cache

        before = await repo.remove_trigger_subscriptions(
            created.id, user_id="u1", subscription_ids=[gone.id]
        )

        assert before is not None
        assert [sub.id for sub in before.trigger_subscriptions] == [kept.id, gone.id]
        after = await repo.get(created.id, user_id="u1")
        assert after is not None
        assert [sub.id for sub in after.trigger_subscriptions] == [kept.id]

    async def test_a_watch_the_todo_does_not_hold_removes_nothing(self, repo, make_doc):
        kept = _subscription()
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=[kept]))

        assert (
            await repo.remove_trigger_subscriptions(
                created.id, user_id="u1", subscription_ids=["absent"]
            )
            is None
        )
        after = await repo.get(created.id, user_id="u1")
        assert after is not None
        assert [sub.id for sub in after.trigger_subscriptions] == [kept.id]

    async def test_removing_the_last_paused_watch_unblocks_the_todo(self, repo, make_doc):
        paused = _subscription(status=TriggerSubscriptionStatus.PAUSED)
        created = await repo.create(
            make_doc(user_id="u1", trigger_subscriptions=[paused], labels=[BLOCKING_LABEL])
        )

        await repo.remove_trigger_subscriptions(
            created.id, user_id="u1", subscription_ids=[paused.id]
        )

        after = await repo.get(created.id, user_id="u1")
        assert after is not None and BLOCKING_LABEL not in after.labels

    async def test_a_todo_with_another_paused_watch_stays_blocked(self, repo, make_doc):
        paused = [_subscription(status=TriggerSubscriptionStatus.PAUSED) for _ in range(2)]
        created = await repo.create(
            make_doc(user_id="u1", trigger_subscriptions=paused, labels=[BLOCKING_LABEL])
        )

        await repo.remove_trigger_subscriptions(
            created.id, user_id="u1", subscription_ids=[paused[0].id]
        )

        after = await repo.get(created.id, user_id="u1")
        assert after is not None and BLOCKING_LABEL in after.labels


class TestClearTriggerSubscriptions:
    async def test_drops_every_watch_and_returns_what_it_dropped(self, repo, make_doc):
        watches = [_subscription(), _subscription(status=TriggerSubscriptionStatus.PAUSED)]
        created = await repo.create(make_doc(user_id="u1", trigger_subscriptions=watches))
        await repo.get(created.id, user_id="u1")  # warm the entity cache

        before = await repo.clear_trigger_subscriptions(created.id, user_id="u1")

        assert before is not None
        assert [sub.id for sub in before.trigger_subscriptions] == [w.id for w in watches]
        after = await repo.get(created.id, user_id="u1")
        assert after is not None and after.trigger_subscriptions == []

    async def test_a_todo_without_watches_has_nothing_to_clear(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1"))

        assert await repo.clear_trigger_subscriptions(created.id, user_id="u1") is None

    async def test_clearing_a_paused_watch_unblocks_the_todo(self, repo, make_doc):
        paused = _subscription(status=TriggerSubscriptionStatus.PAUSED)
        created = await repo.create(
            make_doc(user_id="u1", trigger_subscriptions=[paused], labels=[BLOCKING_LABEL])
        )

        await repo.clear_trigger_subscriptions(created.id, user_id="u1")

        after = await repo.get(created.id, user_id="u1")
        assert after is not None and BLOCKING_LABEL not in after.labels


class TestPauseAndResumeTriggerSubscriptions:
    async def test_pausing_marks_only_the_named_watches_and_blocks_the_todo_once(
        self, repo, make_doc
    ):
        hit, spared = _subscription(), _subscription(trigger_name="slack_new_message")
        created = await repo.create(
            make_doc(user_id="u1", labels=["keepme"], trigger_subscriptions=[hit, spared])
        )
        await repo.get(created.id, user_id="u1")  # warm the entity cache

        for _ in range(2):
            paused = await repo.pause_trigger_subscriptions(
                created.id, user_id="u1", subscription_ids={hit.id}
            )

        assert paused is not None
        assert {s.id: s.status for s in paused.trigger_subscriptions} == {
            hit.id: TriggerSubscriptionStatus.PAUSED,
            spared.id: TriggerSubscriptionStatus.ACTIVE,
        }
        assert paused.labels == ["keepme", BLOCKING_LABEL]
        cached = await repo.get(created.id, user_id="u1")
        assert cached is not None and cached.labels == ["keepme", BLOCKING_LABEL]

    async def test_resuming_the_last_paused_watch_lifts_the_block(self, repo, make_doc):
        watch = _subscription(
            status=TriggerSubscriptionStatus.PAUSED, composio_trigger_ids=["ti_old"]
        )
        created = await repo.create(
            make_doc(user_id="u1", labels=[BLOCKING_LABEL, "keepme"], trigger_subscriptions=[watch])
        )

        resumed = await repo.resume_trigger_subscriptions(
            created.id, user_id="u1", trigger_ids={watch.id: ["ti_new"]}
        )

        assert resumed is not None
        (stored,) = resumed.trigger_subscriptions
        assert stored.status is TriggerSubscriptionStatus.ACTIVE
        assert stored.composio_trigger_ids == ["ti_new"]
        assert resumed.labels == ["keepme"]
        cached = await repo.get(created.id, user_id="u1")
        assert cached is not None and cached.labels == ["keepme"]

    async def test_a_watch_still_paused_keeps_the_block(self, repo, make_doc):
        work = _subscription(status=TriggerSubscriptionStatus.PAUSED, account_id="acct_work")
        home = _subscription(status=TriggerSubscriptionStatus.PAUSED, account_id="acct_home")
        created = await repo.create(
            make_doc(user_id="u1", labels=[BLOCKING_LABEL], trigger_subscriptions=[work, home])
        )
        listing = {"user_id": "u1", "params": _all_params(), "inbox_project_id": None}
        await repo.list_page(**listing)  # warm the cached listing

        resumed = await repo.resume_trigger_subscriptions(
            created.id, user_id="u1", trigger_ids={work.id: []}
        )

        assert resumed is not None
        assert {s.id: s.status for s in resumed.trigger_subscriptions} == {
            work.id: TriggerSubscriptionStatus.ACTIVE,
            home.id: TriggerSubscriptionStatus.PAUSED,
        }
        assert resumed.labels == [BLOCKING_LABEL]
        (listed,) = (await repo.list_page(**listing)).items
        assert listed.trigger_subscriptions[0].status is TriggerSubscriptionStatus.ACTIVE

    async def test_resuming_a_missing_todo_writes_nothing(self, repo):
        assert (
            await repo.resume_trigger_subscriptions(
                str(ObjectId()), user_id="u1", trigger_ids={"absent": []}
            )
            is None
        )


class TestCrossDomainDeletes:
    """Finders/deletes used by the onboarding + dev-reset cross-domain callers."""

    async def test_delete_all_for_user_is_scoped(self, repo, make_doc):
        await repo.create(make_doc(user_id="u1", title="a"))
        await repo.create(make_doc(user_id="u1", title="b"))
        await repo.create(make_doc(user_id="u2", title="c"))
        assert await repo.delete_all_for_user("u1") == 2
        assert await repo.delete_all_for_user("u2") == 1

    async def test_onboarding_todos_list_and_delete(self, repo, make_doc):
        await repo.create(make_doc(user_id="u1", title="ob1", labels=["onboarding"]))
        await repo.create(make_doc(user_id="u1", title="ob2", labels=["onboarding"]))
        await repo.create(make_doc(user_id="u1", title="other", labels=["work"]))
        listed = await repo.list_onboarding_todos("u1", limit=10)
        assert {t.title for t in listed} == {"ob1", "ob2"}
        assert await repo.delete_onboarding_todos("u1") == 2
        assert await repo.list_onboarding_todos("u1", limit=10) == []


class TestTrackedShortIdFinder:
    """find_tracked_by_short_id backs slug-shortid folder resolution."""

    async def test_matches_object_id_suffix_for_tracked_todos_only(self, repo, make_doc):
        tracked = await repo.create(make_doc(user_id="u1", labels=[GAIA_TRACKED_LABEL]))
        plain = await repo.create(make_doc(user_id="u1", labels=[]))

        assert [
            t.id for t in await repo.find_tracked_by_short_id("u1", short_id=tracked.id[-8:])
        ] == [tracked.id]
        assert await repo.find_tracked_by_short_id("u1", short_id=plain.id[-8:]) == []

    async def test_is_user_scoped(self, repo, make_doc):
        mine = await repo.create(make_doc(user_id="u1", labels=[GAIA_TRACKED_LABEL]))

        assert await repo.find_tracked_by_short_id("u2", short_id=mine.id[-8:]) == []

    async def test_regex_metacharacters_in_short_id_are_literal(self, repo, make_doc):
        await repo.create(make_doc(user_id="u1", labels=[GAIA_TRACKED_LABEL]))

        assert await repo.find_tracked_by_short_id("u1", short_id=".{8}") == []

    @pytest.mark.regression
    async def test_malformed_short_ids_match_nothing(self, repo, make_doc):
        tracked = await repo.create(make_doc(user_id="u1", labels=[GAIA_TRACKED_LABEL]))
        full = tracked.id[-8:]
        assert [t.id for t in await repo.find_tracked_by_short_id("u1", short_id=full)] == [
            tracked.id
        ]
        for bad in ("", full[-4:], "zzzzzzzz", "ABCDEF12", f"{full}x"):
            assert await repo.find_tracked_by_short_id("u1", short_id=bad) == []


class TestLegacyMigrationScan:
    """list_tracked_for_legacy_migration pages every todo in _id order, so the sweep can't skip records."""

    @pytest.mark.regression
    async def test_pages_active_and_completed_in_id_order(self, repo, make_doc):
        first = await repo.create(make_doc(user_id="u1", labels=[GAIA_TRACKED_LABEL]))
        await repo.create(make_doc(user_id="u1", labels=[]))
        last = await repo.create(
            make_doc(user_id="u1", labels=[GAIA_TRACKED_LABEL], completed=True)
        )

        page_one = await repo.list_tracked_for_legacy_migration(limit=2)
        assert [t.id for t in page_one] == sorted([first.id, last.id])[:2]
        page_two = await repo.list_tracked_for_legacy_migration(limit=2, after_id=page_one[-1].id)
        assert [t.id for t in page_two] == sorted([first.id, last.id])[2:]
        assert await repo.list_tracked_for_legacy_migration(limit=2, after_id=last.id) == []


class TestLinkWorkflow:
    """link_workflow is the only writer of workflow_id, and it never links a tracked todo."""

    async def test_links_a_classic_todo(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1", labels=[]))
        linked = await repo.link_workflow(created.id, user_id="u1", workflow_id="wf1")
        assert linked is not None and linked.workflow_id == "wf1"

    async def test_refuses_a_tracked_todo_and_writes_nothing(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1", labels=[GAIA_TRACKED_LABEL]))
        assert await repo.link_workflow(created.id, user_id="u1", workflow_id="wf1") is None
        stored = await repo.get_by_id(created.id)
        assert stored is not None and stored.workflow_id is None

    async def test_is_user_scoped(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="owner", labels=[]))
        assert await repo.link_workflow(created.id, user_id="attacker", workflow_id="wf1") is None

    async def test_a_link_is_visible_through_the_cached_read(self, repo, make_doc):
        created = await repo.create(make_doc(user_id="u1", labels=[]))
        primed = await repo.get(created.id, user_id="u1")
        assert primed is not None and primed.workflow_id is None

        await repo.link_workflow(created.id, user_id="u1", workflow_id="wf1")

        fresh = await repo.get(created.id, user_id="u1")
        assert fresh is not None and fresh.workflow_id == "wf1"


class TestOpenExternalRefIndex:
    """One open todo per (user, external object), enforced by the index startup ships."""

    @pytest.fixture(autouse=True)
    async def _shipped_index(self, raw_collection) -> None:
        await raw_collection.create_index(
            indexes.TODO_OPEN_EXTERNAL_REF_KEYS, **indexes.TODO_OPEN_EXTERNAL_REF_OPTIONS
        )

    @staticmethod
    def _thread(thread_id: str = "thread-1") -> todo_models.ExternalRef:
        return todo_models.ExternalRef(
            source=todo_models.ExternalRefSource.GMAIL_THREAD, id=thread_id
        )

    async def test_a_second_open_todo_for_the_same_thread_is_rejected(self, repo, make_doc):
        await repo.create(make_doc(user_id="u1", external_ref=self._thread()))
        with pytest.raises(AlreadyExistsError):
            await repo.create(make_doc(user_id="u1", external_ref=self._thread()))

    async def test_completing_the_todo_frees_the_thread(self, repo, make_doc):
        first = await repo.create(make_doc(user_id="u1", external_ref=self._thread()))
        await repo.update(first.id, user_id="u1", update=TodoUpdate(completed=True))

        second = await repo.create(make_doc(user_id="u1", external_ref=self._thread()))

        assert second.id != first.id
        assert second.external_ref == self._thread()

    async def test_todos_without_a_ref_never_collide(self, repo, make_doc):
        for i in range(3):
            await repo.create(make_doc(user_id="u1", title=f"plain {i}"))
        assert await repo.count_for_user("u1") == 3

    async def test_the_same_thread_is_independent_per_user_and_per_thread(self, repo, make_doc):
        await repo.create(make_doc(user_id="u1", external_ref=self._thread()))
        await repo.create(make_doc(user_id="u2", external_ref=self._thread()))
        await repo.create(make_doc(user_id="u1", external_ref=self._thread("thread-2")))
        assert await repo.count_for_user("u1") == 2

    async def test_a_ref_lookup_is_served_by_the_partial_index(self, raw_collection):
        """An untyped equality is not provably inside the partial filter, so Mongo scanned every open todo."""
        query = {
            "user_id": "u1",
            **todos_repository_module._external_ref_filter(self._thread()),
            "completed": False,
        }

        plan = (await raw_collection.find(query).explain())["queryPlanner"]["winningPlan"]

        assert indexes.TODO_OPEN_EXTERNAL_REF_OPTIONS["name"] in str(plan)

    async def test_find_open_by_external_ref_returns_only_the_open_owner_todo(self, repo, make_doc):
        done = await repo.create(make_doc(user_id="u1", external_ref=self._thread()))
        await repo.update(done.id, user_id="u1", update=TodoUpdate(completed=True))
        open_todo = await repo.create(make_doc(user_id="u1", external_ref=self._thread()))
        await repo.create(make_doc(user_id="u1", external_ref=self._thread("thread-2")))

        found = await repo.find_open_by_external_ref("u1", self._thread())

        assert found is not None and found.id == open_todo.id
        assert await repo.find_open_by_external_ref("u2", self._thread()) is None
        assert await repo.find_open_by_external_ref("u1", self._thread("thread-3")) is None


class TestBriefingReads:
    """The briefing's look-back (completed since) and open-todos reads."""

    async def test_lists_todos_completed_since_the_cutoff_newest_first(
        self, repo, make_doc, raw_collection
    ):
        since = datetime(2026, 10, 14, 6, 0, tzinfo=UTC)
        done = {
            "at_cutoff": since,
            "latest": since + timedelta(hours=2),
            "before": since - timedelta(seconds=1),
        }
        ids: dict[str, str] = {}
        for title, completed_at in done.items():
            todo = await repo.create(make_doc(user_id="u-lookback", title=title, completed=True))
            await raw_collection.update_one(
                {"_id": ObjectId(todo.id)}, {"$set": {"completed_at": completed_at}}
            )
            ids[title] = todo.id
        still_open = await repo.create(make_doc(user_id="u-lookback", title="open"))
        await raw_collection.update_one(
            {"_id": ObjectId(still_open.id)}, {"$set": {"completed_at": since}}
        )

        found = await repo.list_completed_since("u-lookback", since=since)

        assert [t.id for t in found] == [ids["latest"], ids["at_cutoff"]]

    async def test_lists_the_users_activity_on_one_kind_of_outside_object_since_the_cutoff(
        self, repo, make_doc, raw_collection
    ):
        user_id, since = "u-activity", datetime(2026, 10, 14, 6, 0, tzinfo=UTC)
        gmail = todo_models.ExternalRefSource.GMAIL_THREAD
        desk = todo_models.ExternalRefSource.INBOX_DESK

        async def seed(
            title: str, source, *, created_at: datetime, completed_at=None, user=user_id
        ):
            todo = await repo.create(
                make_doc(
                    user_id=user,
                    title=title,
                    external_ref=todo_models.ExternalRef(source=source, id=title),
                )
            )
            fields = {"created_at": created_at, "completed_at": completed_at}
            await raw_collection.update_one({"_id": ObjectId(todo.id)}, {"$set": fields})
            return todo.id

        old = since - timedelta(days=3)
        opened = await seed("opened", gmail, created_at=since)
        closed = await seed("closed", gmail, created_at=old, completed_at=since)
        await seed("stale", gmail, created_at=old, completed_at=since - timedelta(seconds=1))
        await seed("other-kind", desk, created_at=since)
        await seed("theirs", gmail, created_at=since, user="someone-else")

        found = await repo.list_external_ref_activity_since(user_id, gmail, since=since)

        assert sorted(t.id for t in found) == sorted([opened, closed])

    async def test_lists_the_users_own_open_todos_most_recently_updated_first(
        self, repo, make_doc, raw_collection
    ):
        user_id = "u-open"
        older = await repo.create(make_doc(user_id=user_id, title="older"))
        newer = await repo.create(make_doc(user_id=user_id, title="newer"))
        await repo.create(make_doc(user_id=user_id, title="tracked", labels=[GAIA_TRACKED_LABEL]))
        await repo.create(make_doc(user_id=user_id, title="done", completed=True))
        await repo.create(make_doc(user_id="someone-else", title="theirs"))
        for hour, todo in enumerate([older, newer]):
            await raw_collection.update_one(
                {"_id": ObjectId(todo.id)},
                {"$set": {"updated_at": datetime(2026, 10, 14, hour, tzinfo=UTC)}},
            )

        found = await repo.list_open_user_todos(user_id, limit=10)

        assert [t.id for t in found] == [newer.id, older.id]
        assert [t.id for t in await repo.list_open_user_todos(user_id, limit=1)] == [newer.id]


async def test_running_tracked_todos_are_the_users_open_unpaused_tracked_ones(repo, make_doc):
    running = await repo.create(make_doc(user_id="u1", labels=[GAIA_TRACKED_LABEL], title="run"))
    await repo.create(make_doc(user_id="u1", title="untracked"))
    await repo.create(
        make_doc(user_id="u1", labels=[GAIA_TRACKED_LABEL], title="done", completed=True)
    )
    await repo.create(
        make_doc(
            user_id="u1",
            labels=[GAIA_TRACKED_LABEL],
            title="paused",
            pause_reason=DeactivationReason.USER_DORMANT,
        )
    )
    await repo.create(make_doc(user_id="u2", labels=[GAIA_TRACKED_LABEL], title="other"))

    found = await repo.find_running_tracked_for_user("u1")

    assert [todo.id for todo in found] == [running.id]
