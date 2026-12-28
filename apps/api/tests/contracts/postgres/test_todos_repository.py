"""Contract + finder tests for TodosRepository against real Postgres + Redis.

Todos is the heaviest repository, so this file also exercises the base
primitives it relies on, bulk writes and their user-scope enforcement.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import time

import pytest
from sqlalchemy import insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.todos import (
    BLOCKING_LABEL,
    GAIA_TRACKED_LABEL,
    ONBOARDING_LABEL,
    TODO_STATS_LABEL_LIMIT,
    InboxDeskAsk,
    WaitingOn,
)
from app.constants.trigger_gates import GATE_RECENT_SKIPS_KEPT, GateAuthor, SystemGatePreset
from app.constants.triggers import TRIGGER_EVENT_STAMP_INTERVAL
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.repositories.todos import TodosRepository
from app.db.tables.productivity import (
    TodoRow,
    TodoSubtaskRow,
    TodoTriggerSubscriptionRow,
    TodoWatchRepeatClaimRow,
)
from app.db.tables.vectors import CanvasEmbedding, TodoEmbedding
from app.db.unit_of_work import current_unit, unit_of_work
from app.models import todo_models
from app.models.scheduler_models import DeactivationReason
from app.models.todo_models import (
    ExternalRef,
    ExternalRefSource,
    Priority,
    SearchMode,
    SubTask,
    TodoDayWindow,
    TodoDocument,
    TodoLabelCount,
    TodoSearchParams,
    TodoUpdate,
)
from app.models.trigger_configs import SANDBOX_RUN_TRIGGER
from app.models.trigger_gate_models import AuthoredGate, GateSkipRecord, SystemGate
from app.models.trigger_subscription_models import (
    ConditionMatch,
    ConditionOperator,
    RepeatCooldown,
    SubscriptionAction,
    SubscriptionCondition,
    SubscriptionResolution,
    TodoWatch,
    TriggerSubscription,
    TriggerSubscriptionStatus,
)
from app.utils.timezone import Timezone
from shared.py.ids import new_object_id

USER_U = "6812f0b3c9a14e2b7d5a0001"
USER_U1 = "6812f0b3c9a14e2b7d5a0002"
USER_U2 = "6812f0b3c9a14e2b7d5a0003"
USER_U3 = "6812f0b3c9a14e2b7d5a0004"
USER_U4 = "6812f0b3c9a14e2b7d5a0005"
USER_USER_1 = "6812f0b3c9a14e2b7d5a0006"
USER_USER_A = "6812f0b3c9a14e2b7d5a0007"
USER_USER_B = "6812f0b3c9a14e2b7d5a0008"
USER_OWNER = "6812f0b3c9a14e2b7d5a0009"
USER_OTHER = "6812f0b3c9a14e2b7d5a000a"
USER_ATTACKER = "6812f0b3c9a14e2b7d5a000b"
USER_BYSTANDER = "6812f0b3c9a14e2b7d5a000c"
USER_INTRUDER = "6812f0b3c9a14e2b7d5a000d"
USER_SOMEONE_ELSE = "6812f0b3c9a14e2b7d5a000e"
USER_WRITER = "6812f0b3c9a14e2b7d5a000f"
USER_U_LOOKBACK = "6812f0b3c9a14e2b7d5a0010"
USER_U_PAUSED = "6812f0b3c9a14e2b7d5a0011"
USER_U_ACTIVITY = "6812f0b3c9a14e2b7d5a0012"
USER_U_OPEN = "6812f0b3c9a14e2b7d5a0013"
USER_UNRELATED = "6812f0b3c9a14e2b7d5a0014"
PROJECT_INBOX = "6812f0b3c9a14e2b7d5b0001"
PROJECT_P1 = "6812f0b3c9a14e2b7d5b0002"
PROJECT_P2 = "6812f0b3c9a14e2b7d5b0003"
WORKFLOW_ID = "6812f0b3c9a14e2b7d5c0001"
USERS = (
    USER_U,
    USER_U1,
    USER_U2,
    USER_U3,
    USER_U4,
    USER_USER_1,
    USER_USER_A,
    USER_USER_B,
    USER_OWNER,
    USER_OTHER,
    USER_ATTACKER,
    USER_BYSTANDER,
    USER_INTRUDER,
    USER_SOMEONE_ELSE,
    USER_WRITER,
    USER_U_LOOKBACK,
    USER_U_PAUSED,
    USER_U_ACTIVITY,
    USER_U_OPEN,
    USER_UNRELATED,
)

_DESK_GATE = SystemGate(preset=SystemGatePreset.INBOX_DESK)


pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser, pg_engine: AsyncEngine) -> TodosRepository:
    for user_id in USERS:
        await make_user(user_id)
    await _insert_rows(
        pg_engine,
        "INSERT INTO projects (id, user_id, name) VALUES (:id, :user_id, 'p')",
        [{"id": pid, "user_id": USER_U} for pid in (PROJECT_INBOX, PROJECT_P1, PROJECT_P2)],
    )
    await _insert_workflow(pg_engine, USER_U1)
    await _insert_gmail_accounts(pg_engine, USER_U1, ("acct_work", "acct_home"))
    return TodosRepository()


async def _insert_rows(engine: AsyncEngine, statement: str, rows: list[dict[str, object]]) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(statement), rows)


_MODEL = "test-model"
_LONG_AGO = datetime(2000, 1, 1, tzinfo=UTC)


async def _insert_vector(
    engine: AsyncEngine, table: type[TodoEmbedding | CanvasEmbedding], todo: str, model: str
) -> None:
    """Store a vector for the todo under model, behind the vector writers."""
    owner = select(TodoRow.user_id).where(TodoRow.id == todo).scalar_subquery()
    extra = {"snippet": "s"} if table is CanvasEmbedding else {}
    async with engine.begin() as connection:
        await connection.execute(
            insert(table).values(todo_id=todo, model=model, user_id=owner, embedding=[1.0], **extra)
        )


async def _set_columns(engine: AsyncEngine, todo_id: str, **values: object) -> None:
    """Write columns behind the repository, updated_at included: the touch trigger is off for it."""
    async with engine.begin() as connection:
        await connection.execute(text("SET LOCAL session_replication_role = replica"))
        await connection.execute(update(TodoRow).where(TodoRow.id == todo_id).values(**values))


async def _raw_rows(
    engine: AsyncEngine, row: type[TodoRow | TodoTriggerSubscriptionRow], todo_id: str
) -> list[dict[str, object]]:
    key = TodoRow.id if row is TodoRow else TodoTriggerSubscriptionRow.todo_id
    async with engine.connect() as connection:
        result = await connection.execute(select(row.__table__).where(key == todo_id))
        return [dict(found) for found in result.mappings()]


async def _repeat_claims(engine: AsyncEngine, todo_id: str) -> list[tuple[str, str, datetime]]:
    async with engine.connect() as connection:
        result = await connection.execute(
            select(
                TodoWatchRepeatClaimRow.subscription_id,
                TodoWatchRepeatClaimRow.subject,
                TodoWatchRepeatClaimRow.claimed_at,
            ).where(TodoWatchRepeatClaimRow.todo_id == todo_id)
        )
        return [tuple(found) for found in result.all()]


async def _raw_todo_and_watches(engine: AsyncEngine, todo_id: str) -> list[dict[str, object]]:
    return [
        *await _raw_rows(engine, TodoRow, todo_id),
        *await _raw_rows(engine, TodoTriggerSubscriptionRow, todo_id),
    ]


async def _insert_todo_behind(
    engine: AsyncEngine, user_id: str, title: str, labels: list[str] | None = None
) -> None:
    """Insert a todo without the repository, so no cache generation moves."""
    await _insert_rows(
        engine,
        "INSERT INTO todos (id, user_id, title, labels, created_at)"
        " VALUES (:id, :user_id, :title, :labels, now())",
        [{"id": new_object_id(), "user_id": user_id, "title": title, "labels": labels or []}],
    )


async def _insert_gmail_accounts(
    engine: AsyncEngine, user_id: str, account_ids: tuple[str, ...]
) -> None:
    """Connect the accounts a watch limited to one of them names."""
    await _insert_rows(
        engine,
        "INSERT INTO user_integrations (user_id, integration_id, status)"
        " VALUES (:user_id, 'gmail', 'connected')",
        [{"user_id": user_id}],
    )
    await _insert_rows(
        engine,
        "INSERT INTO user_integration_accounts"
        " (user_id, integration_id, id, position, connected_account_id, label, connected_at)"
        " VALUES (:user_id, 'gmail', :id, :position, :composio_id, :id, now())",
        [
            {
                "user_id": user_id,
                "id": account_id,
                "position": position,
                "composio_id": f"ca_{account_id}",
            }
            for position, account_id in enumerate(account_ids)
        ],
    )


async def _insert_workflow(engine: AsyncEngine, user_id: str) -> None:
    await _insert_rows(
        engine,
        "INSERT INTO workflows (id, user_id, title, trigger_type, delivery, created_at)"
        " VALUES (:id, :user_id, 'wf', 'manual', 'now', now())",
        [{"id": WORKFLOW_ID, "user_id": user_id}],
    )


@pytest.fixture
def make_doc() -> Callable[..., TodoDocument]:
    def _make(**overrides: object) -> TodoDocument:
        done = {"completed_at": datetime.now(UTC)} if overrides.get("completed") else {}
        return TodoDocument.model_validate(
            {"user_id": USER_USER_1, "title": "Task", **done, **overrides}
        )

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
def _host_zone_ahead_of_utc(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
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
            make_doc(user_id=USER_U, activity_content="- ran", trigger_subscriptions=[watch, other])
        )
        skips = _skips(100)

        for skip in skips:
            await repo.remember_subscription_gate_skip(
                user_id=USER_U, subscription_id=watch.id, skip=skip
            )

        stored = await repo.get(doc.id, user_id=USER_U)
        kept, untouched = (w.gate for w in stored.trigger_subscriptions)
        assert kept.recent_skips == skips[-GATE_RECENT_SKIPS_KEPT:]
        assert GATE_RECENT_SKIPS_KEPT == 5
        assert kept.skipped_count == 100
        assert (untouched.recent_skips, untouched.skipped_count) == ([], 0)
        assert stored.activity_content == "- ran"

    async def test_a_skip_is_never_written_to_another_users_watch(self, repo, make_doc):
        gate = AuthoredGate(condition="the email needs me", author=GateAuthor.GAIA)
        watch = _subscription(gate=gate)
        doc = await repo.create(make_doc(user_id=USER_U, trigger_subscriptions=[watch]))

        await repo.remember_subscription_gate_skip(
            user_id=USER_INTRUDER, subscription_id=watch.id, skip=_skips(1)[0]
        )

        stored = await repo.get(doc.id, user_id=USER_U)
        assert stored.trigger_subscriptions[0].gate.skipped_count == 0

    async def test_a_watch_whose_trigger_data_holds_an_instant_stores_it_as_json(
        self, repo, make_doc
    ):
        since = datetime(2026, 12, 1, 9, tzinfo=UTC)
        watch = _subscription(trigger_data={"since": since})

        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))

        stored = await repo.get(created.id, user_id=USER_U1)
        assert stored is not None
        assert stored.trigger_subscriptions[0].trigger_data == {"since": "2026-12-01T09:00:00Z"}

    async def test_a_watch_without_a_gate_is_left_without_one(self, repo, make_doc):
        watch = _subscription(gate=None)
        doc = await repo.create(make_doc(user_id=USER_U, trigger_subscriptions=[watch]))

        await repo.remember_subscription_gate_skip(
            user_id=USER_U, subscription_id=watch.id, skip=_skips(1)[0]
        )

        stored = await repo.get(doc.id, user_id=USER_U)
        assert stored.trigger_subscriptions[0].gate is None


class TestTodosRepository:
    """The todos repository's reads, writes and query caches on real Postgres and Redis."""

    async def list_via_cache(self, repo, user_id: str) -> list:
        page = await repo.list_page(user_id=user_id, params=_all_params(), inbox_project_id=None)
        return page.items

    @pytest.mark.parametrize("write", ["add_labels", "bulk_update", "delete_all_for_user"])
    async def test_each_write_path_orphans_only_its_users_query_caches(
        self, repo, make_doc, pg_engine, write
    ):
        mine = await repo.create(make_doc(user_id=USER_WRITER))
        await repo.create(make_doc(user_id=USER_BYSTANDER))
        writer_before = await self.list_via_cache(repo, USER_WRITER)
        assert len(await self.list_via_cache(repo, USER_BYSTANDER)) == 1
        for user in (USER_WRITER, USER_BYSTANDER):
            await _insert_todo_behind(pg_engine, user, "raw")

        if write == "add_labels":
            await repo.add_labels(mine.id, user_id=USER_WRITER, labels=["x"])
        elif write == "bulk_update":
            await repo.bulk_update(USER_WRITER, [mine.id], TodoUpdate(title="renamed"))
        else:
            await repo.delete_all_for_user(USER_WRITER)

        assert await self.list_via_cache(repo, USER_WRITER) != writer_before
        assert len(await self.list_via_cache(repo, USER_BYSTANDER)) == 1

    # ---- list_page ---------------------------------------------------------

    async def test_list_page_filters_and_paginates(self, repo, make_doc):
        for i in range(3):
            await repo.create(make_doc(user_id=USER_U, title=f"a{i}", project_id=PROJECT_P1))
        await repo.create(
            make_doc(user_id=USER_U, title="b", project_id=PROJECT_P2, completed=True)
        )
        page = await repo.list_page(
            user_id=USER_U, params=_all_params(project_id=PROJECT_P1), inbox_project_id=None
        )
        assert page.total == 3
        assert {t.project_id for t in page.items} == {PROJECT_P1}

        done = await repo.list_page(
            user_id=USER_U, params=_all_params(completed=True), inbox_project_id=None
        )
        assert done.total == 1
        assert done.items[0].title == "b"

    async def test_list_page_defaults_to_inbox_when_unfiltered(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U, title="inbox", project_id=PROJECT_INBOX))
        await repo.create(make_doc(user_id=USER_U, title="other", project_id=PROJECT_P2))
        page = await repo.list_page(
            user_id=USER_U, params=_all_params(), inbox_project_id=PROJECT_INBOX
        )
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
        for project_id in (PROJECT_INBOX, PROJECT_P2):
            await repo.create(
                make_doc(
                    user_id=USER_U,
                    title=f"Buy milk {project_id}",
                    project_id=project_id,
                    priority=Priority.HIGH,
                    labels=["errand"],
                )
            )

        page = await repo.list_page(
            user_id=USER_U, params=_all_params(**only_filter), inbox_project_id=PROJECT_INBOX
        )

        assert sorted(t.project_id for t in page.items) == [PROJECT_INBOX, PROJECT_P2]

    async def test_list_page_text_search(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U, title="Buy milk"))
        await repo.create(make_doc(user_id=USER_U, title="Call bank"))
        page = await repo.list_page(
            user_id=USER_U, params=_all_params(q="milk"), inbox_project_id=None
        )
        assert [t.title for t in page.items] == ["Buy milk"]

    async def test_list_page_orders_newest_first(self, repo, make_doc):
        """created_at descending — the order the todo list is rendered in."""
        now = datetime.now(UTC)
        # Inserted oldest-first so a stable-but-unsorted read would fail here.
        for title, age in (("Oldest", 3), ("Middle", 1), ("Newest", 0)):
            await repo.create(
                make_doc(user_id=USER_U, title=title, created_at=now - timedelta(hours=age))
            )

        page = await repo.list_page(user_id=USER_U, params=_all_params(), inbox_project_id=None)

        assert [t.title for t in page.items] == ["Newest", "Middle", "Oldest"]

    async def test_list_page_filters_by_priority(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U, title="High prio", priority=Priority.HIGH))
        await repo.create(make_doc(user_id=USER_U, title="Low prio", priority=Priority.LOW))
        await repo.create(make_doc(user_id=USER_U, title="Another high", priority=Priority.HIGH))

        page = await repo.list_page(
            user_id=USER_U, params=_all_params(priority=Priority.HIGH), inbox_project_id=None
        )

        assert page.total == 2
        assert all(t.priority is Priority.HIGH for t in page.items)

    async def test_list_page_slices_pages_without_overlap(self, repo, make_doc):
        """page/per_page walk disjoint windows, and every page reports the unpaginated total for the same filter."""
        now = datetime.now(UTC)
        for i in range(5):
            await repo.create(
                make_doc(user_id=USER_U, title=f"Todo {i}", created_at=now - timedelta(seconds=i))
            )

        pages = [
            await repo.list_page(
                user_id=USER_U, params=_all_params(page=n, per_page=2), inbox_project_id=None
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
        await repo.create(make_doc(user_id=USER_USER_A, title="A's todo"))
        await repo.create(make_doc(user_id=USER_USER_A, title="A's other todo"))
        await repo.create(make_doc(user_id=USER_USER_B, title="B's todo"))

        page_a = await repo.list_page(
            user_id=USER_USER_A, params=_all_params(), inbox_project_id=None
        )
        page_b = await repo.list_page(
            user_id=USER_USER_B, params=_all_params(), inbox_project_id=None
        )

        assert page_a.total == 2 and page_b.total == 1
        assert all(t.user_id == USER_USER_A for t in page_a.items)
        assert all(t.user_id == USER_USER_B for t in page_b.items)

    async def test_list_page_overdue_filter(self, repo, make_doc):
        """Overdue is past-due AND incomplete — a completed past-due todo is not."""
        now = datetime.now(UTC)
        await repo.create(
            make_doc(
                user_id=USER_U, title="Overdue", completed=False, due_date=now - timedelta(days=1)
            )
        )
        await repo.create(
            make_doc(
                user_id=USER_U, title="Future", completed=False, due_date=now + timedelta(days=1)
            )
        )
        await repo.create(
            make_doc(
                user_id=USER_U,
                title="Completed overdue",
                completed=True,
                due_date=now - timedelta(days=2),
            )
        )

        page = await repo.list_page(
            user_id=USER_U,
            params=_all_params(overdue=True, day_window=_utc_window()),
            inbox_project_id=None,
        )

        assert page.total == 1
        assert page.items[0].title == "Overdue"

    # ---- id finders --------------------------------------------------------

    async def test_get_by_id_is_unscoped(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_OWNER))
        fetched = await repo.get_by_id(created.id)
        assert fetched is not None and fetched.id == created.id
        assert await repo.get_by_id("0" * 24) is None

    async def test_find_by_ids_returns_only_matching_user_docs(self, repo, make_doc):
        a = await repo.create(make_doc(user_id=USER_OWNER, title="a"))
        b = await repo.create(make_doc(user_id=USER_OWNER, title="b"))
        other = await repo.create(make_doc(user_id=USER_ATTACKER, title="c"))
        found = await repo.find_by_ids(USER_OWNER, [a.id, b.id, other.id])
        assert sorted(t.title for t in found) == ["a", "b"]

    async def test_count_in_project(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U, project_id=PROJECT_P1))
        await repo.create(make_doc(user_id=USER_U, project_id=PROJECT_P1))
        await repo.create(make_doc(user_id=USER_U, project_id=PROJECT_P2))
        assert await repo.count_in_project(USER_U, PROJECT_P1) == 2

    # ---- aggregations ------------------------------------------------------

    async def test_compute_stats(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U, completed=True, priority=Priority.HIGH))
        await repo.create(
            make_doc(user_id=USER_U, completed=False, priority=Priority.LOW, labels=["x"])
        )
        await repo.create(
            make_doc(user_id=USER_U, completed=False, priority=Priority.LOW, labels=["x"])
        )
        stats = await repo.compute_stats(user_id=USER_U, window=_utc_window())
        assert stats.total == 3
        assert stats.completed == 1
        assert stats.pending == 2
        assert stats.by_priority == {"high": 1, "low": 2}
        assert stats.labels == [TodoLabelCount(name="x", count=2)]

    async def test_compute_counts(self, repo, make_doc):
        now = datetime.now(UTC)
        await repo.create(make_doc(user_id=USER_U, project_id=PROJECT_INBOX, completed=False))
        await repo.create(make_doc(user_id=USER_U, completed=True))
        await repo.create(
            make_doc(user_id=USER_U, due_date=now - timedelta(days=1), completed=False)
        )
        counts = await repo.compute_counts(
            user_id=USER_U, inbox_project_id=PROJECT_INBOX, window=_utc_window()
        )
        assert counts.inbox == 1
        assert counts.completed == 1
        assert counts.overdue == 1

    # ---- the user's todo day (TodoDayWindow) -------------------------------

    async def test_counts_bucket_open_todos_on_the_users_local_day(self, repo, make_doc):
        window = _ist_window()
        for due in (window.today_start, window.today.end):
            await repo.create(make_doc(user_id=USER_U, due_date=due))
        for due in (window.upcoming.start, window.upcoming.end):
            await repo.create(make_doc(user_id=USER_U, due_date=due))
        await repo.create(make_doc(user_id=USER_U, due_date=window.upcoming_end))
        await repo.create(make_doc(user_id=USER_U, due_date=window.today_start - _ONE_MS))
        for due in (window.today_start, window.tomorrow_start, window.today_start - _ONE_MS):
            await repo.create(make_doc(user_id=USER_U, due_date=due, completed=True))

        counts = await repo.compute_counts(user_id=USER_U, inbox_project_id="none", window=window)

        assert (counts.today, counts.upcoming, counts.overdue) == (2, 2, 1)
        assert counts.completed == 3

    async def test_stats_count_overdue_and_open_todos_per_project(self, repo, make_doc):
        window = _ist_window()
        await repo.create(
            make_doc(user_id=USER_U, project_id=PROJECT_P1, due_date=window.today_start)
        )
        await repo.create(
            make_doc(user_id=USER_U, project_id=PROJECT_P1, due_date=window.today_start - _ONE_MS)
        )
        await repo.create(
            make_doc(
                user_id=USER_U,
                project_id=PROJECT_P1,
                due_date=window.today_start - _ONE_MS,
                completed=True,
            )
        )
        await repo.create(make_doc(user_id=USER_U, project_id=PROJECT_P2, completed=True))

        stats = await repo.compute_stats(user_id=USER_U, window=window)

        assert stats.overdue == 1
        assert stats.by_project == {PROJECT_P1: 3, PROJECT_P2: 1}
        assert stats.pending_by_project == {PROJECT_P1: 2}

    async def test_not_overdue_filter_keeps_todos_due_from_local_today_on(self, repo, make_doc):
        window = _ist_window()
        await repo.create(make_doc(user_id=USER_U, title="undated"))
        await repo.create(make_doc(user_id=USER_U, title="today", due_date=window.today_start))
        await repo.create(
            make_doc(user_id=USER_U, title="yesterday", due_date=window.today_start - _ONE_MS)
        )

        page = await repo.list_page(
            user_id=USER_U,
            params=_all_params(overdue=False, day_window=window),
            inbox_project_id=None,
        )

        assert sorted(t.title for t in page.items) == ["today", "undated"]

    async def test_completed_after_lists_todos_completed_from_that_instant(self, repo, make_doc):
        window = _ist_window()
        await repo.create(
            make_doc(user_id=USER_U, title="at", completed=True, completed_at=window.today_start)
        )
        await repo.create(
            make_doc(
                user_id=USER_U,
                title="before",
                completed=True,
                completed_at=window.today_start - _ONE_MS,
            )
        )

        page = await repo.list_page(
            user_id=USER_U,
            params=_all_params(completed=True, completed_after=window.today_start),
            inbox_project_id=None,
        )

        assert [t.title for t in page.items] == ["at"]

    async def test_next_due_is_the_soonest_open_todo_after_the_instant(self, repo, make_doc):
        after = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
        await repo.create(make_doc(user_id=USER_U, title="past", due_date=after))
        await repo.create(
            make_doc(user_id=USER_U, title="later", due_date=after + timedelta(days=2))
        )
        await repo.create(
            make_doc(user_id=USER_U, title="soonest", due_date=after + timedelta(hours=1))
        )
        await repo.create(
            make_doc(
                user_id=USER_U,
                title="done",
                due_date=after + timedelta(minutes=1),
                completed=True,
            )
        )
        await repo.create(
            make_doc(user_id=USER_OTHER, title="theirs", due_date=after + timedelta(minutes=1))
        )

        found = await repo.next_due(USER_U, after=after)

        assert found is not None and found.title == "soonest"
        assert await repo.next_due(USER_U, after=after + timedelta(days=3)) is None

    async def test_top_labels(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U, labels=["a", "b"]))
        await repo.create(make_doc(user_id=USER_U, labels=["a"]))
        labels = await repo.top_labels(user_id=USER_U, limit=10)
        assert labels[0].name == "a" and labels[0].count == 2

    # ---- tracked / system finders -----------------------------------------

    async def test_a_hidden_todo_shows_nowhere_but_still_runs(self, repo, make_doc):
        ref = ExternalRef(source=ExternalRefSource.DAY_REVIEW, id="own_day")
        tracked = {"user_id": USER_U, "labels": [GAIA_TRACKED_LABEL]}
        due = datetime.now(UTC) - timedelta(minutes=1)
        hidden = await repo.create(make_doc(**tracked, external_ref=ref, scheduled_at=due))
        seen = await repo.create(make_doc(**tracked))

        page = await repo.list_page(
            user_id=USER_U, params=TodoSearchParams(), inbox_project_id=None
        )
        stats = await repo.compute_stats(user_id=USER_U, window=_utc_window())
        heads = await repo.list_tracked_heads_since(USER_U, completed_since=due)

        assert [doc.id for doc in page.items] == [seen.id]
        assert (page.total, stats.total) == (1, 1)
        assert [label.count for label in stats.labels] == [1]
        assert [doc.id for doc in await repo.list_active_tracked(USER_U, limit=10)] == [seen.id]
        assert [head.id for head in heads] == [seen.id]
        found = await repo.find_open_by_external_ref(USER_U, ref)
        assert found is not None
        assert found.id == hidden.id
        assert await repo.count_for_user(USER_U) == 1
        swept = await repo.list_active_tracked_all_users(limit=200)
        assert hidden.id not in [doc.id for doc in swept]
        runs = await repo.find_due_tracked_all_users(now=datetime.now(UTC), max_retries=3, limit=10)
        assert hidden.id in [doc.id for doc in runs]

    async def test_list_active_tracked_only_open_tracked(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U, title="open", labels=[GAIA_TRACKED_LABEL]))
        await repo.create(
            make_doc(user_id=USER_U, title="done", labels=[GAIA_TRACKED_LABEL], completed=True)
        )
        await repo.create(make_doc(user_id=USER_U, title="plain"))
        active = await repo.list_active_tracked(USER_U, limit=10)
        assert [t.title for t in active] == ["open"]

    async def test_list_active_tracked_returns_the_freshest_up_to_the_limit(
        self, repo, make_doc, pg_engine
    ):
        now = datetime.now(UTC)
        # Inserted out of freshness order so an unsorted read would fail here.
        for title, age in (("stale", 3), ("fresh", 0), ("middle", 1)):
            todo = await repo.create(
                make_doc(user_id=USER_U, title=title, labels=[GAIA_TRACKED_LABEL])
            )
            await _set_columns(pg_engine, todo.id, activity_at=now - timedelta(hours=age))

        found = await repo.list_active_tracked(USER_U, limit=2)

        assert [t.title for t in found] == ["fresh", "middle"]

    async def test_list_active_tracked_is_generation_cached(self, repo, make_doc, pg_engine):
        """The active-tracked list is served from Redis until a write bumps the generation."""
        user = USER_U3
        await repo.create(make_doc(user_id=user, labels=[GAIA_TRACKED_LABEL], title="a"))
        assert [t.title for t in await repo.list_active_tracked(user, limit=10)] == ["a"]

        # Direct insert with no generation bump — the cached list must not see it.
        await _insert_todo_behind(pg_engine, user, "b", labels=[GAIA_TRACKED_LABEL])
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
        await repo.create(make_doc(user_id=USER_U, title="both", labels=[tracked, "a", "b"]))
        await repo.create(make_doc(user_id=USER_U, title="only a", labels=[tracked, "a"]))
        await repo.create(make_doc(user_id=USER_U, title="untracked", labels=["a", "b"]))
        await repo.create(
            make_doc(user_id=USER_U, title="done", labels=[tracked, "a", "b"], completed=True)
        )
        # Primes the cache for this generation: a filtered read must not be served from it.
        assert len(await repo.list_active_tracked(USER_U, limit=10)) == 2

        found = await repo.list_active_tracked(USER_U, limit=10, labels=["b", "a"])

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
            make_doc(user_id=USER_U, title="done", labels=tracked, external_ref=thread)
        )
        await repo.update(done.id, user_id=USER_U, update=TodoUpdate(completed=True))
        await repo.create(
            make_doc(user_id=USER_U, title="owner", labels=tracked, external_ref=thread)
        )
        await repo.create(
            make_doc(user_id=USER_U, title="other", labels=tracked, external_ref=other)
        )
        await repo.create(make_doc(user_id=USER_U, title="plain", labels=tracked))
        await repo.create(
            make_doc(user_id=USER_U2, title="theirs", labels=tracked, external_ref=thread)
        )

        found = await repo.list_active_tracked(USER_U, limit=10, external_ref=thread)

        assert [t.title for t in found] == ["owner"]

    async def test_find_latest_by_external_ref_is_the_users_newest_open_or_completed(
        self, repo, make_doc, pg_engine
    ):
        desk = todo_models.ExternalRef(source=todo_models.ExternalRefSource.INBOX_DESK, id="gmail")
        thread = todo_models.ExternalRef(
            source=todo_models.ExternalRefSource.GMAIL_THREAD, id="gmail"
        )
        now = datetime.now(UTC)
        # The oldest goes in first, so a read in insertion order would answer it.
        for title, owner, ref, age, completed in (
            ("first", USER_U, desk, 3, True),
            ("stopped", USER_U, desk, 1, True),
            ("theirs", USER_U2, desk, 0, False),
            ("thread", USER_U, thread, 0, False),
        ):
            todo = await repo.create(
                make_doc(user_id=owner, title=title, external_ref=ref, completed=completed)
            )
            await _set_columns(pg_engine, todo.id, created_at=now - timedelta(hours=age))

        latest = await repo.find_latest_by_external_ref(USER_U, desk)
        nothing = await repo.find_latest_by_external_ref(USER_U3, desk)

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
            ("open desk", USER_U, desk, False),
            ("their desk", USER_U2, desk, False),
            ("stopped desk", USER_U3, desk, True),
            ("thread", USER_U, thread, False),
            ("no ref", USER_U, None, False),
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
        desk = await repo.create(make_doc(user_id=USER_U, title="desk", labels=tracked))
        await repo.create(
            make_doc(user_id=USER_U, title="thread", labels=tracked, parent_todo_id=desk.id)
        )
        # A document written before sub-todos existed has no parent_todo_id field at all.
        await repo.create(make_doc(user_id=USER_U, title="legacy", labels=tracked))

        found = await repo.list_active_tracked(USER_U, limit=10, top_level=True)

        assert sorted(t.title for t in found) == ["desk", "legacy"]

    async def test_the_default_listing_keeps_sub_todos(self, repo, make_doc):
        tracked = [GAIA_TRACKED_LABEL]
        desk = await repo.create(make_doc(user_id=USER_U, title="desk", labels=tracked))
        await repo.create(
            make_doc(user_id=USER_U, title="thread", labels=tracked, parent_todo_id=desk.id)
        )

        found = await repo.list_active_tracked(USER_U, limit=10)

        assert sorted(t.title for t in found) == ["desk", "thread"]

    async def test_one_parents_open_sub_todos_are_listed(self, repo, make_doc):
        tracked = [GAIA_TRACKED_LABEL]
        desk = await repo.create(make_doc(user_id=USER_U, title="desk", labels=tracked))
        other = await repo.create(make_doc(user_id=USER_U, title="other", labels=tracked))
        await repo.create(
            make_doc(user_id=USER_U, title="open", labels=tracked, parent_todo_id=desk.id)
        )
        await repo.create(
            make_doc(
                user_id=USER_U, title="done", labels=tracked, parent_todo_id=desk.id, completed=True
            )
        )
        await repo.create(
            make_doc(user_id=USER_U, title="elsewhere", labels=tracked, parent_todo_id=other.id)
        )

        found = await repo.list_active_tracked(USER_U, limit=10, parent_todo_id=desk.id)

        assert [t.title for t in found] == ["open"]

    async def test_open_sub_todos_are_counted_per_parent_for_the_caller_only(self, repo, make_doc):
        tracked = [GAIA_TRACKED_LABEL]
        desk = await repo.create(make_doc(user_id=USER_U, title="desk", labels=tracked))
        lone = await repo.create(make_doc(user_id=USER_U, title="lone", labels=tracked))
        for i in range(3):
            await repo.create(make_doc(user_id=USER_U, title=f"t{i}", parent_todo_id=desk.id))
        await repo.create(
            make_doc(user_id=USER_U, title="done", parent_todo_id=desk.id, completed=True)
        )

        counts = await repo.count_open_sub_todos(USER_U, [desk.id, lone.id])

        assert counts == {desk.id: 3}

    async def test_find_sub_todos_returns_open_and_completed_of_every_given_parent(
        self, repo, make_doc
    ):
        a = await repo.create(make_doc(user_id=USER_U, title="a"))
        b = await repo.create(make_doc(user_id=USER_U, title="b"))
        await repo.create(make_doc(user_id=USER_U, title="a1", parent_todo_id=a.id))
        await repo.create(make_doc(user_id=USER_U, title="b1", parent_todo_id=b.id, completed=True))
        await repo.create(make_doc(user_id=USER_U, title="loose"))

        found = await repo.find_sub_todos(USER_U, [a.id, b.id])

        assert sorted(t.title for t in found) == ["a1", "b1"]

    async def test_list_page_filters_by_parent_across_projects(self, repo, make_doc):
        parent = await repo.create(make_doc(user_id=USER_U, title="parent"))
        await repo.create(
            make_doc(
                user_id=USER_U, title="in inbox", project_id=PROJECT_INBOX, parent_todo_id=parent.id
            )
        )
        await repo.create(
            make_doc(
                user_id=USER_U, title="elsewhere", project_id=PROJECT_P2, parent_todo_id=parent.id
            )
        )
        await repo.create(make_doc(user_id=USER_U, title="unrelated", project_id=PROJECT_INBOX))

        page = await repo.list_page(
            user_id=USER_U,
            params=_all_params(parent_todo_id=parent.id),
            inbox_project_id=PROJECT_INBOX,
        )

        assert sorted(t.title for t in page.items) == ["elsewhere", "in inbox"]

    async def test_vfs_partitions_by_tracked_label(self, repo, make_doc):
        cutoff = datetime.now(UTC) - timedelta(days=7)
        await repo.create(make_doc(user_id=USER_U, title="tracked", labels=[GAIA_TRACKED_LABEL]))
        await repo.create(make_doc(user_id=USER_U, title="user", labels=[]))
        gaia = await repo.list_tracked_heads_since(USER_U, completed_since=cutoff)
        users = await repo.list_active_user_todos_since(USER_U, completed_since=cutoff)
        assert [t.title for t in gaia] == ["tracked"]
        assert [t.title for t in users] == ["user"]

    async def test_all_users_tracked_finders_span_users(self, repo, make_doc):
        now = datetime.now(UTC)
        await repo.create(make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL]))
        await repo.create(
            make_doc(
                user_id=USER_U2,
                labels=[GAIA_TRACKED_LABEL],
                scheduled_at=now - timedelta(minutes=5),
                gaia_retry_count=0,
            )
        )
        everyone = await repo.list_active_tracked_all_users(limit=100)
        assert len(everyone) == 2
        due = await repo.find_due_tracked_all_users(now=now, max_retries=3, limit=100)
        assert len(due) == 1
        assert due[0].user_id == USER_U2

    async def test_due_todos_come_oldest_first_under_a_limit(self, repo, make_doc):
        now = datetime.now(UTC)
        for minutes in (5, 30, 20):
            await repo.create(
                make_doc(
                    user_id=USER_U2,
                    title=f"due {minutes}",
                    labels=[GAIA_TRACKED_LABEL],
                    scheduled_at=now - timedelta(minutes=minutes),
                )
            )

        due = await repo.find_due_tracked_all_users(now=now, max_retries=3, limit=2)

        assert [todo.title for todo in due] == ["due 30", "due 20"]

    async def test_a_limit_without_a_sort_is_refused(self, repo):
        with pytest.raises(ValueError, match="sort"):
            await repo._find(limit=1)

    async def test_a_paused_tracked_todo_is_never_due_and_is_found_by_its_reason(
        self, repo, make_doc
    ):
        now = datetime.now(UTC)
        created = await repo.create(
            make_doc(
                user_id=USER_U_PAUSED,
                labels=[GAIA_TRACKED_LABEL],
                scheduled_at=now - timedelta(minutes=5),
                gaia_retry_count=0,
            )
        )
        await repo.update(
            created.id,
            user_id=USER_U_PAUSED,
            update=TodoUpdate(pause_reason=DeactivationReason.SUBSCRIPTION_LAPSED),
        )

        due = await repo.find_due_tracked_all_users(now=now, max_retries=3, limit=100)
        assert created.id not in [t.id for t in due]
        paused = await repo.find_paused_for_reason(
            USER_U_PAUSED, DeactivationReason.SUBSCRIPTION_LAPSED
        )
        assert [t.id for t in paused] == [created.id]

    # ---- trigger-subscription finders --------------------------------------

    async def test_distinct_users_with_active_subscription_skips_paused_done_and_other_triggers(
        self, repo, make_doc
    ):
        soon = "calendar_event_starting_soon"
        await repo.create(
            make_doc(user_id=USER_U1, trigger_subscriptions=[_subscription(trigger_name=soon)])
        )
        await repo.create(
            make_doc(user_id=USER_U1, trigger_subscriptions=[_subscription(trigger_name=soon)])
        )
        await repo.create(
            make_doc(
                user_id=USER_U2,
                trigger_subscriptions=[
                    _subscription(trigger_name=soon, status=TriggerSubscriptionStatus.PAUSED)
                ],
            )
        )
        await repo.create(
            make_doc(
                user_id=USER_U3,
                completed=True,
                trigger_subscriptions=[_subscription(trigger_name=soon)],
            )
        )
        await repo.create(make_doc(user_id=USER_U4, trigger_subscriptions=[_subscription()]))

        assert await repo.distinct_users_with_active_subscription(soon) == [USER_U1]

    async def test_page_lacking_vectors_reads_todos_missing_a_todo_or_canvas_vector(
        self, repo, make_doc, pg_engine
    ):
        bare = await repo.create(make_doc(user_id=USER_U, title="bare"))
        embedded = await repo.create(make_doc(user_id=USER_U, title="embedded"))
        tracked = await repo.create(make_doc(user_id=USER_U, title="tracked", vfs_path="/t/1"))
        complete = await repo.create(make_doc(user_id=USER_U, title="complete", vfs_path="/t/2"))
        other_model = await repo.create(make_doc(user_id=USER_U, title="other model"))
        old_canvas = await repo.create(make_doc(user_id=USER_U, title="old", vfs_path="/t/3"))
        for todo in (embedded, tracked, complete, old_canvas):
            await _insert_vector(pg_engine, TodoEmbedding, todo.id, _MODEL)
        await _insert_vector(pg_engine, CanvasEmbedding, complete.id, _MODEL)
        await _insert_vector(pg_engine, CanvasEmbedding, old_canvas.id, "another-model")
        await _insert_vector(pg_engine, TodoEmbedding, other_model.id, "another-model")

        page = await repo.page_lacking_vectors(None, limit=10, user_id=None, model=_MODEL)

        assert sorted(t.id for t in page) == sorted(
            [bare.id, tracked.id, other_model.id, old_canvas.id]
        )

    async def test_page_lacking_vectors_pages_by_id_within_a_user(self, repo, make_doc):
        first, second = sorted(
            [
                await repo.create(make_doc(user_id=USER_U1, title="a")),
                await repo.create(make_doc(user_id=USER_U1, title="b")),
            ],
            key=lambda t: t.id,
        )
        await repo.create(make_doc(user_id=USER_U2, title="theirs"))

        page = await repo.page_lacking_vectors(None, limit=1, user_id=USER_U1, model=_MODEL)
        rest = await repo.page_lacking_vectors(first.id, limit=10, user_id=USER_U1, model=_MODEL)

        assert ([t.id for t in page], [t.id for t in rest]) == ([first.id], [second.id])

    async def test_tracked_heads_carry_the_index_fields_without_the_bodies(self, repo, make_doc):
        tracked = await repo.create(
            make_doc(user_id=USER_U1, title="t", labels=[GAIA_TRACKED_LABEL], canvas_content="c")
        )
        await repo.create(make_doc(user_id=USER_U1, title="plain"))
        await repo.create(make_doc(user_id=USER_U2, title="x", labels=[GAIA_TRACKED_LABEL]))

        (head,) = await repo.list_tracked_heads_since(USER_U1, completed_since=_LONG_AGO)

        assert (head.id, head.title, head.labels, head.references) == (
            tracked.id,
            "t",
            [GAIA_TRACKED_LABEL],
            [],
        )
        assert "canvas_content" not in head.model_dump()

    async def test_tracked_heads_keep_open_and_recently_completed_todos_only(self, repo, make_doc):
        since = datetime.now(UTC) - timedelta(days=30)
        tracked = [GAIA_TRACKED_LABEL]
        open_todo = await repo.create(make_doc(user_id=USER_U1, labels=tracked))
        recent = await repo.create(
            make_doc(
                user_id=USER_U1, labels=tracked, completed=True, completed_at=datetime.now(UTC)
            )
        )
        await repo.create(
            make_doc(
                user_id=USER_U1,
                labels=tracked,
                completed=True,
                completed_at=since - timedelta(days=1),
            )
        )

        heads = await repo.list_tracked_heads_since(USER_U1, completed_since=since)

        assert sorted(h.id for h in heads) == sorted([open_todo.id, recent.id])

    async def test_a_heads_updated_at_moves_on_every_write_even_a_repair(self, repo, make_doc):
        todo = await repo.create(make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL]))
        (first,) = await repo.list_tracked_heads_since(USER_U1, completed_since=_LONG_AGO)

        repaired = await repo.replace_note_fields(
            todo.id,
            USER_U1,
            update=TodoUpdate(canvas_content="repaired"),
            expected_updated_at=todo.updated_at,
            touch=False,
        )
        (second,) = await repo.list_tracked_heads_since(USER_U1, completed_since=_LONG_AGO)

        assert repaired is not None
        assert second.updated_at is not None and first.updated_at is not None
        assert second.updated_at > first.updated_at

    async def test_find_active_watches_by_instance_spans_users(self, repo, make_doc):
        shared = _subscription(
            trigger_name="slack_new_message",
            resolution=SubscriptionResolution.TRIGGER_ID,
            composio_trigger_ids=["ti_shared"],
        )
        a = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[shared]))
        b = await repo.create(make_doc(user_id=USER_U2, trigger_subscriptions=[shared]))
        await repo.create(
            make_doc(
                user_id=USER_U3,
                trigger_subscriptions=[
                    _subscription(
                        trigger_name="slack_new_message",
                        resolution=SubscriptionResolution.TRIGGER_ID,
                        composio_trigger_ids=["ti_other"],
                    )
                ],
            )
        )

        found = await repo.find_active_watches(
            "slack_new_message", user_id=None, composio_trigger_id="ti_shared"
        )

        assert {(w.todo_id, w.subscription.id) for w in found} == {
            (a.id, shared.id),
            (b.id, shared.id),
        }

    async def test_find_active_watches_by_instance_reaches_the_todos_account_level_watch(
        self, repo, make_doc
    ):
        poll = _subscription(
            trigger_name="gmail_poll_inbox",
            resolution=SubscriptionResolution.TRIGGER_ID,
            composio_trigger_ids=["ti_poll"],
        )
        account = _subscription()
        todo = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[poll, account]))

        found = await repo.find_active_watches(
            "gmail_new_message", user_id=None, composio_trigger_id="ti_poll"
        )

        assert found == [TodoWatch(todo.id, account)]

    async def test_find_active_watches_by_instance_ignores_a_paused_sibling(self, repo, make_doc):
        paused_poll = _subscription(
            trigger_name="gmail_poll_inbox",
            resolution=SubscriptionResolution.TRIGGER_ID,
            composio_trigger_ids=["ti_poll"],
            status=TriggerSubscriptionStatus.PAUSED,
        )
        await repo.create(
            make_doc(user_id=USER_U1, trigger_subscriptions=[paused_poll, _subscription()])
        )

        found = await repo.find_active_watches(
            "gmail_new_message", user_id=None, composio_trigger_id="ti_poll"
        )

        assert found == []

    async def test_find_active_watches_by_user_is_user_and_trigger_scoped(self, repo, make_doc):
        gmail, calendar = (
            _subscription(),
            _subscription(trigger_name="calendar_event_starting_soon"),
        )
        mine = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[gmail, calendar]))
        await repo.create(make_doc(user_id=USER_U2, trigger_subscriptions=[_subscription()]))

        found = await repo.find_active_watches(
            "gmail_new_message", user_id=USER_U1, composio_trigger_id=None
        )

        assert found == [TodoWatch(mine.id, gmail)]

    async def test_find_active_watches_skips_completed_and_paused(self, repo, make_doc):
        live = _subscription(
            resolution=SubscriptionResolution.TRIGGER_ID, composio_trigger_ids=["ti_1"]
        )
        paused = _subscription(
            resolution=SubscriptionResolution.TRIGGER_ID,
            composio_trigger_ids=["ti_1"],
            status=TriggerSubscriptionStatus.PAUSED,
        )
        kept = await repo.create(make_doc(user_id=USER_U, trigger_subscriptions=[live]))
        await repo.create(make_doc(user_id=USER_U, trigger_subscriptions=[live], completed=True))
        await repo.create(make_doc(user_id=USER_U, trigger_subscriptions=[paused]))

        found = await repo.find_active_watches(
            "gmail_new_message", user_id=USER_U, composio_trigger_id="ti_1"
        )

        assert found == [TodoWatch(kept.id, live)]

    async def test_a_watch_found_by_user_and_instance_is_returned_once(self, repo, make_doc):
        both = _subscription(
            resolution=SubscriptionResolution.TRIGGER_ID, composio_trigger_ids=["ti_1"]
        )
        todo = await repo.create(make_doc(user_id=USER_U, trigger_subscriptions=[both]))

        found = await repo.find_active_watches(
            "gmail_new_message", user_id=USER_U, composio_trigger_id="ti_1"
        )

        assert found == [TodoWatch(todo.id, both)]

    async def test_a_watch_carries_its_gate_with_the_skips_put_back(self, repo, make_doc):
        todo = await repo.create(
            make_doc(user_id=USER_U, trigger_subscriptions=[_subscription(gate=_DESK_GATE)])
        )

        (found,) = await repo.find_active_watches(
            "gmail_new_message", user_id=USER_U, composio_trigger_id=None
        )

        assert [found.subscription] == todo.trigger_subscriptions

    async def test_find_open_by_ids_spans_users_and_skips_completed(self, repo, make_doc):
        a = await repo.create(make_doc(user_id=USER_U1))
        b = await repo.create(make_doc(user_id=USER_U2))
        done = await repo.create(make_doc(user_id=USER_U1, completed=True))
        await repo.create(make_doc(user_id=USER_U1))

        found = await repo.find_open_by_ids([a.id, b.id, done.id])

        assert sorted(t.id for t in found) == sorted([a.id, b.id])
        assert await repo.find_open_by_ids([]) == []

    async def test_a_todo_watching_its_sandbox_run_is_stored_and_found_by_that_trigger(
        self, repo, make_doc
    ):
        run = _subscription(trigger_name=SANDBOX_RUN_TRIGGER, trigger_data={"run_id": "run-1"})
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[run]))

        found = await repo.find_active_by_user_and_trigger(USER_U1, SANDBOX_RUN_TRIGGER)

        assert [t.id for t in found] == [created.id]

    async def test_find_active_by_user_and_trigger_is_user_scoped(self, repo, make_doc):
        gmail = _subscription()
        await repo.create(make_doc(user_id=USER_U1, title="mine", trigger_subscriptions=[gmail]))
        await repo.create(make_doc(user_id=USER_U2, title="theirs", trigger_subscriptions=[gmail]))

        found = await repo.find_active_by_user_and_trigger(USER_U1, "gmail_new_message")

        assert [t.title for t in found] == ["mine"]

    async def test_find_active_by_user_and_trigger_filters_by_trigger_name(self, repo, make_doc):
        await repo.create(
            make_doc(user_id=USER_U, title="gmail", trigger_subscriptions=[_subscription()])
        )
        await repo.create(
            make_doc(
                user_id=USER_U,
                title="calendar",
                trigger_subscriptions=[_subscription(trigger_name="calendar_event_starting_soon")],
            )
        )

        found = await repo.find_active_by_user_and_trigger(USER_U, "gmail_new_message")

        assert [t.title for t in found] == ["gmail"]

    async def test_an_appended_subscription_is_findable(self, repo, make_doc):
        """Regression: a write that dropped default-valued nested subscription fields (including status) left dispatch finders matching nothing."""
        doc = await repo.create(make_doc(user_id=USER_U))
        subscription = _subscription()

        await repo.add_trigger_subscription(doc.id, user_id=USER_U, subscription=subscription)

        found = await repo.find_active_by_user_and_trigger(USER_U, "gmail_new_message")
        assert [t.id for t in found] == [doc.id]

        stored = await repo.get(doc.id, user_id=USER_U)
        written = stored.trigger_subscriptions[0]
        assert written.id == subscription.id
        assert written.status is TriggerSubscriptionStatus.ACTIVE
        assert written.created_at is not None

    async def test_an_appended_trigger_id_subscription_is_findable(self, repo, make_doc):
        doc = await repo.create(make_doc(user_id=USER_U))
        subscription = _subscription(
            resolution=SubscriptionResolution.TRIGGER_ID, composio_trigger_ids=["ti_upd"]
        )

        await repo.add_trigger_subscription(doc.id, user_id=USER_U, subscription=subscription)

        found = await repo.find_active_watches(
            "gmail_new_message", user_id=None, composio_trigger_id="ti_upd"
        )
        assert [w.todo_id for w in found] == [doc.id]

    async def test_a_gate_is_set_on_the_one_run_watch_it_names(self, repo, make_doc, pg_engine):
        desk_mail, other = (
            _subscription(gate=_DESK_GATE),
            _subscription(trigger_name="gmail_email_sent"),
        )
        doc = await repo.create(make_doc(user_id=USER_U, trigger_subscriptions=[desk_mail, other]))
        off = _DESK_GATE.model_copy(update={"enabled": False})

        written = await repo.set_subscription_gate(
            doc.id, user_id=USER_U, subscription_id=desk_mail.id, gate=off
        )

        assert written is not None
        assert [w.gate for w in written.trigger_subscriptions] == [off, None]
        (stored_gate,) = [
            row["gate"]
            for row in await _raw_rows(pg_engine, TodoTriggerSubscriptionRow, doc.id)
            if row["id"] == desk_mail.id
        ]
        assert stored_gate == {
            "kind": "system",
            "preset": "inbox_desk",
            "enabled": False,
        }

    async def test_a_gate_write_refreshes_the_cached_copy(self, repo, make_doc):
        watch = _subscription(gate=_DESK_GATE)
        doc = await repo.create(make_doc(user_id=USER_U, trigger_subscriptions=[watch]))
        await repo.get(doc.id, user_id=USER_U)  # warm the entity cache
        off = _DESK_GATE.model_copy(update={"enabled": False})

        await repo.set_subscription_gate(doc.id, user_id=USER_U, subscription_id=watch.id, gate=off)

        cached = await repo.get(doc.id, user_id=USER_U)
        assert cached is not None
        assert [w.gate for w in cached.trigger_subscriptions] == [off]

    @pytest.mark.parametrize(
        ("owner", "action"),
        [(USER_INTRUDER, SubscriptionAction.EXECUTE), (USER_U, SubscriptionAction.NOTIFY)],
        ids=["another_users_todo", "a_watch_that_starts_no_run"],
    )
    async def test_a_gate_write_it_may_not_make_writes_nothing(
        self, repo, make_doc, pg_engine, owner, action
    ):
        watch = _subscription(action=action)
        doc = await repo.create(make_doc(user_id=USER_U, trigger_subscriptions=[watch]))
        before = await _raw_todo_and_watches(pg_engine, doc.id)

        written = await repo.set_subscription_gate(
            doc.id, user_id=owner, subscription_id=watch.id, gate=_DESK_GATE
        )

        assert written is None
        assert await _raw_todo_and_watches(pg_engine, doc.id) == before

    async def test_count_trigger_references_counts_across_users(self, repo, make_doc):
        sub = _subscription(
            resolution=SubscriptionResolution.TRIGGER_ID, composio_trigger_ids=["ti_1"]
        )
        await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[sub]))
        await repo.create(make_doc(user_id=USER_U2, trigger_subscriptions=[sub]))

        assert await repo.count_trigger_references("ti_1") == 2
        assert await repo.count_trigger_references("ti_missing") == 0

    async def test_count_trigger_references_counts_paused_subscriptions(self, repo, make_doc):
        # A paused subscription resumes on reconnect, so its trigger must survive.
        paused = _subscription(
            resolution=SubscriptionResolution.TRIGGER_ID,
            composio_trigger_ids=["ti_1"],
            status=TriggerSubscriptionStatus.PAUSED,
        )
        await repo.create(make_doc(user_id=USER_U, trigger_subscriptions=[paused]))

        assert await repo.count_trigger_references("ti_1") == 1

    async def test_count_trigger_references_can_exclude_the_todo_being_deleted(
        self, repo, make_doc
    ):
        sub = _subscription(
            resolution=SubscriptionResolution.TRIGGER_ID, composio_trigger_ids=["ti_1"]
        )
        doc = await repo.create(make_doc(user_id=USER_U, trigger_subscriptions=[sub]))

        assert await repo.count_trigger_references("ti_1", excluding_todo_id=doc.id) == 0

    # ---- inbox desk state ---------------------------------------------------

    async def test_a_desks_progress_survives_a_rewrite_of_its_canvas(self, repo, make_doc):
        desk_ref = todo_models.ExternalRef(
            source=todo_models.ExternalRefSource.INBOX_DESK, id="gmail"
        )
        desk = await repo.create(make_doc(external_ref=desk_ref, canvas_content="# Inbox desk"))

        await repo.record_inbox_desk_progress(
            desk.id,
            user_id=USER_USER_1,
            processed_at={"acct_a": 1796182412},
            asked={InboxDeskAsk.TODOS: "2026-12-02"},
        )
        await repo.update(
            desk.id, user_id=USER_USER_1, update=TodoUpdate(canvas_content="# Rewrite")
        )
        stored = await repo.get(desk.id, user_id=USER_USER_1)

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
            desk.id, user_id=USER_USER_1, processed_at={"acct_a": 200, "acct_b": 50}, asked=first
        )

        stored = await repo.record_inbox_desk_progress(
            desk.id,
            user_id=USER_USER_1,
            processed_at={"acct_a": 100, "acct_b": 70},
            asked={InboxDeskAsk.TODOS: "2026-12-05"},
        )

        assert stored is not None and stored.inbox_desk is not None
        assert stored.inbox_desk.processed_at == {"acct_a": 200, "acct_b": 70}
        assert stored.inbox_desk.asked == first

    async def test_concurrent_desk_writes_each_land_as_rows(self, repo, make_doc, pg_engine):
        desk_ref = todo_models.ExternalRef(
            source=todo_models.ExternalRefSource.INBOX_DESK, id="gmail"
        )
        desk = await repo.create(make_doc(external_ref=desk_ref))

        await asyncio.gather(
            *(
                repo.record_inbox_desk_progress(
                    desk.id, user_id=USER_USER_1, processed_at={f"acct_{n}": n}, asked={}
                )
                for n in range(1, 6)
            ),
            repo.record_inbox_desk_progress(
                desk.id,
                user_id=USER_USER_1,
                processed_at={},
                asked={InboxDeskAsk.TODOS: "2026-12-02"},
            ),
        )

        async with pg_engine.connect() as connection:
            accounts = (
                await connection.execute(
                    text(
                        "SELECT account, processed_at FROM todo_inbox_desk_accounts"
                        " WHERE todo_id = :id ORDER BY account"
                    ),
                    {"id": desk.id},
                )
            ).all()
            asked = (
                await connection.execute(
                    text("SELECT question, asked_on::text FROM todo_inbox_desk_questions")
                )
            ).all()
        assert [tuple(row) for row in accounts] == [(f"acct_{n}", n) for n in range(1, 6)]
        assert [tuple(row) for row in asked] == [("todos", "2026-12-02")]

    async def test_a_desk_write_with_nothing_to_record_is_refused(self, repo, make_doc):
        with pytest.raises(ValueError) as refused:
            await repo.record_inbox_desk_progress(
                "desk-1", user_id=USER_USER_1, processed_at={}, asked={}
            )

        assert str(refused.value) == "record_inbox_desk_progress needs a cursor or an ask to record"

    async def test_only_an_inbox_desk_records_desk_progress(self, repo, make_doc):
        todo = await repo.create(make_doc())

        recorded = await repo.record_inbox_desk_progress(
            todo.id, user_id=USER_USER_1, processed_at={"acct_a": 1}, asked={}
        )

        assert recorded is None
        stored = await repo.get(todo.id, user_id=USER_USER_1)
        assert stored is not None and stored.inbox_desk is None

    # ---- bulk (base primitives) -------------------------------------------

    async def test_bulk_update_scopes_to_user(self, repo, make_doc):
        a = await repo.create(make_doc(user_id=USER_OWNER, title="a"))
        b = await repo.create(make_doc(user_id=USER_OWNER, title="b"))
        intruder = await repo.create(make_doc(user_id=USER_ATTACKER, title="c"))
        modified = await repo.bulk_update(
            USER_OWNER, [a.id, b.id, intruder.id], TodoUpdate(completed=True)
        )
        assert modified == 2  # attacker's doc untouched despite being in the id list
        assert (await repo.get_by_id(intruder.id)).completed is False

    async def test_bulk_delete_scopes_to_user(self, repo, make_doc):
        a = await repo.create(make_doc(user_id=USER_OWNER, title="a"))
        intruder = await repo.create(make_doc(user_id=USER_ATTACKER, title="c"))
        deleted = await repo.bulk_delete(USER_OWNER, [a.id, intruder.id])
        assert deleted == 1
        assert await repo.get_by_id(intruder.id) is not None
        assert await repo.get_by_id(a.id) is None

    # ---- array / positional / $unset via _apply_ops -----------------------

    async def test_add_labels_dedupes(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U, labels=["keep"]))
        updated = await repo.add_labels(created.id, user_id=USER_U, labels=["keep", "failed"])
        assert updated is not None
        assert sorted(updated.labels) == ["failed", "keep"]

    async def test_add_references_appends_without_duplicates_in_order(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U))
        first, second, third = [
            (await repo.create(make_doc(user_id=USER_U, title=name))).id
            for name in ("r1", "r2", "r3")
        ]
        await repo.add_references(created.id, user_id=USER_U, references=[first, second])
        updated = await repo.add_references(created.id, user_id=USER_U, references=[second, third])
        assert updated is not None and updated.references == [first, second, third]

    async def test_adding_references_moves_the_todos_activity(self, repo, make_doc, pg_engine):
        created = await repo.create(make_doc(user_id=USER_U))
        target = await repo.create(make_doc(user_id=USER_U, title="target"))
        idle_since = datetime(2026, 9, 1, tzinfo=UTC)
        await _set_columns(pg_engine, created.id, activity_at=idle_since)

        updated = await repo.add_references(created.id, user_id=USER_U, references=[target.id])

        assert updated is not None and updated.activity_at is not None
        assert updated.activity_at > idle_since

    async def test_a_refresh_of_a_todo_that_is_gone_names_it(self, repo):
        gone = new_object_id()

        with pytest.raises(RepositoryError, match=f"todo {gone} vanished mid-write"):
            await repo._refresh(gone)

    async def test_a_todo_created_with_references_reads_them_back_in_order(self, repo, make_doc):
        first = await repo.create(make_doc(user_id=USER_U, title="r1"))
        second = await repo.create(make_doc(user_id=USER_U, title="r2"))
        created = await repo.create(
            make_doc(user_id=USER_U, references=[second.id, first.id, second.id])
        )
        assert created.references == [second.id, first.id]

    async def test_references_read_back_in_position_order_not_storage_order(
        self, repo, make_doc, pg_engine
    ):
        first = await repo.create(make_doc(user_id=USER_U, title="r1"))
        second = await repo.create(make_doc(user_id=USER_U, title="r2"))
        created = await repo.create(make_doc(user_id=USER_U, references=[first.id, second.id]))
        # rewriting both rows stores the first reference before the second again, at swapped positions
        async with pg_engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE todo_references SET position = CASE WHEN position = 0 THEN 11 ELSE 10 END"
                    " WHERE todo_id = :t"
                ),
                {"t": created.id},
            )

        stored = await repo.get_by_id(created.id)

        assert stored is not None and stored.references == [second.id, first.id]

    async def test_an_update_replaces_the_references(self, repo, make_doc):
        first = await repo.create(make_doc(user_id=USER_U, title="r1"))
        second = await repo.create(make_doc(user_id=USER_U, title="r2"))
        created = await repo.create(make_doc(user_id=USER_U, references=[first.id]))
        updated = await repo.update(
            created.id, user_id=USER_U, update=TodoUpdate(references=[second.id])
        )
        assert updated is not None and updated.references == [second.id]

    async def test_deleting_a_referenced_todo_removes_it_from_references(self, repo, make_doc):
        gone = await repo.create(make_doc(user_id=USER_U, title="gone"))
        kept = await repo.create(make_doc(user_id=USER_U, title="kept"))
        created = await repo.create(make_doc(user_id=USER_U, references=[gone.id, kept.id]))
        await repo.bulk_delete(USER_U, [gone.id])
        reread = await repo.get_by_id(created.id)
        assert reread is not None and reread.references == [kept.id]

    async def test_a_reference_to_no_todo_is_refused(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U))
        with pytest.raises(RepositoryError, match="todo_references_referenced_todo_id_fkey"):
            await repo.add_references(created.id, user_id=USER_U, references=[new_object_id()])

    async def test_subtask_lifecycle(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U))
        sub = SubTask(id="s1", title="step")
        after_add = await repo.add_subtask(created.id, user_id=USER_U, subtask=sub)
        assert after_add is not None and after_add.subtasks[0].id == "s1"

        toggled = await repo.set_subtask_fields(
            created.id, user_id=USER_U, subtask_id="s1", completed=True
        )
        assert toggled is not None and toggled.subtasks[0].completed is True

        removed = await repo.remove_subtask(created.id, user_id=USER_U, subtask_id="s1")
        assert removed is not None and removed.subtasks == []

    async def test_clear_workflow_id(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1, workflow_id=WORKFLOW_ID))
        cleared = await repo.clear_workflow_id(created.id, user_id=USER_U1)
        assert cleared is not None and cleared.workflow_id is None

    async def test_apply_ops_is_user_scoped(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_OWNER, labels=["keep"]))
        assert await repo.add_labels(created.id, user_id=USER_ATTACKER, labels=["x"]) is None
        untouched = await repo.get_by_id(created.id)
        assert untouched is not None and untouched.labels == ["keep"]


class TestAppendTextField:
    """append_text_field is one atomic concatenation - concurrent appends can't clobber each other."""

    @pytest.mark.regression
    async def test_append_onto_missing_field(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1))

        updated = await repo.append_text_field(
            created.id, USER_U1, field="activity_content", suffix="\n- first"
        )

        assert updated is not None
        assert updated.activity_content == "- first"

    @pytest.mark.regression
    async def test_append_uses_newline_separator(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1, activity_content="- a"))

        updated = await repo.append_text_field(
            created.id, USER_U1, field="activity_content", suffix="\n- b"
        )

        assert updated is not None
        assert updated.activity_content == "- a\n- b"

    async def test_a_keyed_append_retried_after_a_lost_ack_lands_once(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1))

        for _ in range(2):
            updated = await repo.append_text_field(
                created.id, USER_U1, field="activity_content", suffix="\nrun r1: b", once="run r1:"
            )

        assert updated is not None
        assert updated.activity_content == "run r1: b"

    async def test_an_append_trims_only_leading_newlines(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1))

        updated = await repo.append_text_field(
            created.id, USER_U1, field="log_content", suffix="\n\nXmas list"
        )

        assert updated is not None
        assert updated.log_content == "Xmas list"

    async def test_an_append_stamps_updated_at_in_utc_whatever_the_host_zone(
        self, repo, make_doc, monkeypatch
    ):
        """Writers compare-and-set on updated_at, so an append must move it, in UTC."""
        created = await repo.create(make_doc(user_id=USER_U1))
        with _host_zone_ahead_of_utc(monkeypatch):
            updated = await repo.append_text_field(
                created.id, USER_U1, field="activity_content", suffix="\n- a"
            )

        assert updated is not None
        assert abs(updated.updated_at - datetime.now(UTC)) < timedelta(minutes=1)
        assert updated.updated_at > created.updated_at

    async def test_an_append_refreshes_the_cached_copy(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1, activity_content="- a"))
        await repo.get(created.id, user_id=USER_U1)  # warm the entity cache

        await repo.append_text_field(created.id, USER_U1, field="activity_content", suffix="\n- b")

        cached = await repo.get(created.id, user_id=USER_U1)
        assert cached is not None and cached.activity_content == "- a\n- b"

    async def test_append_missing_todo_returns_none(self, repo):
        assert (
            await repo.append_text_field("0" * 24, USER_U1, field="log_content", suffix="\n- x")
            is None
        )

    async def test_append_is_user_scoped(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_OWNER, activity_content="- a"))

        assert (
            await repo.append_text_field(
                created.id, USER_ATTACKER, field="activity_content", suffix="\n- b"
            )
            is None
        )
        untouched = await repo.get_by_id(created.id)
        assert untouched is not None and untouched.activity_content == "- a"


RACERS = 12


class TestConcurrentWrites:
    """Concurrent subtask, label and field writes lose nothing when they race."""

    async def test_racing_subtask_adds_all_land_in_distinct_positions(
        self, repo, make_doc, pg_engine
    ):
        created = await repo.create(make_doc(user_id=USER_U))

        await asyncio.gather(
            *(
                repo.add_subtask(
                    created.id, user_id=USER_U, subtask=SubTask(id=f"s{n}", title=f"step {n}")
                )
                for n in range(RACERS)
            )
        )

        stored = await repo.get_by_id(created.id)
        assert stored is not None
        assert sorted(s.id for s in stored.subtasks) == sorted(f"s{n}" for n in range(RACERS))
        async with pg_engine.connect() as connection:
            positions = await connection.scalars(
                select(TodoSubtaskRow.position).where(TodoSubtaskRow.todo_id == created.id)
            )
            assert sorted(positions) == list(range(RACERS))

    async def test_racing_label_adds_lose_no_label(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U, labels=["base"]))

        await asyncio.gather(
            *(
                repo.add_labels(created.id, user_id=USER_U, labels=[f"l{n}", "shared"])
                for n in range(RACERS)
            )
        )

        stored = await repo.get_by_id(created.id)
        assert stored is not None
        assert sorted(stored.labels) == sorted(
            ["base", "shared", *(f"l{n}" for n in range(RACERS))]
        )

    async def test_racing_note_appends_all_land(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1))

        await asyncio.gather(
            *(
                repo.append_text_field(
                    created.id, USER_U1, field="activity_content", suffix=f"\n- {n}"
                )
                for n in range(RACERS)
            )
        )

        stored = await repo.get_by_id(created.id)
        assert stored is not None and stored.activity_content is not None
        assert sorted(stored.activity_content.split("\n")) == sorted(
            f"- {n}" for n in range(RACERS)
        )

    async def test_a_completion_racing_an_edit_keeps_both(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U, title="draft", priority=Priority.LOW))

        await asyncio.gather(
            repo.update(created.id, user_id=USER_U, update=TodoUpdate(completed=True)),
            repo.update(created.id, user_id=USER_U, update=TodoUpdate(title="final")),
            repo.update(created.id, user_id=USER_U, update=TodoUpdate(priority=Priority.HIGH)),
        )

        stored = await repo.get_by_id(created.id)
        assert stored is not None
        assert (stored.completed, stored.title, stored.priority) == (True, "final", Priority.HIGH)


class TestReplaceNoteFields:
    """replace_note_fields is compare-and-set: a revision write only lands if nothing else won the race."""

    @pytest.mark.regression
    async def test_replace_with_matching_revision(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1, canvas_content="v1"))
        stored = await repo.get(created.id, user_id=USER_U1)
        assert stored is not None and stored.updated_at is not None

        updated = await repo.replace_note_fields(
            created.id,
            USER_U1,
            update=TodoUpdate(canvas_content="v2"),
            expected_updated_at=stored.updated_at,
        )

        assert updated is not None and updated.canvas_content == "v2"

    @pytest.mark.regression
    async def test_replace_with_stale_revision_returns_none(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1, canvas_content="v1"))

        assert (
            await repo.replace_note_fields(
                created.id,
                USER_U1,
                update=TodoUpdate(canvas_content="v2"),
                expected_updated_at=datetime(2020, 1, 1, tzinfo=UTC),
            )
            is None
        )
        untouched = await repo.get_by_id(created.id)
        assert untouched is not None and untouched.canvas_content == "v1"

    @pytest.mark.regression
    async def test_a_refused_write_leaves_no_stale_copy_cached(self, repo, make_doc, pg_engine):
        """A revision that moved behind the cache must not refuse every retry that re-reads it."""
        created = await repo.create(make_doc(user_id=USER_U1, canvas_content="v1"))
        stale = await repo.get(created.id, user_id=USER_U1)
        assert stale is not None and stale.updated_at is not None
        await _set_columns(
            pg_engine,
            created.id,
            canvas_content="v1b",
            updated_at=stale.updated_at + timedelta(seconds=1),
        )
        refused = await repo.replace_note_fields(
            created.id,
            USER_U1,
            update=TodoUpdate(canvas_content="v2"),
            expected_updated_at=stale.updated_at,
        )
        assert refused is None

        reread = await repo.get(created.id, user_id=USER_U1)
        assert reread is not None and reread.canvas_content == "v1b"
        retried = await repo.replace_note_fields(
            created.id,
            USER_U1,
            update=TodoUpdate(canvas_content="v2"),
            expected_updated_at=reread.updated_at,
        )
        assert retried is not None and retried.canvas_content == "v2"

    async def test_replace_without_revision_always_writes(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1, canvas_content="v1"))

        updated = await repo.replace_note_fields(
            created.id,
            USER_U1,
            update=TodoUpdate(canvas_content="v2"),
            expected_updated_at=None,
        )

        assert updated is not None and updated.canvas_content == "v2"

    @pytest.mark.regression
    async def test_untouched_replace_keeps_activity_at(self, repo, make_doc, pg_engine):
        """A canvas repair is not activity: dormancy and recency read activity_at."""
        created = await repo.create(make_doc(user_id=USER_U1, canvas_content="v1"))
        idle_since = datetime(2026, 9, 1, tzinfo=UTC)
        await _set_columns(pg_engine, created.id, updated_at=idle_since, activity_at=idle_since)

        updated = await repo.replace_note_fields(
            created.id,
            USER_U1,
            update=TodoUpdate(canvas_content="v2"),
            expected_updated_at=idle_since,
            touch=False,
        )

        assert updated is not None and updated.canvas_content == "v2"
        stored = await repo.get_by_id(created.id)
        assert stored is not None and stored.activity_at == idle_since
        assert stored.updated_at is not None and stored.updated_at > idle_since

    async def test_a_touching_replace_moves_activity_at(self, repo, make_doc, pg_engine):
        created = await repo.create(make_doc(user_id=USER_U1, canvas_content="v1"))
        idle_since = datetime(2026, 9, 1, tzinfo=UTC)
        await _set_columns(pg_engine, created.id, activity_at=idle_since)

        updated = await repo.replace_note_fields(
            created.id, USER_U1, update=TodoUpdate(canvas_content="v2"), expected_updated_at=None
        )

        assert updated is not None and updated.activity_at is not None
        assert updated.activity_at > idle_since

    async def test_untouched_replace_still_refuses_a_stale_revision(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1, canvas_content="v1"))

        assert (
            await repo.replace_note_fields(
                created.id,
                USER_U1,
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
        created = await repo.create(make_doc(user_id=USER_U1, scheduled_at=due))
        stored = await repo.get(created.id, user_id=USER_U1)
        assert stored is not None

        updated = await repo.update_if_scheduled_at(
            created.id,
            USER_U1,
            expected=stored.scheduled_at,
            update=TodoUpdate(scheduled_at=due + timedelta(days=1)),
        )

        assert updated is not None and updated.scheduled_at == due + timedelta(days=1)
        # Read back through the user's cache scope, which the earlier get populated.
        reread = await repo.get(created.id, user_id=USER_U1)
        assert reread is not None and reread.scheduled_at == due + timedelta(days=1)

    async def test_a_schedule_set_meanwhile_is_kept(self, repo, make_doc):
        due = datetime(2026, 9, 27, 9, 0, tzinfo=UTC)
        created = await repo.create(make_doc(user_id=USER_U1, scheduled_at=due))
        follow_up = due + timedelta(hours=3)
        await repo.update(created.id, user_id=USER_U1, update=TodoUpdate(scheduled_at=follow_up))

        assert (
            await repo.update_if_scheduled_at(
                created.id, USER_U1, expected=due, update=TodoUpdate(scheduled_at=None)
            )
            is None
        )
        kept = await repo.get(created.id, user_id=USER_U1)
        assert kept is not None and kept.scheduled_at == follow_up

    async def test_an_unscheduled_todo_matches_an_expected_none(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1))

        updated = await repo.update_if_scheduled_at(
            created.id, USER_U1, expected=None, update=TodoUpdate(gaia_retry_count=0)
        )

        assert updated is not None


class TestClaimSubscriptionFire:
    """The fire claim is one atomic $inc that never counts past max_fires or a deadline."""

    async def _claim(self, repo, todo_id: str, watch: TriggerSubscription, now: datetime):
        return await repo.claim_subscription_fire(
            todo_id, user_id=USER_U1, subscription_id=watch.id, max_fires=watch.max_fires, now=now
        )

    async def test_concurrent_fires_never_count_past_the_cap(self, repo, make_doc):
        watch = _subscription(max_fires=3)
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        now = datetime.now(UTC)

        counts = await asyncio.gather(
            *(self._claim(repo, created.id, watch, now) for _ in range(12))
        )

        assert sorted(c for c in counts if c is not None) == [1, 2, 3]
        assert counts.count(None) == 9
        stored = await repo.get(created.id, user_id=USER_U1)
        assert stored is not None
        assert stored.trigger_subscriptions[0].fire_count == 3

    async def test_an_uncapped_watch_counts_every_fire(self, repo, make_doc):
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        now = datetime.now(UTC)

        assert await self._claim(repo, created.id, watch, now) == 1
        assert await self._claim(repo, created.id, watch, now) == 2

    async def test_only_the_named_watch_is_counted(self, repo, make_doc):
        watch, other = _subscription(max_fires=2), _subscription(trigger_name="slack_new_message")
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch, other]))

        await self._claim(repo, created.id, watch, datetime.now(UTC))

        stored = await repo.get(created.id, user_id=USER_U1)
        assert stored is not None
        assert [w.fire_count for w in stored.trigger_subscriptions] == [1, 0]

    async def test_a_watch_past_its_deadline_cannot_be_claimed(self, repo, make_doc):
        deadline = datetime(2026, 12, 2, 18, tzinfo=UTC)
        watch = _subscription(expires_at=deadline)
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))

        assert await self._claim(repo, created.id, watch, deadline) is None
        assert await self._claim(repo, created.id, watch, deadline - _ONE_MS) == 1

    async def test_another_users_todo_cannot_be_claimed(self, repo, make_doc):
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U2, trigger_subscriptions=[watch]))

        assert await self._claim(repo, created.id, watch, datetime.now(UTC)) is None

    async def test_a_released_fire_can_be_claimed_again(self, repo, make_doc):
        watch = _subscription(max_fires=1)
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        now = datetime.now(UTC)
        await self._claim(repo, created.id, watch, now)

        released = await repo.release_subscription_fire(
            created.id, user_id=USER_U1, subscription_id=watch.id
        )

        assert released is True
        assert await self._claim(repo, created.id, watch, now) == 1

    async def test_an_uncounted_watch_has_nothing_to_release(self, repo, make_doc):
        watch = _subscription(max_fires=1)
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))

        released = await repo.release_subscription_fire(
            created.id, user_id=USER_U1, subscription_id=watch.id
        )

        assert released is False
        stored = await repo.get(created.id, user_id=USER_U1)
        assert stored is not None
        assert stored.trigger_subscriptions[0].fire_count == 0


class TestClaimSubscriptionRepeat:
    """The repeat claim is one claim row per subject that holds off its repeats for a while."""

    HOLD = timedelta(days=5)

    async def _claim(
        self, repo, todo_id: str, watch: TriggerSubscription, now: datetime, subject: str = "acct-a"
    ) -> bool:
        return await repo.claim_subscription_repeat(
            todo_id,
            user_id=USER_U1,
            subscription_id=watch.id,
            subject=subject,
            now=now,
            holds_off=self.HOLD,
        )

    async def test_concurrent_events_about_one_subject_claim_it_once(self, repo, make_doc):
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        now = datetime.now(UTC)

        claims = await asyncio.gather(
            *(self._claim(repo, created.id, watch, now) for _ in range(8))
        )

        assert claims.count(True) == 1

    async def test_a_repeat_is_held_off_until_the_hold_has_passed(self, repo, make_doc):
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        first = datetime(2026, 12, 1, 9, tzinfo=UTC)
        await self._claim(repo, created.id, watch, first)

        assert await self._claim(repo, created.id, watch, first + self.HOLD - _ONE_MS) is False
        assert await self._claim(repo, created.id, watch, first + self.HOLD) is True

    async def test_another_subject_is_not_held_off(self, repo, make_doc):
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        now = datetime.now(UTC)
        await self._claim(repo, created.id, watch, now)

        assert await self._claim(repo, created.id, watch, now, subject="acct-b") is True

    async def test_the_claim_is_kept_on_the_named_watch(self, repo, make_doc, pg_engine):
        watch, other = _subscription(), _subscription(trigger_name="slack_new_message")
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch, other]))
        now = datetime(2026, 12, 1, 9, tzinfo=UTC)

        await self._claim(repo, created.id, watch, now)

        assert await _repeat_claims(pg_engine, created.id) == [(watch.id, "acct-a", now)]

    async def test_another_users_todo_cannot_be_claimed(self, repo, make_doc, pg_engine):
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U2, trigger_subscriptions=[watch]))

        assert await self._claim(repo, created.id, watch, datetime.now(UTC)) is False
        assert await _repeat_claims(pg_engine, created.id) == []

    async def test_a_claim_that_can_no_longer_hold_anything_off_is_dropped(
        self, repo, make_doc, pg_engine
    ) -> None:
        """Otherwise the table grows one row per account the user ever connected, forever."""
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        first = datetime(2026, 12, 1, 9, tzinfo=UTC)
        await self._claim(repo, created.id, watch, first)

        later = first + self.HOLD
        await self._claim(repo, created.id, watch, later, subject="acct-b")

        assert await _repeat_claims(pg_engine, created.id) == [(watch.id, "acct-b", later)]

    async def test_pruning_one_watch_leaves_another_watchs_claims_alone(
        self, repo, make_doc, pg_engine
    ):
        """A claim past its hold on a different watch is that watch's to expire, not this one's."""
        watch, other = _subscription(), _subscription(trigger_name="slack_new_message")
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch, other]))
        first = datetime(2026, 12, 1, 9, tzinfo=UTC)
        await self._claim(repo, created.id, watch, first)
        await self._claim(repo, created.id, other, first)

        later = first + self.HOLD
        await self._claim(repo, created.id, watch, later, subject="acct-b")

        assert sorted(await _repeat_claims(pg_engine, created.id)) == sorted(
            [(watch.id, "acct-b", later), (other.id, "acct-a", first)]
        )

    async def test_a_held_repeat_does_not_touch_the_todo(self, repo, make_doc):
        """Pruning runs before the claim is refused, so it must not read as fresh activity."""
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        first = datetime(2026, 12, 1, 9, tzinfo=UTC)
        assert await self._claim(repo, created.id, watch, first) is True
        stored = await repo.get(created.id, user_id=USER_U1)
        assert stored is not None

        assert await self._claim(repo, created.id, watch, first + _ONE_MS) is False

        after = await repo.get(created.id, user_id=USER_U1)
        assert after is not None
        assert (after.updated_at, after.activity_at) == (stored.updated_at, stored.activity_at)

    async def test_pruning_leaves_another_todos_watch_of_the_same_id_alone(
        self, repo, make_doc, pg_engine
    ):
        watch = _subscription()
        mine = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        theirs = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        first = datetime(2026, 12, 1, 9, tzinfo=UTC)
        await self._claim(repo, theirs.id, watch, first)

        await self._claim(repo, mine.id, watch, first + self.HOLD)

        assert await _repeat_claims(pg_engine, theirs.id) == [(watch.id, "acct-a", first)]

    async def test_a_claim_stores_its_instant_whatever_the_session_zone(
        self, repo, make_doc, pg_engine
    ):
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        now = datetime(2026, 12, 1, 9, tzinfo=UTC)

        @unit_of_work
        async def claim_in_kolkata() -> bool:
            await current_unit().execute(text("SET LOCAL TIME ZONE 'Asia/Kolkata'"))
            return await self._claim(repo, created.id, watch, now)

        assert await claim_in_kolkata() is True
        assert await _repeat_claims(pg_engine, created.id) == [(watch.id, "acct-a", now)]

    async def test_a_claim_goes_with_its_watch(self, repo, make_doc, pg_engine):
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        await self._claim(repo, created.id, watch, datetime.now(UTC))

        await repo.remove_trigger_subscriptions(
            created.id, user_id=USER_U1, subscription_ids=[watch.id]
        )

        assert await _repeat_claims(pg_engine, created.id) == []


class TestReleaseSubscriptionRepeat:
    """Giving a repeat slot back only undoes the claim the event that took it actually made."""

    HOLD = timedelta(days=5)

    @staticmethod
    async def _claim(repo, todo_id: str, watch: TriggerSubscription, now: datetime) -> None:
        assert (
            await repo.claim_subscription_repeat(
                todo_id,
                user_id=USER_U1,
                subscription_id=watch.id,
                subject="acct-a",
                now=now,
                holds_off=TestReleaseSubscriptionRepeat.HOLD,
            )
            is True
        )

    async def _release(
        self, repo, todo_id: str, watch: TriggerSubscription, at: datetime, user_id: str = USER_U1
    ) -> bool:
        return await repo.release_subscription_repeat(
            todo_id, user_id=user_id, subscription_id=watch.id, subject="acct-a", claimed_at=at
        )

    async def test_the_event_that_took_the_slot_gives_it_back(self, repo, make_doc, pg_engine):
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        now = datetime(2026, 12, 1, 9, tzinfo=UTC)
        await self._claim(repo, created.id, watch, now)

        assert await self._release(repo, created.id, watch, now) is True
        assert await _repeat_claims(pg_engine, created.id) == []

    async def test_a_slot_a_newer_event_holds_is_not_given_back(self, repo, make_doc, pg_engine):
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        older = datetime(2026, 12, 1, 9, tzinfo=UTC)
        await self._claim(repo, created.id, watch, older)
        newer = older + self.HOLD
        await self._claim(repo, created.id, watch, newer)

        assert await self._release(repo, created.id, watch, older) is False
        assert await _repeat_claims(pg_engine, created.id) == [(watch.id, "acct-a", newer)]

    async def test_only_that_watchs_claim_on_that_subject_is_given_back(
        self, repo, make_doc, pg_engine
    ):
        watch, other = _subscription(), _subscription(trigger_name="slack_new_message")
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch, other]))
        now = datetime(2026, 12, 1, 9, tzinfo=UTC)
        await self._claim(repo, created.id, watch, now)
        await self._claim(repo, created.id, other, now)
        await repo.claim_subscription_repeat(
            created.id,
            user_id=USER_U1,
            subscription_id=watch.id,
            subject="acct-b",
            now=now,
            holds_off=self.HOLD,
        )

        assert await self._release(repo, created.id, watch, now) is True
        assert sorted(await _repeat_claims(pg_engine, created.id)) == sorted(
            [(watch.id, "acct-b", now), (other.id, "acct-a", now)]
        )

    async def test_another_user_cannot_give_the_slot_back(self, repo, make_doc, pg_engine):
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        now = datetime(2026, 12, 1, 9, tzinfo=UTC)
        await self._claim(repo, created.id, watch, now)

        assert await self._release(repo, created.id, watch, now, user_id=USER_U2) is False
        assert await _repeat_claims(pg_engine, created.id) == [(watch.id, "acct-a", now)]


class TestListWithExpiredSubscriptions:
    """The expiry safety net reads every user's open todos with a watch past its deadline."""

    async def test_it_finds_open_todos_past_a_deadline_across_users(self, repo, make_doc):
        cutoff = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
        past = _subscription(expires_at=cutoff - timedelta(minutes=1))
        due = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[past]))
        other_user = await repo.create(make_doc(user_id=USER_U2, trigger_subscriptions=[past]))
        await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[past], completed=True))
        await repo.create(
            make_doc(
                user_id=USER_U1,
                trigger_subscriptions=[_subscription(expires_at=cutoff + timedelta(minutes=1))],
            )
        )
        await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[_subscription()]))

        found = await repo.list_with_expired_subscriptions(before=cutoff, limit=10)

        assert {todo.id for todo in found} == {due.id, other_user.id}

    async def test_it_reads_no_more_than_its_limit(self, repo, make_doc):
        cutoff = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
        for _ in range(3):
            await repo.create(make_doc(trigger_subscriptions=[_subscription(expires_at=cutoff)]))

        assert len(await repo.list_with_expired_subscriptions(before=cutoff, limit=2)) == 2


class TestAddTriggerSubscription:
    """The watch append is one locked transaction that dedupes in Postgres, never a read-modify-write."""

    async def test_a_new_watch_joins_the_ones_already_there(self, repo, make_doc):
        first = _subscription(trigger_name="slack_new_message")
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[first]))
        second = _subscription()

        updated = await repo.add_trigger_subscription(
            created.id, user_id=USER_U1, subscription=second
        )

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [first.id, second.id]
        assert updated.updated_at > created.updated_at
        cached = await repo.get(created.id, user_id=USER_U1)
        assert cached is not None
        assert [sub.id for sub in cached.trigger_subscriptions] == [first.id, second.id]

    @pytest.mark.regression
    async def test_an_identical_active_watch_is_kept_and_nothing_is_appended(self, repo, make_doc):
        existing = _subscription(
            conditions=[_condition("thread_id", "t-1"), _condition("from", "a@b.c")],
            trigger_data={"window": "1h", "channel": "C1"},
        )
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[existing]))
        # The same watch, its conditions and trigger_data keys in another order.
        twin = _subscription(
            conditions=[_condition("from", "a@b.c"), _condition("thread_id", "t-1")],
            trigger_data={"channel": "C1", "window": "1h"},
        )

        updated = await repo.add_trigger_subscription(
            created.id, user_id=USER_U1, subscription=twin
        )

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [existing.id]
        assert updated.updated_at == created.updated_at

    async def test_a_twin_with_another_repeat_hold_is_another_watch(self, repo, make_doc):
        held = _subscription(repeat_cooldown=RepeatCooldown(key_fields=["from"], seconds=3600))
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[held]))
        unheld, same = _subscription(), _subscription(repeat_cooldown=held.repeat_cooldown)

        await repo.add_trigger_subscription(created.id, user_id=USER_U1, subscription=unheld)
        updated = await repo.add_trigger_subscription(
            created.id, user_id=USER_U1, subscription=same
        )

        assert updated is not None
        assert [(w.id, w.repeat_cooldown) for w in updated.trigger_subscriptions] == [
            (held.id, held.repeat_cooldown),
            (unheld.id, None),
        ]

    @pytest.mark.regression
    async def test_a_paused_twin_is_not_a_duplicate(self, repo, make_doc):
        """Regression: a re-added watch returned its paused twin, which cannot fire."""
        paused = _subscription(status=TriggerSubscriptionStatus.PAUSED)
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[paused]))
        live = _subscription()

        updated = await repo.add_trigger_subscription(
            created.id, user_id=USER_U1, subscription=live
        )

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [paused.id, live.id]

    async def test_a_paused_watch_is_appended_beside_its_active_twin(self, repo, make_doc):
        live = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[live]))
        paused = _subscription(status=TriggerSubscriptionStatus.PAUSED)

        updated = await repo.add_trigger_subscription(
            created.id, user_id=USER_U1, subscription=paused
        )

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [live.id, paused.id]

    async def test_an_append_stamps_updated_at_in_utc_whatever_the_host_zone(
        self, repo, make_doc, monkeypatch
    ):
        created = await repo.create(make_doc(user_id=USER_U1))
        with _host_zone_ahead_of_utc(monkeypatch):
            updated = await repo.add_trigger_subscription(
                created.id, user_id=USER_U1, subscription=_subscription()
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
            {"trigger_name": "gmail_email_sent"},
        ],
    )
    async def test_a_watch_with_other_settings_is_another_watch(self, repo, make_doc, different):
        existing = _subscription(
            account_id="acct_work",
            conditions=[_condition("thread_id", "t-1")],
            trigger_data={"window": "1h"},
        )
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[existing]))
        other = existing.model_copy(update={"id": "other", **different})

        updated = await repo.add_trigger_subscription(
            created.id, user_id=USER_U1, subscription=other
        )

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [existing.id, "other"]

    @pytest.mark.parametrize(
        "narrower",
        [
            {"account_id": "acct_home"},
            {"conditions": [_condition("thread_id", "t-1"), _condition("from", "a@b.c")]},
            {"repeat_cooldown": RepeatCooldown(key_fields=["from"], seconds=3600)},
        ],
    )
    async def test_a_watch_narrower_than_its_twin_is_another_watch(self, repo, make_doc, narrower):
        existing = _subscription(conditions=[_condition("thread_id", "t-1")])
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[existing]))
        other = existing.model_copy(update={"id": "other", **narrower})

        updated = await repo.add_trigger_subscription(
            created.id, user_id=USER_U1, subscription=other
        )

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [existing.id, "other"]

    async def test_a_twin_on_another_todo_is_not_a_duplicate(self, repo, make_doc):
        watch = _subscription()
        await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        created = await repo.create(make_doc(user_id=USER_U1))

        updated = await repo.add_trigger_subscription(
            created.id, user_id=USER_U1, subscription=watch
        )

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [watch.id]

    async def test_a_twin_that_ends_differently_is_the_same_watch(self, repo, make_doc):
        existing = _subscription(max_fires=1, expires_at=datetime(2030, 1, 1, 23, tzinfo=UTC))
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[existing]))
        retried = existing.model_copy(
            update={"id": "retry", "expires_at": datetime(2030, 1, 1, 23, 0, 4, tzinfo=UTC)}
        )

        updated = await repo.add_trigger_subscription(
            created.id, user_id=USER_U1, subscription=retried
        )

        assert updated is not None
        assert [sub.id for sub in updated.trigger_subscriptions] == [existing.id]

    async def test_a_value_shaped_like_a_field_path_is_stored_as_written(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1))
        watch = _subscription(
            conditions=[_condition("subject", "$title")], trigger_data={"tag": "$labels"}
        )

        updated = await repo.add_trigger_subscription(
            created.id, user_id=USER_U1, subscription=watch
        )

        assert updated is not None
        (stored,) = updated.trigger_subscriptions
        assert stored.conditions[0].value == "$title"
        assert stored.trigger_data == {"tag": "$labels"}

    async def test_the_append_is_scoped_to_the_todos_owner(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1))

        assert (
            await repo.add_trigger_subscription(
                created.id, user_id=USER_U2, subscription=_subscription()
            )
            is None
        )
        unchanged = await repo.get(created.id, user_id=USER_U1)
        assert unchanged is not None and unchanged.trigger_subscriptions == []


class TestRemoveTriggerSubscriptions:
    async def test_pulls_only_the_named_watch_and_returns_the_todo_before(self, repo, make_doc):
        kept, gone = _subscription(trigger_name="slack_new_message"), _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[kept, gone]))
        await repo.get(created.id, user_id=USER_U1)  # warm the entity cache

        before = await repo.remove_trigger_subscriptions(
            created.id, user_id=USER_U1, subscription_ids=[gone.id]
        )

        assert before is not None
        assert [sub.id for sub in before.trigger_subscriptions] == [kept.id, gone.id]
        after = await repo.get(created.id, user_id=USER_U1)
        assert after is not None
        assert [sub.id for sub in after.trigger_subscriptions] == [kept.id]

    async def test_a_watch_the_todo_does_not_hold_removes_nothing(self, repo, make_doc):
        kept = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[kept]))

        assert (
            await repo.remove_trigger_subscriptions(
                created.id, user_id=USER_U1, subscription_ids=["absent"]
            )
            is None
        )
        after = await repo.get(created.id, user_id=USER_U1)
        assert after is not None
        assert [sub.id for sub in after.trigger_subscriptions] == [kept.id]

    async def test_removing_the_last_paused_watch_unblocks_the_todo(self, repo, make_doc):
        paused = _subscription(status=TriggerSubscriptionStatus.PAUSED)
        created = await repo.create(
            make_doc(user_id=USER_U1, trigger_subscriptions=[paused], labels=[BLOCKING_LABEL])
        )

        await repo.remove_trigger_subscriptions(
            created.id, user_id=USER_U1, subscription_ids=[paused.id]
        )

        after = await repo.get(created.id, user_id=USER_U1)
        assert after is not None and BLOCKING_LABEL not in after.labels

    async def test_a_todo_with_another_paused_watch_stays_blocked(self, repo, make_doc):
        paused = [_subscription(status=TriggerSubscriptionStatus.PAUSED) for _ in range(2)]
        created = await repo.create(
            make_doc(user_id=USER_U1, trigger_subscriptions=paused, labels=[BLOCKING_LABEL])
        )

        await repo.remove_trigger_subscriptions(
            created.id, user_id=USER_U1, subscription_ids=[paused[0].id]
        )

        after = await repo.get(created.id, user_id=USER_U1)
        assert after is not None and BLOCKING_LABEL in after.labels


class TestClearTriggerSubscriptions:
    async def test_drops_every_watch_and_returns_what_it_dropped(self, repo, make_doc):
        watches = [_subscription(), _subscription(status=TriggerSubscriptionStatus.PAUSED)]
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=watches))
        await repo.get(created.id, user_id=USER_U1)  # warm the entity cache

        before = await repo.clear_trigger_subscriptions(created.id, user_id=USER_U1)

        assert before is not None
        assert [sub.id for sub in before.trigger_subscriptions] == [w.id for w in watches]
        after = await repo.get(created.id, user_id=USER_U1)
        assert after is not None and after.trigger_subscriptions == []

    async def test_clearing_watches_moves_the_todos_activity(self, repo, make_doc, pg_engine):
        created = await repo.create(
            make_doc(user_id=USER_U1, trigger_subscriptions=[_subscription()])
        )
        idle_since = datetime(2026, 9, 1, tzinfo=UTC)
        await _set_columns(pg_engine, created.id, activity_at=idle_since)

        await repo.clear_trigger_subscriptions(created.id, user_id=USER_U1)

        after = await repo.get(created.id, user_id=USER_U1)
        assert after is not None and after.activity_at is not None
        assert after.activity_at > idle_since

    async def test_a_todo_without_watches_has_nothing_to_clear(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1))

        assert await repo.clear_trigger_subscriptions(created.id, user_id=USER_U1) is None

    async def test_clearing_a_paused_watch_unblocks_the_todo(self, repo, make_doc):
        paused = _subscription(status=TriggerSubscriptionStatus.PAUSED)
        created = await repo.create(
            make_doc(user_id=USER_U1, trigger_subscriptions=[paused], labels=[BLOCKING_LABEL])
        )

        await repo.clear_trigger_subscriptions(created.id, user_id=USER_U1)

        after = await repo.get(created.id, user_id=USER_U1)
        assert after is not None and BLOCKING_LABEL not in after.labels


class TestCompletionAndPauseTimes:
    async def test_completing_stamps_the_time_and_reopening_clears_it(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1))
        assert (created.completed, created.completed_at) == (False, None)

        done = await repo.update(created.id, user_id=USER_U1, update=TodoUpdate(completed=True))
        again = await repo.update(created.id, user_id=USER_U1, update=TodoUpdate(completed=True))
        reopened = await repo.update(
            created.id, user_id=USER_U1, update=TodoUpdate(completed=False)
        )

        assert done.completed_at is not None
        # Completing a completed todo keeps the time it was first done.
        assert again.completed_at == done.completed_at
        assert (reopened.completed, reopened.completed_at) == (False, None)

    async def test_a_todo_created_done_is_stamped_and_one_bringing_its_time_keeps_it(
        self, repo, make_doc
    ):
        earlier = datetime(2026, 10, 14, 6, 0, tzinfo=UTC)

        stamped = await repo.create(make_doc(user_id=USER_U1, completed=True))
        dated = await repo.create(make_doc(user_id=USER_U1, completed=True, completed_at=earlier))

        assert stamped.completed_at is not None
        assert dated.completed_at == earlier

    @pytest.mark.parametrize(
        ("completed", "completed_at"),
        [(True, None), (False, datetime(2026, 10, 14, 6, 0, tzinfo=UTC))],
        ids=["done-without-its-time", "open-with-a-time"],
    )
    async def test_a_todo_whose_completion_and_time_disagree_is_refused(
        self, repo, make_doc, pg_engine, completed, completed_at
    ):
        created = await repo.create(make_doc(user_id=USER_U1))

        with pytest.raises(IntegrityError, match="completed_has_its_time"):
            await _set_columns(
                pg_engine, created.id, completed=completed, completed_at=completed_at
            )

    async def test_a_pause_stamps_when_and_a_resume_clears_it(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1))
        assert created.paused_at is None

        paused = await repo.update(
            created.id,
            user_id=USER_U1,
            update=TodoUpdate(pause_reason=DeactivationReason.USER_DORMANT),
        )
        moved = await repo.update(
            created.id,
            user_id=USER_U1,
            update=TodoUpdate(pause_reason=DeactivationReason.SUBSCRIPTION_LAPSED),
        )
        resumed = await repo.update(
            created.id, user_id=USER_U1, update=TodoUpdate(pause_reason=None)
        )

        assert paused.paused_at is not None
        # A second reason on a paused todo keeps when the pause began.
        assert moved.paused_at == paused.paused_at
        assert (resumed.pause_reason, resumed.paused_at) == (None, None)

    async def test_an_unpaused_todo_cannot_carry_a_pause_time(self, repo, make_doc, pg_engine):
        created = await repo.create(make_doc(user_id=USER_U1))

        with pytest.raises(IntegrityError, match="paused_at_only_while_paused"):
            await _set_columns(pg_engine, created.id, paused_at=datetime.now(UTC))

    async def test_completing_a_recurring_todo_ends_its_schedule(self, repo, make_doc):
        # Prod 2026-12-16: "Inbox desk" was completed and still showed a next run at 07:00.
        next_run = datetime.now(UTC) + timedelta(days=1)
        created = await repo.create(
            make_doc(
                user_id=USER_U1,
                recurrence="0 7 * * *",
                scheduled_at=next_run,
                waiting_on=WaitingOn.TIME,
            )
        )

        done = await repo.update(created.id, user_id=USER_U1, update=TodoUpdate(completed=True))

        assert (done.scheduled_at, done.waiting_on) == (None, None)
        assert done.recurrence == "0 7 * * *"

    async def test_a_todo_created_done_has_no_next_step(self, repo, make_doc):
        created = await repo.create(
            make_doc(
                user_id=USER_U1,
                completed=True,
                scheduled_at=datetime.now(UTC) + timedelta(hours=1),
                waiting_on=WaitingOn.EVENT,
            )
        )

        assert (created.scheduled_at, created.waiting_on) == (None, None)

    @pytest.mark.parametrize(
        "next_step",
        [
            {"scheduled_at": datetime(2026, 12, 17, 1, 30, tzinfo=UTC)},
            {"waiting_on": WaitingOn.TIME.value},
        ],
        ids=["scheduled", "waiting"],
    )
    async def test_a_completed_todo_with_a_next_step_is_refused(
        self, repo, make_doc, pg_engine, next_step
    ):
        created = await repo.create(make_doc(user_id=USER_U1, completed=True))

        with pytest.raises(IntegrityError, match="completed_has_no_next_step"):
            await _set_columns(pg_engine, created.id, **next_step)


class TestWatchLastEvent:
    async def _stamp(self, engine: AsyncEngine, subscription_id: str) -> object:
        async with engine.begin() as connection:
            return await connection.scalar(
                text("SELECT last_event_at FROM todo_trigger_subscriptions WHERE id = :id"),
                {"id": subscription_id},
            )

    async def test_a_matched_event_stamps_its_watch_alone_and_leaves_the_todo_untouched(
        self, repo, make_doc, pg_engine
    ):
        hit, spared = _subscription(), _subscription(trigger_name="slack_new_message")
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[hit, spared]))

        await repo.note_watch_event(created.id, hit.id)

        assert await self._stamp(pg_engine, hit.id) is not None
        assert await self._stamp(pg_engine, spared.id) is None
        after = await repo.get(created.id, user_id=USER_U1)
        assert (after.updated_at, after.activity_at) == (created.updated_at, created.activity_at)

    @pytest.mark.parametrize(
        ("age", "renewed"),
        [
            (TRIGGER_EVENT_STAMP_INTERVAL - timedelta(minutes=1), False),
            (TRIGGER_EVENT_STAMP_INTERVAL + timedelta(minutes=1), True),
        ],
        ids=["inside-the-interval", "past-the-interval"],
    )
    async def test_a_stamp_is_renewed_only_past_the_interval(
        self, repo, make_doc, pg_engine, age, renewed
    ):
        watch = _subscription()
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))
        async with pg_engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE todo_trigger_subscriptions SET last_event_at = now() - CAST(:age AS interval)"
                    " WHERE id = :id"
                ),
                {"age": age, "id": watch.id},
            )
        before = await self._stamp(pg_engine, watch.id)

        await repo.note_watch_event(created.id, watch.id)

        stamped = await self._stamp(pg_engine, watch.id)
        assert isinstance(stamped, datetime)
        assert isinstance(before, datetime)
        assert (stamped > before) is renewed


class TestPauseAndResumeTriggerSubscriptions:
    async def test_pausing_marks_only_the_named_watches_and_blocks_the_todo_once(
        self, repo, make_doc
    ):
        hit, spared = _subscription(), _subscription(trigger_name="slack_new_message")
        created = await repo.create(
            make_doc(user_id=USER_U1, labels=["keepme"], trigger_subscriptions=[hit, spared])
        )
        await repo.get(created.id, user_id=USER_U1)  # warm the entity cache

        for _ in range(2):
            paused = await repo.pause_trigger_subscriptions(
                created.id, user_id=USER_U1, subscription_ids={hit.id}
            )

        assert paused is not None
        assert {s.id: s.status for s in paused.trigger_subscriptions} == {
            hit.id: TriggerSubscriptionStatus.PAUSED,
            spared.id: TriggerSubscriptionStatus.ACTIVE,
        }
        assert paused.labels == ["keepme", BLOCKING_LABEL]
        cached = await repo.get(created.id, user_id=USER_U1)
        assert cached is not None and cached.labels == ["keepme", BLOCKING_LABEL]

    async def test_resuming_the_last_paused_watch_lifts_the_block(self, repo, make_doc):
        watch = _subscription(
            status=TriggerSubscriptionStatus.PAUSED, composio_trigger_ids=["ti_old"]
        )
        created = await repo.create(
            make_doc(
                user_id=USER_U1, labels=[BLOCKING_LABEL, "keepme"], trigger_subscriptions=[watch]
            )
        )

        resumed = await repo.resume_trigger_subscriptions(
            created.id, user_id=USER_U1, trigger_ids={watch.id: ["ti_new"]}
        )

        assert resumed is not None
        (stored,) = resumed.trigger_subscriptions
        assert stored.status is TriggerSubscriptionStatus.ACTIVE
        assert stored.composio_trigger_ids == ["ti_new"]
        assert resumed.labels == ["keepme"]
        cached = await repo.get(created.id, user_id=USER_U1)
        assert cached is not None and cached.labels == ["keepme"]

    async def test_a_watch_still_paused_keeps_the_block(self, repo, make_doc):
        work = _subscription(status=TriggerSubscriptionStatus.PAUSED, account_id="acct_work")
        home = _subscription(status=TriggerSubscriptionStatus.PAUSED, account_id="acct_home")
        created = await repo.create(
            make_doc(user_id=USER_U1, labels=[BLOCKING_LABEL], trigger_subscriptions=[work, home])
        )
        listing = {"user_id": USER_U1, "params": _all_params(), "inbox_project_id": None}
        await repo.list_page(**listing)  # warm the cached listing

        resumed = await repo.resume_trigger_subscriptions(
            created.id, user_id=USER_U1, trigger_ids={work.id: []}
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
                new_object_id(), user_id=USER_U1, trigger_ids={"absent": []}
            )
            is None
        )


class TestCrossDomainDeletes:
    """Finders/deletes used by the onboarding + dev-reset cross-domain callers."""

    async def test_delete_all_for_user_is_scoped(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U1, title="a"))
        await repo.create(make_doc(user_id=USER_U1, title="b"))
        await repo.create(make_doc(user_id=USER_U2, title="c"))
        assert await repo.delete_all_for_user(USER_U1) == 2
        assert await repo.delete_all_for_user(USER_U2) == 1

    async def test_onboarding_todos_list_and_delete(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U1, title="ob1", labels=["onboarding"]))
        await repo.create(make_doc(user_id=USER_U1, title="ob2", labels=["onboarding"]))
        await repo.create(make_doc(user_id=USER_U1, title="other", labels=["work"]))
        listed = await repo.list_onboarding_todos(USER_U1, limit=10)
        assert {t.title for t in listed} == {"ob1", "ob2"}
        assert await repo.delete_onboarding_todos(USER_U1) == 2
        assert await repo.list_onboarding_todos(USER_U1, limit=10) == []


class TestTrackedShortIdFinder:
    """find_tracked_by_short_id backs slug-shortid folder resolution."""

    async def test_matches_object_id_suffix_for_tracked_todos_only(self, repo, make_doc):
        tracked = await repo.create(make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL]))
        plain = await repo.create(make_doc(user_id=USER_U1, labels=[]))

        assert [
            t.id for t in await repo.find_tracked_by_short_id(USER_U1, short_id=tracked.id[-8:])
        ] == [tracked.id]
        assert await repo.find_tracked_by_short_id(USER_U1, short_id=plain.id[-8:]) == []

    async def test_is_user_scoped(self, repo, make_doc):
        mine = await repo.create(make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL]))

        assert await repo.find_tracked_by_short_id(USER_U2, short_id=mine.id[-8:]) == []

    async def test_regex_metacharacters_in_short_id_are_literal(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL]))

        assert await repo.find_tracked_by_short_id(USER_U1, short_id=".{8}") == []

    @pytest.mark.regression
    async def test_malformed_short_ids_match_nothing(self, repo, make_doc):
        tracked = await repo.create(make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL]))
        full = tracked.id[-8:]
        assert [t.id for t in await repo.find_tracked_by_short_id(USER_U1, short_id=full)] == [
            tracked.id
        ]
        for bad in ("", full[-4:], "zzzzzzzz", "ABCDEF12", f"{full}x"):
            assert await repo.find_tracked_by_short_id(USER_U1, short_id=bad) == []


class TestThreadExpiryScan:
    """page_open_mail_threads pages every open tracked mail thread in id order, past any first page."""

    async def test_pages_only_open_tracked_mail_threads_in_id_order(self, repo, make_doc):
        tracked = [GAIA_TRACKED_LABEL]

        def thread(n: int) -> todo_models.ExternalRef:
            return todo_models.ExternalRef(
                source=todo_models.ExternalRefSource.GMAIL_THREAD, id=f"thread-{n}"
            )

        opened = [
            await repo.create(make_doc(user_id=USER_U1, labels=tracked, external_ref=thread(n)))
            for n in (1, 2, 3)
        ]
        await repo.create(
            make_doc(user_id=USER_U1, labels=tracked, external_ref=thread(4), completed=True)
        )
        await repo.create(make_doc(user_id=USER_U1, labels=[], external_ref=thread(5)))
        await repo.create(make_doc(user_id=USER_U1, labels=tracked))
        ids = sorted(t.id for t in opened)

        first = await repo.page_open_mail_threads(limit=2)
        rest = await repo.page_open_mail_threads(limit=2, after_id=first[-1].id)

        assert [t.id for t in first] + [t.id for t in rest] == ids


class TestLegacyMigrationScan:
    """page_tracked_changed_since pages every written todo in _id order, so the sweep can't skip records."""

    @pytest.mark.regression
    async def test_pages_active_and_completed_in_id_order(self, repo, make_doc):
        first = await repo.create(make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL]))
        await repo.create(make_doc(user_id=USER_U1, labels=[]))
        last = await repo.create(
            make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL], completed=True)
        )

        tracked = sorted([first.id, last.id])

        page_one = await repo.page_tracked_changed_since(_LONG_AGO, limit=2)
        assert [t.id for t in page_one] == tracked
        page_two = await repo.page_tracked_changed_since(_LONG_AGO, limit=2, after_id=tracked[0])
        assert [t.id for t in page_two] == tracked[1:]
        assert await repo.page_tracked_changed_since(_LONG_AGO, limit=2, after_id=tracked[-1]) == []

    async def test_a_todo_written_before_since_is_left_out(self, repo, make_doc, pg_engine):
        recent = await repo.create(make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL]))
        old = await repo.create(make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL]))
        since = datetime.now(UTC) - timedelta(hours=6)
        await _set_columns(pg_engine, old.id, updated_at=since - timedelta(seconds=1))

        page = await repo.page_tracked_changed_since(since, limit=10)

        assert [t.id for t in page] == [recent.id]


class TestLinkWorkflow:
    """link_workflow is the only writer of workflow_id, and it never links a tracked todo."""

    async def test_links_a_classic_todo(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1, labels=[]))
        linked = await repo.link_workflow(created.id, user_id=USER_U1, workflow_id=WORKFLOW_ID)
        assert linked is not None and linked.workflow_id == WORKFLOW_ID

    async def test_refuses_a_tracked_todo_and_writes_nothing(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL]))
        assert (
            await repo.link_workflow(created.id, user_id=USER_U1, workflow_id=WORKFLOW_ID) is None
        )
        stored = await repo.get_by_id(created.id)
        assert stored is not None and stored.workflow_id is None

    async def test_is_user_scoped(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_OWNER, labels=[]))
        assert (
            await repo.link_workflow(created.id, user_id=USER_ATTACKER, workflow_id=WORKFLOW_ID)
            is None
        )

    async def test_a_link_is_visible_through_the_cached_read(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1, labels=[]))
        primed = await repo.get(created.id, user_id=USER_U1)
        assert primed is not None and primed.workflow_id is None

        await repo.link_workflow(created.id, user_id=USER_U1, workflow_id=WORKFLOW_ID)

        fresh = await repo.get(created.id, user_id=USER_U1)
        assert fresh is not None and fresh.workflow_id == WORKFLOW_ID


class TestOpenExternalRefIndex:
    """One open todo per (user, external object), enforced by ix_todos_user_id_external_ref_open."""

    @staticmethod
    def _thread(thread_id: str = "thread-1") -> todo_models.ExternalRef:
        return todo_models.ExternalRef(
            source=todo_models.ExternalRefSource.GMAIL_THREAD, id=thread_id
        )

    async def test_a_second_open_todo_for_the_same_thread_is_rejected(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U1, external_ref=self._thread()))
        with pytest.raises(AlreadyExistsError):
            await repo.create(make_doc(user_id=USER_U1, external_ref=self._thread()))

    async def test_completing_the_todo_frees_the_thread(self, repo, make_doc):
        first = await repo.create(make_doc(user_id=USER_U1, external_ref=self._thread()))
        await repo.update(first.id, user_id=USER_U1, update=TodoUpdate(completed=True))

        second = await repo.create(make_doc(user_id=USER_U1, external_ref=self._thread()))

        assert second.id != first.id
        assert second.external_ref == self._thread()

    async def test_todos_without_a_ref_never_collide(self, repo, make_doc):
        for i in range(3):
            await repo.create(make_doc(user_id=USER_U1, title=f"plain {i}"))
        assert await repo.count_for_user(USER_U1) == 3

    async def test_the_same_thread_is_independent_per_user_and_per_thread(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U1, external_ref=self._thread()))
        await repo.create(make_doc(user_id=USER_U2, external_ref=self._thread()))
        await repo.create(make_doc(user_id=USER_U1, external_ref=self._thread("thread-2")))
        assert await repo.count_for_user(USER_U1) == 2

    async def test_find_open_by_external_ref_returns_only_the_open_owner_todo(self, repo, make_doc):
        done = await repo.create(make_doc(user_id=USER_U1, external_ref=self._thread()))
        await repo.update(done.id, user_id=USER_U1, update=TodoUpdate(completed=True))
        open_todo = await repo.create(make_doc(user_id=USER_U1, external_ref=self._thread()))
        await repo.create(make_doc(user_id=USER_U1, external_ref=self._thread("thread-2")))

        found = await repo.find_open_by_external_ref(USER_U1, self._thread())

        assert found is not None and found.id == open_todo.id
        assert await repo.find_open_by_external_ref(USER_U2, self._thread()) is None
        assert await repo.find_open_by_external_ref(USER_U1, self._thread("thread-3")) is None


class TestBriefingReads:
    """The briefing's look-back (completed since) and open-todos reads."""

    async def test_lists_todos_completed_since_the_cutoff_newest_first(
        self, repo, make_doc, pg_engine
    ):
        since = datetime(2026, 10, 14, 6, 0, tzinfo=UTC)
        done = {
            "at_cutoff": since,
            "latest": since + timedelta(hours=2),
            "before": since - timedelta(seconds=1),
        }
        ids: dict[str, str] = {}
        for title, completed_at in done.items():
            todo = await repo.create(make_doc(user_id=USER_U_LOOKBACK, title=title, completed=True))
            await _set_columns(pg_engine, todo.id, completed_at=completed_at)
            ids[title] = todo.id
        await repo.create(make_doc(user_id=USER_U_LOOKBACK, title="open"))

        found = await repo.list_completed_since(USER_U_LOOKBACK, since=since)

        assert [t.id for t in found] == [ids["latest"], ids["at_cutoff"]]

    async def test_counts_the_users_activity_on_one_kind_of_outside_object_per_day(
        self, repo, make_doc, pg_engine
    ):
        user_id = USER_U_ACTIVITY
        day_starts = [
            datetime(2026, 10, 14, 6, 0, tzinfo=UTC) + timedelta(days=n) for n in range(4)
        ]
        since = day_starts[0]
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
                    completed=completed_at is not None,
                )
            )
            await _set_columns(pg_engine, todo.id, created_at=created_at, completed_at=completed_at)

        old = since - timedelta(days=3)
        await seed("opened", gmail, created_at=since)
        await seed("opened-later", gmail, created_at=since + timedelta(days=1, hours=2))
        await seed("closed", gmail, created_at=old, completed_at=since + timedelta(days=2))
        await seed("stale", gmail, created_at=old, completed_at=since - timedelta(seconds=1))
        await seed("after", gmail, created_at=day_starts[-1])
        await seed("other-kind", desk, created_at=since)
        await seed("theirs", gmail, created_at=since, user=USER_SOMEONE_ELSE)

        activity = await repo.count_external_ref_activity_by_day(
            user_id, gmail, day_starts=day_starts
        )

        assert (activity.taken, activity.closed) == ([1, 1, 0], [0, 0, 1])

    async def test_lists_the_users_own_open_todos_most_recently_active_first(
        self, repo, make_doc, pg_engine
    ):
        user_id = USER_U_OPEN
        older = await repo.create(make_doc(user_id=user_id, title="older"))
        newer = await repo.create(make_doc(user_id=user_id, title="newer"))
        await repo.create(make_doc(user_id=user_id, title="tracked", labels=[GAIA_TRACKED_LABEL]))
        await repo.create(make_doc(user_id=user_id, title="done", completed=True))
        await repo.create(make_doc(user_id=USER_SOMEONE_ELSE, title="theirs"))
        for hour, todo in enumerate([older, newer]):
            await _set_columns(
                pg_engine, todo.id, activity_at=datetime(2026, 10, 14, hour, tzinfo=UTC)
            )

        found = await repo.list_open_user_todos(user_id, limit=10)

        assert [t.id for t in found] == [newer.id, older.id]
        assert [t.id for t in await repo.list_open_user_todos(user_id, limit=1)] == [newer.id]


async def test_running_tracked_todos_are_the_users_open_unpaused_tracked_ones(repo, make_doc):
    running = await repo.create(make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL], title="run"))
    await repo.create(make_doc(user_id=USER_U1, title="untracked"))
    await repo.create(
        make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL], title="done", completed=True)
    )
    await repo.create(
        make_doc(
            user_id=USER_U1,
            labels=[GAIA_TRACKED_LABEL],
            title="paused",
            pause_reason=DeactivationReason.USER_DORMANT,
        )
    )
    await repo.create(make_doc(user_id=USER_U2, labels=[GAIA_TRACKED_LABEL], title="other"))

    found = await repo.find_running_tracked_for_user(USER_U1)

    assert [todo.id for todo in found] == [running.id]


async def _stored(repo: TodosRepository, todo_id: str) -> TodoDocument:
    found = await repo.get_by_id(todo_id)
    assert found is not None
    return found


class TestTheTodoAsRows:
    """What the port to child tables and column groups must keep: a todo reads back whole."""

    async def test_a_todo_with_every_composed_part_reads_back_exactly_as_created(
        self, repo, make_doc
    ):
        made = datetime(2026, 11, 1, tzinfo=UTC)
        subtasks = [
            SubTask(id="s2", title="second", created_at=made),
            SubTask(id="s1", title="first", completed=True, created_at=made),
        ]
        watches = [
            _subscription(
                created_at=made,
                conditions=[_condition("sender", "a@x.example")],
                trigger_data={"label": "INBOX"},
                gate=_DESK_GATE,
                max_fires=3,
                expires_at=made + timedelta(days=1),
            ),
            _subscription(
                trigger_name="gmail_email_sent",
                action=SubscriptionAction.NOTIFY,
                created_at=made + timedelta(seconds=1),
            ),
        ]
        desk = todo_models.InboxDeskState(
            processed_at={"acct": 1_700_000_000}, asked={InboxDeskAsk.TODOS: "2026-11-01"}
        )
        ref = todo_models.ExternalRef(
            source=todo_models.ExternalRefSource.INBOX_DESK, id="gmail", account="acct"
        )

        created = await repo.create(
            make_doc(
                user_id=USER_U,
                subtasks=subtasks,
                trigger_subscriptions=watches,
                inbox_desk=desk,
                external_ref=ref,
            )
        )

        assert created.subtasks == subtasks
        assert created.trigger_subscriptions == watches
        assert (created.inbox_desk, created.external_ref) == (desk, ref)
        assert created.activity_at == created.created_at
        assert await repo.get_by_id(created.id) == created

    async def test_a_plain_todo_has_no_desk_ref_subtasks_or_watches(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U))

        assert (created.inbox_desk, created.external_ref) == (None, None)
        assert (created.subtasks, created.trigger_subscriptions) == ([], [])

    async def test_an_update_that_sets_subtasks_replaces_them_in_the_given_order(
        self, repo, make_doc
    ):
        created = await repo.create(
            make_doc(user_id=USER_U, subtasks=[SubTask(id="old", title="old")])
        )
        replacement = [SubTask(id="b", title="b"), SubTask(id="a", title="a")]

        updated = await repo.update(
            created.id, user_id=USER_U, update=TodoUpdate(subtasks=replacement)
        )

        assert updated is not None
        assert [(s.id, s.title) for s in updated.subtasks] == [("b", "b"), ("a", "a")]
        assert await repo.get(created.id, user_id=USER_U) == updated
        refused = await repo.update(created.id, user_id=USER_OTHER, update=TodoUpdate(subtasks=[]))
        assert refused is None
        assert (await _stored(repo, created.id)).subtasks == updated.subtasks

    async def test_a_subtask_added_after_a_removal_goes_last(self, repo, make_doc):
        created = await repo.create(
            make_doc(
                user_id=USER_U,
                subtasks=[SubTask(id="a", title="a"), SubTask(id="b", title="b")],
            )
        )
        await repo.remove_subtask(created.id, user_id=USER_U, subtask_id="b")

        added = await repo.add_subtask(
            created.id, user_id=USER_U, subtask=SubTask(id="c", title="c")
        )

        assert added is not None and [s.id for s in added.subtasks] == ["a", "c"]

    async def test_a_subtask_write_on_another_users_todo_is_refused(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U))
        sub = SubTask(id="x", title="x")

        assert await repo.add_subtask(created.id, user_id=USER_OTHER, subtask=sub) is None
        assert (await _stored(repo, created.id)).subtasks == []

    async def test_a_page_past_the_last_still_reads_the_total(self, repo, make_doc):
        for i in range(3):
            await repo.create(make_doc(user_id=USER_U, title=f"t{i}"))

        page = await repo.list_page(
            user_id=USER_U, params=_all_params(page=5, per_page=2), inbox_project_id=None
        )

        assert (page.items, page.total) == ([], 3)

    async def test_pages_are_newest_first_and_split_by_per_page(self, repo, make_doc, pg_engine):
        base = datetime(2026, 11, 1, tzinfo=UTC)
        for i in range(3):
            todo = await repo.create(make_doc(user_id=USER_U, title=f"t{i}"))
            await _set_columns(pg_engine, todo.id, created_at=base + timedelta(hours=i))

        first = await repo.list_page(
            user_id=USER_U, params=_all_params(page=1, per_page=2), inbox_project_id=None
        )
        second = await repo.list_page(
            user_id=USER_U, params=_all_params(page=2, per_page=2), inbox_project_id=None
        )

        assert ([t.title for t in first.items], first.total) == (["t2", "t1"], 3)
        assert ([t.title for t in second.items], second.total) == (["t0"], 3)

    @pytest.mark.regression
    async def test_a_text_search_that_excludes_overdue_todos_still_searches(self, repo, make_doc):
        """Both filters shared one condition, so overdue=False silently dropped the search."""
        await repo.create(make_doc(user_id=USER_U, title="invoice for march"))
        await repo.create(make_doc(user_id=USER_U, title="groceries"))

        page = await repo.list_page(
            user_id=USER_U,
            params=_all_params(q="invoice", overdue=False, day_window=_utc_window()),
            inbox_project_id=None,
        )

        assert [t.title for t in page.items] == ["invoice for march"]

    async def test_stats_count_projects_priorities_overdue_and_labels_exactly(self, repo, make_doc):
        window = _utc_window()
        late = window.today_start - timedelta(days=1)
        await repo.create(make_doc(user_id=USER_U, project_id=PROJECT_P1, labels=["a", "b"]))
        await repo.create(
            make_doc(user_id=USER_U, project_id=PROJECT_P1, due_date=late, labels=["a"])
        )
        await repo.create(
            make_doc(user_id=USER_U, project_id=PROJECT_P2, completed=True, labels=["c"])
        )
        await repo.create(make_doc(user_id=USER_OTHER, labels=["a"]))

        stats = await repo.compute_stats(user_id=USER_U, window=window)

        assert stats == todo_models.TodoStats(
            total=3,
            completed=1,
            pending=2,
            overdue=1,
            by_priority={"none": 3},
            by_project={PROJECT_P1: 2, PROJECT_P2: 1},
            pending_by_project={PROJECT_P1: 2},
            completion_rate=33.33,
            labels=[TodoLabelCount(name="a", count=2), TodoLabelCount(name="b", count=1)],
        )

    async def test_a_user_with_no_todos_has_empty_stats(self, repo):
        stats = await repo.compute_stats(user_id=USER_U, window=_utc_window())

        assert stats == todo_models.TodoStats(labels=[])

    async def test_moving_a_projects_todos_moves_only_the_users_todos_in_it(self, repo, make_doc):
        moved = await repo.create(make_doc(user_id=USER_U, project_id=PROJECT_P1))
        stays = await repo.create(make_doc(user_id=USER_U, project_id=PROJECT_P2))
        theirs = await repo.create(make_doc(user_id=USER_OTHER))

        assert await repo.move_todos_to_project(USER_U, PROJECT_P1, PROJECT_INBOX) == 1

        assert (await _stored(repo, moved.id)).project_id == PROJECT_INBOX
        assert (await _stored(repo, stays.id)).project_id == PROJECT_P2
        assert (await _stored(repo, theirs.id)).project_id is None

    async def test_paused_watches_are_found_per_user_and_trigger(self, repo, make_doc):
        paused = _subscription(status=TriggerSubscriptionStatus.PAUSED)
        mine = await repo.create(make_doc(user_id=USER_U, trigger_subscriptions=[paused]))
        await repo.create(make_doc(user_id=USER_U, trigger_subscriptions=[_subscription()]))
        await repo.create(
            make_doc(
                user_id=USER_U,
                completed=True,
                trigger_subscriptions=[_subscription(status=TriggerSubscriptionStatus.PAUSED)],
            )
        )

        found = await repo.find_paused_by_user_and_trigger(USER_U, "gmail_new_message")

        assert [t.id for t in found] == [mine.id]
        assert await repo.find_paused_by_user_and_trigger(USER_U, "gmail_email_sent") == []

    async def test_a_write_moves_activity_at(self, repo, make_doc, pg_engine):
        created = await repo.create(make_doc(user_id=USER_U))
        idle_since = datetime(2026, 9, 1, tzinfo=UTC)
        await _set_columns(pg_engine, created.id, activity_at=idle_since)

        labelled = await repo.add_labels(created.id, user_id=USER_U, labels=["x"])

        assert labelled is not None and labelled.activity_at is not None
        assert labelled.activity_at > idle_since


async def _listed_titles(repo: TodosRepository, **params: object) -> list[str]:
    page = await repo.list_page(user_id=USER_U, params=_all_params(**params), inbox_project_id=None)
    return sorted(todo.title for todo in page.items)


class TestListFilterRules:
    async def test_text_search_reads_title_description_and_label_ignoring_case(
        self, repo, make_doc
    ):
        await repo.create(make_doc(user_id=USER_U, title="Buy Milk"))
        await repo.create(make_doc(user_id=USER_U, title="b", description="get MILK today"))
        await repo.create(make_doc(user_id=USER_U, title="c", labels=["milk"]))
        await repo.create(make_doc(user_id=USER_U, title="d", labels=["milkshake"]))

        assert await _listed_titles(repo, q="milk") == ["Buy Milk", "b", "c"]

    async def test_a_due_range_replaces_has_due_date_and_keeps_both_ends(self, repo, make_doc):
        start = datetime(2026, 11, 10, 9, 0, tzinfo=UTC)
        end = start + timedelta(days=2)
        for title, due in (
            ("before", start - _ONE_MS),
            ("at-start", start),
            ("inside", start + timedelta(days=1)),
            ("at-end", end),
            ("after", end + _ONE_MS),
            ("undated", None),
        ):
            await repo.create(make_doc(user_id=USER_U, title=title, due_date=due))

        in_range = ["at-end", "at-start", "inside"]
        assert await _listed_titles(repo, due_date_start=start, due_date_end=end) == in_range
        assert (
            await _listed_titles(repo, has_due_date=False, due_date_start=start, due_date_end=end)
            == in_range
        )
        assert await _listed_titles(repo, due_date_start=end) == ["after", "at-end"]
        assert await _listed_titles(repo, due_date_end=start) == ["at-start", "before"]

    async def test_has_due_date_alone_splits_dated_from_undated(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U, title="dated", due_date=datetime.now(UTC)))
        await repo.create(make_doc(user_id=USER_U, title="undated"))

        assert await _listed_titles(repo, has_due_date=True) == ["dated"]
        assert await _listed_titles(repo, has_due_date=False) == ["undated"]

    async def test_overdue_replaces_the_completed_filter_and_the_due_range(self, repo, make_doc):
        window = _utc_window()
        yesterday = window.today_start - timedelta(days=1)
        await repo.create(make_doc(user_id=USER_U, title="late", due_date=yesterday))
        await repo.create(
            make_doc(user_id=USER_U, title="late-done", completed=True, due_date=yesterday)
        )
        await repo.create(
            make_doc(user_id=USER_U, title="soon", due_date=window.today_start + timedelta(days=3))
        )
        soon_on = window.today_start + timedelta(days=2)

        assert await _listed_titles(repo, overdue=True, completed=True, day_window=window) == [
            "late"
        ]
        assert await _listed_titles(
            repo, overdue=True, due_date_start=soon_on, day_window=window
        ) == ["late"]
        assert await _listed_titles(repo, overdue=True, has_due_date=False, day_window=window) == [
            "late"
        ]

    async def test_not_overdue_with_a_due_date_keeps_only_the_dated_ones_from_today(
        self, repo, make_doc
    ):
        window = _utc_window()
        await repo.create(make_doc(user_id=USER_U, title="undated"))
        await repo.create(
            make_doc(user_id=USER_U, title="late", due_date=window.today_start - timedelta(days=1))
        )
        await repo.create(make_doc(user_id=USER_U, title="today", due_date=window.today_start))

        assert await _listed_titles(repo, overdue=False, has_due_date=True, day_window=window) == [
            "today"
        ]


_LONG_AGO = datetime(2026, 1, 1, tzinfo=UTC)
_DESK_REF = todo_models.ExternalRef(source=todo_models.ExternalRefSource.INBOX_DESK, id="gmail")


def _ids(todos: list[TodoDocument]) -> list[str]:
    return [todo.id for todo in todos]


class TestWhatACreateStores:
    async def test_an_update_that_leaves_references_out_keeps_them(self, repo, make_doc):
        target = await repo.create(make_doc(user_id=USER_U, title="target"))
        created = await repo.create(make_doc(user_id=USER_U, references=[target.id]))

        updated = await repo.update(created.id, user_id=USER_U, update=TodoUpdate(title="edited"))

        assert updated is not None and updated.references == [target.id]

    @pytest.mark.parametrize(
        "progress",
        [
            todo_models.InboxDeskState(processed_at={"acct_a": 7}),
            todo_models.InboxDeskState(asked={InboxDeskAsk.TODOS: "2026-12-02"}),
        ],
        ids=["cursors-only", "questions-only"],
    )
    async def test_desk_progress_on_either_side_alone_is_stored_and_read_back(
        self, repo, make_doc, progress
    ):
        created = await repo.create(make_doc(user_id=USER_U1, inbox_desk=progress))

        stored = await repo.get(created.id, user_id=USER_U1)

        assert stored is not None and stored.inbox_desk == progress

    async def test_a_given_activity_time_is_kept_and_a_missing_one_is_the_creation_time(
        self, repo, make_doc
    ):
        given = await repo.create(make_doc(user_id=USER_U1, activity_at=_LONG_AGO))
        missing = await repo.create(make_doc(user_id=USER_U1))

        assert given.activity_at == _LONG_AGO
        assert missing.activity_at == missing.created_at

    async def test_a_done_todo_without_its_time_is_stamped_and_a_paused_one_too(
        self, repo, make_doc
    ):
        done = make_doc(user_id=USER_U1).model_copy(update={"completed": True})
        paused = make_doc(user_id=USER_U1, pause_reason=DeactivationReason.USER_DORMANT)
        plain = make_doc(user_id=USER_U1)

        stored_done = await repo.create(done)
        stored_paused = await repo.create(paused)
        stored_plain = await repo.create(plain)

        assert stored_done.completed_at is not None
        assert stored_paused.paused_at is not None
        assert stored_plain.paused_at is None

    async def test_a_creation_time_chosen_by_the_caller_is_stored(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1, created_at=_LONG_AGO))

        assert created.created_at == _LONG_AGO


class TestScopedReads:
    async def test_a_projects_count_is_the_owners(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U, project_id=PROJECT_P1))

        assert await repo.count_in_project(USER_U, PROJECT_P1) == 1
        assert await repo.count_in_project(USER_OTHER, PROJECT_P1) == 0

    async def test_moving_a_projects_todos_moves_only_the_callers(self, repo, make_doc):
        mine = await repo.create(make_doc(user_id=USER_U, project_id=PROJECT_P1))

        assert await repo.move_todos_to_project(USER_OTHER, PROJECT_P1, PROJECT_P2) == 0
        assert await repo.move_todos_to_project(USER_U, PROJECT_P1, PROJECT_P2) == 1

        moved = await repo.get_by_id(mine.id)
        assert moved is not None and moved.project_id == PROJECT_P2

    async def test_top_labels_stop_at_the_limit_most_used_first(self, repo, make_doc):
        for labels in (["a", "b", "c"], ["a", "b"], ["a"]):
            await repo.create(make_doc(user_id=USER_U1, labels=labels))

        top = await repo.top_labels(user_id=USER_U1, limit=2)

        assert [(label.name, label.count) for label in top] == [("a", 3), ("b", 2)]

    async def test_the_inbox_count_leaves_out_completed_todos(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U, project_id=PROJECT_INBOX))
        await repo.create(make_doc(user_id=USER_U, project_id=PROJECT_INBOX, completed=True))

        counts = await repo.compute_counts(
            user_id=USER_U, inbox_project_id=PROJECT_INBOX, window=_utc_window()
        )

        assert (counts.inbox, counts.completed) == (1, 1)

    async def test_todos_made_at_one_instant_list_by_id_newest_first(self, repo, make_doc):
        made = datetime(2026, 11, 3, 8, 0, tzinfo=UTC)
        for _ in range(30):
            await repo.create(make_doc(user_id=USER_U, created_at=made))

        page = await repo.list_page(user_id=USER_U, params=_all_params(), inbox_project_id=None)

        assert _ids(page.items) == sorted(_ids(page.items), reverse=True)
        assert page.total == 30

    async def test_the_look_back_sets_hold_open_todos_and_those_done_from_the_cutoff(
        self, repo, make_doc
    ):
        since = datetime(2026, 10, 14, 6, 0, tzinfo=UTC)
        for labels in ([GAIA_TRACKED_LABEL], []):
            await repo.create(make_doc(user_id=USER_U1, title="open", labels=labels))
            await repo.create(
                make_doc(
                    user_id=USER_U1,
                    title="at",
                    labels=labels,
                    completed=True,
                    completed_at=since,
                )
            )
            await repo.create(
                make_doc(
                    user_id=USER_U1,
                    title="before",
                    labels=labels,
                    completed=True,
                    completed_at=since - _ONE_MS,
                )
            )

        tracked = await repo.list_tracked_heads_since(USER_U1, completed_since=since)
        classic = await repo.list_active_user_todos_since(USER_U1, completed_since=since)

        assert sorted(t.title for t in tracked) == ["at", "open"]
        assert sorted(t.title for t in classic) == ["at", "open"]

    async def test_the_open_ref_finder_skips_a_done_todo_and_the_latest_finder_takes_the_newest(
        self, repo, make_doc
    ):
        ref = todo_models.ExternalRef(source=todo_models.ExternalRefSource.GMAIL_THREAD, id="t-1")
        older = await repo.create(
            make_doc(user_id=USER_U1, completed=True, external_ref=ref, created_at=_LONG_AGO)
        )
        newer = await repo.create(
            make_doc(
                user_id=USER_U1,
                completed=True,
                external_ref=ref,
                created_at=_LONG_AGO + timedelta(days=1),
            )
        )
        assert await repo.find_open_by_external_ref(USER_U1, ref) is None

        latest = await repo.find_latest_by_external_ref(USER_U1, ref)
        open_one = await repo.create(make_doc(user_id=USER_U1, external_ref=ref))
        found = await repo.find_open_by_external_ref(USER_U1, ref)

        assert latest is not None and latest.id == newer.id != older.id
        assert found is not None and found.id == open_one.id


class TestSweepsAndGuards:
    async def test_the_tracked_sweep_takes_open_tracked_todos_least_recently_active_first(
        self, repo, make_doc
    ):
        stamps = [_LONG_AGO + timedelta(days=n) for n in (2, 0, 1)]
        made = [
            await repo.create(
                make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL], activity_at=at)
            )
            for at in stamps
        ]
        await repo.create(make_doc(user_id=USER_U2, activity_at=_LONG_AGO))
        await repo.create(
            make_doc(
                user_id=USER_U2, labels=[GAIA_TRACKED_LABEL], completed=True, activity_at=_LONG_AGO
            )
        )

        swept = await repo.list_active_tracked_all_users(limit=2)

        assert _ids(swept) == [made[1].id, made[2].id]

    async def test_the_legacy_scan_pages_by_id_with_its_limit(self, repo, make_doc):
        made = sorted(
            [
                (await repo.create(make_doc(user_id=USER_U1, labels=[GAIA_TRACKED_LABEL]))).id
                for _ in range(3)
            ]
        )
        await repo.create(make_doc(user_id=USER_U1))

        assert _ids(await repo.page_tracked_changed_since(_LONG_AGO, limit=2)) == made[:2]
        assert (
            _ids(await repo.page_tracked_changed_since(_LONG_AGO, limit=2, after_id=made[0]))
            == made[1:]
        )

    async def test_users_with_an_active_watch_are_those_whose_open_todo_holds_it(
        self, repo, make_doc
    ):
        await repo.create(
            make_doc(user_id=USER_U1, completed=True, trigger_subscriptions=[_subscription()])
        )
        await repo.create(make_doc(user_id=USER_U2))
        await repo.create(make_doc(user_id=USER_U3, trigger_subscriptions=[_subscription()]))

        users = await repo.distinct_users_with_active_subscription("gmail_new_message")

        assert users == [USER_U3]

    async def test_due_tracked_todos_are_those_scheduled_by_now_and_under_the_retry_budget(
        self, repo, make_doc
    ):
        now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
        tracked = [GAIA_TRACKED_LABEL]
        by_title = {}
        for title, scheduled, retries in (
            ("later", now + _ONE_MS, 0),
            ("on-time", now, 0),
            ("earlier", now - timedelta(hours=1), 1),
            ("spent", now - timedelta(hours=2), 3),
        ):
            by_title[title] = await repo.create(
                make_doc(
                    user_id=USER_U1,
                    title=title,
                    labels=tracked,
                    scheduled_at=scheduled,
                    gaia_retry_count=retries,
                )
            )

        due = await repo.find_due_tracked_all_users(now=now, max_retries=3, limit=10)
        first = await repo.find_due_tracked_all_users(now=now, max_retries=3, limit=1)

        assert [t.title for t in due] == ["earlier", "on-time"]
        assert [t.title for t in first] == ["earlier"]

    async def test_bulk_writes_on_no_ids_touch_nothing(self, repo, make_doc):
        assert await repo.bulk_update(USER_U1, [], TodoUpdate(title="x")) == 0
        assert await repo.bulk_delete(USER_U1, []) == 0

    async def test_deleting_onboarding_todos_leaves_other_users_alone(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U1, labels=[ONBOARDING_LABEL]))
        theirs = await repo.create(make_doc(user_id=USER_U2, labels=[ONBOARDING_LABEL]))

        assert await repo.delete_onboarding_todos(USER_U1) == 1

        assert await repo.get_by_id(theirs.id) is not None


class TestActivityAndScopeOfChildWrites:
    async def test_every_child_write_moves_the_todos_activity_time_on(
        self, repo, make_doc, pg_engine
    ):
        watch = _subscription()
        todo = await repo.create(
            make_doc(
                user_id=USER_U1,
                subtasks=[SubTask(id="s1", title="one")],
                trigger_subscriptions=[watch],
            )
        )
        desk = await repo.create(make_doc(user_id=USER_U1, external_ref=_DESK_REF))
        writes = {
            "add_subtask": (
                todo.id,
                lambda: repo.add_subtask(todo.id, user_id=USER_U1, subtask=SubTask(title="two")),
            ),
            "set_subtask_fields": (
                todo.id,
                lambda: repo.set_subtask_fields(
                    todo.id, user_id=USER_U1, subtask_id="s1", title="renamed"
                ),
            ),
            "remove_subtask": (
                todo.id,
                lambda: repo.remove_subtask(todo.id, user_id=USER_U1, subtask_id="s1"),
            ),
            "record_inbox_desk_progress": (
                desk.id,
                lambda: repo.record_inbox_desk_progress(
                    desk.id, user_id=USER_U1, processed_at={"acct": 1}, asked={}
                ),
            ),
            "claim_subscription_fire": (
                todo.id,
                lambda: repo.claim_subscription_fire(
                    todo.id,
                    user_id=USER_U1,
                    subscription_id=watch.id,
                    max_fires=None,
                    now=datetime.now(UTC),
                ),
            ),
            "resume_trigger_subscriptions": (
                todo.id,
                lambda: repo.resume_trigger_subscriptions(
                    todo.id, user_id=USER_U1, trigger_ids={watch.id: ["ti_resumed"]}
                ),
            ),
        }

        for name, (todo_id, write) in writes.items():
            await _set_columns(pg_engine, todo_id, activity_at=_LONG_AGO)
            await write()
            stored = await repo.get_by_id(todo_id)
            assert stored is not None and stored.activity_at is not None
            assert stored.activity_at > _LONG_AGO, name

    async def test_update_if_completed_writes_a_completed_todo(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1, title="before", completed=True))

        written = await repo.update_if_completed(
            created.id, USER_U1, update=TodoUpdate(title="after")
        )

        assert written is not None and written.title == "after"

    async def test_a_refused_compare_and_set_refreshes_the_cached_copy(
        self, repo, make_doc, pg_engine
    ):
        created = await repo.create(make_doc(user_id=USER_U1, title="before"))
        await repo.get(created.id, user_id=USER_U1)
        await _set_columns(pg_engine, created.id, title="changed behind the repository")

        refused = await repo.update_if_completed(
            created.id, USER_U1, update=TodoUpdate(title="never written")
        )

        cached = await repo.get(created.id, user_id=USER_U1)
        assert refused is None
        assert cached is not None and cached.title == "changed behind the repository"

    async def test_a_subtask_is_changed_or_removed_only_within_its_own_todo(self, repo, make_doc):
        mine = await repo.create(
            make_doc(
                user_id=USER_U1,
                subtasks=[SubTask(id="a1", title="a1"), SubTask(id="a2", title="a2")],
            )
        )
        theirs = await repo.create(
            make_doc(user_id=USER_U1, subtasks=[SubTask(id="b1", title="b1")])
        )

        await repo.set_subtask_fields(mine.id, user_id=USER_U1, subtask_id="b1", title="hijacked")
        await repo.remove_subtask(mine.id, user_id=USER_U1, subtask_id="b1")
        edited = await repo.set_subtask_fields(
            mine.id, user_id=USER_U1, subtask_id="a1", title="renamed", completed=True
        )
        assert await repo.remove_subtask(theirs.id, user_id=USER_U1, subtask_id="a2") is None
        kept = await repo.get(theirs.id, user_id=USER_U1)

        assert edited is not None
        assert [(s.id, s.title, s.completed) for s in edited.subtasks] == [
            ("a1", "renamed", True),
            ("a2", "a2", False),
        ]
        assert kept is not None
        assert [(s.id, s.title) for s in kept.subtasks] == [("b1", "b1")]

    async def test_a_subtask_change_is_activity_only_when_it_changed_one(
        self, repo, make_doc, pg_engine
    ):
        idle_since = datetime.now(UTC) - timedelta(days=9)
        todo = await repo.create(
            make_doc(
                user_id=USER_U1,
                subtasks=[SubTask(id="c1", title="c1"), SubTask(id="c2", title="c2")],
            )
        )
        await _set_columns(pg_engine, todo.id, activity_at=idle_since)

        missed = await repo.set_subtask_fields(
            todo.id, user_id=USER_U1, subtask_id="nope", title="renamed"
        )
        assert missed is not None and missed.activity_at == idle_since
        assert await repo.remove_subtask(todo.id, user_id=USER_U1, subtask_id="nope") is None
        missed = await repo.get(todo.id, user_id=USER_U1)
        assert missed is not None and missed.activity_at == idle_since

        edited = await repo.set_subtask_fields(
            todo.id, user_id=USER_U1, subtask_id="c1", completed=True
        )
        assert edited is not None and edited.activity_at > idle_since
        await _set_columns(pg_engine, todo.id, activity_at=idle_since)
        both = await asyncio.gather(
            *(repo.remove_subtask(todo.id, user_id=USER_U1, subtask_id="c2") for _ in range(2))
        )
        [removed] = [each for each in both if each is not None]
        assert removed.activity_at > idle_since

    async def test_a_watch_is_counted_released_and_stamped_only_through_its_own_todo(
        self, repo, make_doc, pg_engine
    ):
        mine, other = _subscription(), _subscription(trigger_name="slack_new_message")
        here = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[mine, other]))
        there_watch = _subscription()
        there = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[there_watch]))
        now = datetime.now(UTC)

        wrong = await repo.claim_subscription_fire(
            here.id, user_id=USER_U1, subscription_id=there_watch.id, max_fires=None, now=now
        )
        for watch in (mine, other):
            await repo.claim_subscription_fire(
                here.id, user_id=USER_U1, subscription_id=watch.id, max_fires=None, now=now
            )
        released = await repo.release_subscription_fire(
            here.id, user_id=USER_U1, subscription_id=mine.id
        )
        await repo.note_watch_event(here.id, there_watch.id)

        stored_here = await repo.get_by_id(here.id)
        stored_there = await repo.get_by_id(there.id)
        assert wrong is None and released is True
        assert stored_here is not None and stored_there is not None
        assert {w.id: w.fire_count for w in stored_here.trigger_subscriptions} == {
            mine.id: 0,
            other.id: 1,
        }
        assert stored_there.trigger_subscriptions[0].fire_count == 0
        async with pg_engine.begin() as connection:
            stamp = await connection.scalar(
                text("SELECT last_event_at FROM todo_trigger_subscriptions WHERE id = :id"),
                {"id": there_watch.id},
            )
        assert stamp is None

    async def test_resuming_one_todos_watches_leaves_another_todos_block_alone(
        self, repo, make_doc
    ):
        paused = _subscription(status=TriggerSubscriptionStatus.PAUSED)
        resumed_todo = await repo.create(
            make_doc(user_id=USER_U1, labels=[BLOCKING_LABEL], trigger_subscriptions=[paused])
        )
        bystander = await repo.create(make_doc(user_id=USER_U1, labels=[BLOCKING_LABEL]))

        await repo.resume_trigger_subscriptions(
            resumed_todo.id, user_id=USER_U1, trigger_ids={paused.id: []}
        )

        stored = await repo.get_by_id(bystander.id)
        assert stored is not None and stored.labels == [BLOCKING_LABEL]

    async def test_a_desk_ask_moves_to_an_earlier_day_but_never_a_later_one(self, repo, make_doc):
        desk = await repo.create(make_doc(user_id=USER_U1, external_ref=_DESK_REF))
        for day in ("2026-12-05", "2026-12-02", "2026-12-09"):
            stored = await repo.record_inbox_desk_progress(
                desk.id, user_id=USER_U1, processed_at={}, asked={InboxDeskAsk.TODOS: day}
            )

        assert stored is not None and stored.inbox_desk is not None
        assert stored.inbox_desk.asked == {InboxDeskAsk.TODOS: "2026-12-02"}


class TestRowsBehindTheDocument:
    async def test_top_labels_cut_at_the_limit_by_count_then_name(self, repo, make_doc):
        for labels in (["z", "y", "b", "h", "g"], ["z", "y", "a", "f", "e"], ["z", "d", "c"]):
            await repo.create(make_doc(user_id=USER_U2, labels=labels))

        cut = await repo.top_labels(user_id=USER_U2, limit=3)
        every = await repo.top_labels(user_id=USER_U2, limit=10)

        assert [(label.name, label.count) for label in cut] == [("z", 3), ("y", 2), ("a", 1)]
        assert [label.name for label in every] == ["z", "y", "a", "b", "c", "d", "e", "f", "g", "h"]

    async def test_stats_labels_stop_at_the_stats_limit(self, repo, make_doc):
        labels = [f"label-{n:03d}" for n in range(TODO_STATS_LABEL_LIMIT + 1)]
        await repo.create(make_doc(user_id=USER_U2, labels=labels))

        stats = await repo.compute_stats(user_id=USER_U2, window=_utc_window())

        assert len(stats.labels) == TODO_STATS_LABEL_LIMIT

    async def test_stats_count_only_the_users_own_projects(self, repo, make_doc):
        await repo.create(make_doc(user_id=USER_U, project_id=PROJECT_P1))

        stats = await repo.compute_stats(user_id=USER_OTHER, window=_utc_window())

        assert (stats.by_project, stats.pending_by_project) == ({}, {})

    async def test_a_subtasks_read_back_in_their_stored_position_order(
        self, repo, make_doc, pg_engine
    ):
        created = await repo.create(
            make_doc(
                user_id=USER_U1,
                subtasks=[SubTask(id="first", title="1"), SubTask(id="second", title="2")],
            )
        )
        async with pg_engine.begin() as connection:
            for shift in (
                "UPDATE todo_subtasks SET position = position + 10 WHERE todo_id = :id",
                "UPDATE todo_subtasks SET position = 11 - position WHERE todo_id = :id",
            ):
                await connection.execute(text(shift), {"id": created.id})

        stored = await repo.get_by_id(created.id)

        assert stored is not None
        assert [s.id for s in stored.subtasks] == ["second", "first"]

    async def test_references_are_numbered_after_the_todos_own_last_one(
        self, repo, make_doc, pg_engine
    ):
        targets = [
            (await repo.create(make_doc(user_id=USER_U, title=f"r{n}"))).id for n in range(3)
        ]
        mine = await repo.create(make_doc(user_id=USER_U, references=targets[:2]))
        other = await repo.create(make_doc(user_id=USER_U, references=targets[:1]))
        await repo.add_references(mine.id, user_id=USER_U, references=targets[2:])

        async with pg_engine.connect() as connection:
            positions = {
                todo_id: (
                    await connection.scalars(
                        text(
                            "SELECT position FROM todo_references WHERE todo_id = :id"
                            " ORDER BY position"
                        ),
                        {"id": todo_id},
                    )
                ).all()
                for todo_id in (mine.id, other.id)
            }

        assert positions == {mine.id: [0, 1, 2], other.id: [0]}

    async def test_a_compare_and_set_rewrites_the_subtasks_an_update_names(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1))

        updated = await repo.update_if_scheduled_at(
            created.id,
            USER_U1,
            expected=None,
            update=TodoUpdate(subtasks=[SubTask(id="only", title="only")]),
        )

        assert updated is not None and [s.id for s in updated.subtasks] == ["only"]

    async def test_an_update_that_leaves_subtasks_out_keeps_them(self, repo, make_doc):
        created = await repo.create(
            make_doc(user_id=USER_U1, subtasks=[SubTask(id="keep", title="keep")])
        )

        updated = await repo.update(created.id, user_id=USER_U1, update=TodoUpdate(title="x"))

        assert updated is not None and [s.id for s in updated.subtasks] == ["keep"]

    async def test_completing_with_a_time_keeps_that_time(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=USER_U1))
        earlier = datetime(2026, 10, 14, 6, 0, tzinfo=UTC)

        done = await repo.update(
            created.id,
            user_id=USER_U1,
            update=TodoUpdate(completed=True, completed_at=earlier),
        )

        assert done is not None and done.completed_at == earlier

    async def test_find_by_ids_leaves_out_the_users_other_todos(self, repo, make_doc):
        wanted = await repo.create(make_doc(user_id=USER_OWNER, title="wanted"))
        await repo.create(make_doc(user_id=USER_OWNER, title="not asked for"))

        found = await repo.find_by_ids(USER_OWNER, [wanted.id])

        assert _ids(found) == [wanted.id]

    async def test_sub_todos_are_found_only_for_their_owner(self, repo, make_doc):
        parent = await repo.create(make_doc(user_id=USER_U, title="parent"))
        child = await repo.create(make_doc(user_id=USER_U, parent_todo_id=parent.id))

        assert _ids(await repo.find_sub_todos(USER_U, [parent.id])) == [child.id]
        assert await repo.find_sub_todos(USER_OTHER, [parent.id]) == []

    async def test_clearing_a_workflow_link_touches_that_todo_alone(self, repo, make_doc):
        mine = await repo.create(make_doc(user_id=USER_U1, workflow_id=WORKFLOW_ID))
        spared = await repo.create(make_doc(user_id=USER_U1, workflow_id=WORKFLOW_ID))

        assert await repo.clear_workflow_id(mine.id, user_id=USER_U2) is None
        await repo.clear_workflow_id(mine.id, user_id=USER_U1)

        kept = await repo.get_by_id(spared.id)
        assert kept is not None and kept.workflow_id == WORKFLOW_ID

    async def test_a_watch_without_a_gate_is_stored_with_no_skips(self, repo, make_doc, pg_engine):
        watch = _subscription(gate=None)
        await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[watch]))

        async with pg_engine.connect() as connection:
            skipped = await connection.scalar(
                text("SELECT gate_skipped_count FROM todo_trigger_subscriptions WHERE id = :id"),
                {"id": watch.id},
            )

        assert skipped == 0

    async def test_a_watch_whose_conditions_only_cover_an_existing_one_is_a_new_watch(
        self, repo, make_doc
    ):
        wide = _subscription(
            conditions=[_condition("sender", "a@x.example"), _condition("to", "b")]
        )
        narrow = _subscription(conditions=[_condition("sender", "a@x.example")])
        created = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[wide]))

        updated = await repo.add_trigger_subscription(
            created.id, user_id=USER_U1, subscription=narrow
        )

        assert updated is not None and len(updated.trigger_subscriptions) == 2

    async def test_a_gate_skip_moves_the_todos_activity_time_on(self, repo, make_doc, pg_engine):
        gate = AuthoredGate(condition="the email needs me", author=GateAuthor.GAIA)
        watch = _subscription(gate=gate)
        created = await repo.create(
            make_doc(user_id=USER_U1, activity_at=_LONG_AGO, trigger_subscriptions=[watch])
        )

        await repo.remember_subscription_gate_skip(
            user_id=USER_U1, subscription_id=watch.id, skip=_skips(1)[0]
        )

        stored = await repo.get_by_id(created.id)
        assert stored is not None and stored.activity_at > _LONG_AGO

    async def test_watch_changes_name_their_own_todo(self, repo, make_doc):
        mine, theirs = _subscription(), _subscription()
        here = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[mine]))
        there = await repo.create(make_doc(user_id=USER_U1, trigger_subscriptions=[theirs]))

        await repo.pause_trigger_subscriptions(
            here.id, user_id=USER_U1, subscription_ids={theirs.id}
        )
        await repo.resume_trigger_subscriptions(
            here.id, user_id=USER_U1, trigger_ids={theirs.id: ["ti_x"]}
        )
        await repo.remove_trigger_subscriptions(
            here.id, user_id=USER_U1, subscription_ids={theirs.id}
        )

        stored = await repo.get_by_id(there.id)
        assert stored is not None
        (watch,) = stored.trigger_subscriptions
        assert (watch.status, watch.composio_trigger_ids) == (
            TriggerSubscriptionStatus.ACTIVE,
            [],
        )
