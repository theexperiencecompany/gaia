"""Unit tests for app.workers.tasks.maintenance_sweep_tasks.

The cron that keeps tracked todos honest: expired todos get a health-check
agent pass (archive/notify), overdue todos get an individual notification,
dormant todos get re-queued or bundled into a digest. The backoff escalation
(_register_notification) is the load-bearing part — a stuck todo must stop
nagging once the schedule is exhausted.
"""

from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
import re
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

from langchain_core.messages import AIMessage, HumanMessage
import pytest
import time_machine

from app.agents.llm.client import metered_config
from app.constants.chat import MAX_MESSAGE_LENGTH
from app.constants.notifications import NotificationKind
from app.constants.todos import (
    ACTION_NEEDED_LABEL,
    CANVAS_PROMPT_MAX_CHARS,
    NEEDS_REPLY_LABEL,
    THREAD_EXPIRED_SUMMARY,
    TodoActivityEvent,
    TodoCompleter,
)
from app.constants.user_activity import ActivityStatus
from app.models.notification.details_models import DormantTodosNotification, TodoNotification
from app.models.notification.notification_models import (
    NotificationSourceEnum,
    NotificationType,
    notification_id,
)
from app.models.tell_models import TodoAttention, TodoState
from app.models.todo_models import ExternalRef, ExternalRefSource, TodoDocument
from app.models.user_activity_models import UserActivityRow
from app.services.todos.thread_expiry import is_mail_thread
from app.services.todos.todo_notifications import todo_link
from app.workers.tasks import maintenance_sweep_tasks
from app.workers.tasks.maintenance_sweep_tasks import (
    DORMANT_DAYS,
    NOTIFICATION_BACKOFF_DAYS,
    NOTIFICATION_MUTE_DAYS,
    SECONDS_PER_DAY,
    STRIKE_TTL_DAYS,
    WAITING_LABEL_MAX_DAYS,
    _classify_tracked_todos,
    _close_quiet_threads,
    _expire_quiet_threads,
    _has_upcoming_schedule,
    _health_check_dormant,
    _health_check_expired,
    _health_check_verdict,
    _is_dormant,
    _normalize_recent_canvases,
    _notify_overdue,
    _register_notification,
    _send_user_dormant_digest,
    maintenance_sweep_tracked_todos,
)
from tests.factories import closed_when_completed, stable_object_id
from tests.helpers import last_await

MODULE = "app.workers.tasks.maintenance_sweep_tasks"
_EXPIRY = "app.services.todos.thread_expiry"

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


def _doc(**overrides) -> TodoDocument:
    fields: dict = {
        "id": "d7071d09ca908f903e13d1b4",
        "user_id": "user-1",
        "title": "Follow up with the client",
        "labels": [],
        "activity_at": NOW - timedelta(days=10),
    }
    fields.update(overrides)
    fields["id"] = stable_object_id(fields["id"])
    return TodoDocument(**closed_when_completed(fields))


def _pool(**overrides) -> MagicMock:
    pool = MagicMock()
    pool.exists = AsyncMock(return_value=0)
    pool.set = AsyncMock(return_value=True)
    pool.get = AsyncMock(return_value=None)
    for key, value in overrides.items():
        setattr(pool, key, value)
    return pool


def _sweep_patches(**overrides) -> tuple[MagicMock, dict[str, AsyncMock], list]:
    """Build the patches an end-to-end sweep needs, with overridable return values.

    Returns (pool, mocks, patches) where mocks keys name each seam.
    """
    defaults = {
        "list": [_doc()],
        "migration": [],
        "canvas": "",
        "health": "NEEDS_ATTENTION: nothing to do",
        "children": [],
    }
    defaults.update(overrides)
    # The thread-expiry scan reads only open mail threads, one page unless a test pages it.
    listed = defaults["list"]
    assert isinstance(listed, list)
    pages = defaults.get("thread_pages") or [[t for t in listed if is_mail_thread(t)]]
    assert isinstance(pages, list)
    pool = _pool()
    mocks: dict[str, AsyncMock] = {
        "list": AsyncMock(return_value=defaults["list"]),
        "migration_finder": AsyncMock(return_value=defaults["migration"]),
        "get_pool": AsyncMock(return_value=pool),
        "canvas": AsyncMock(return_value=defaults["canvas"]),
        "health": AsyncMock(return_value=defaults["health"]),
        "archive": AsyncMock(),
        "schedule": AsyncMock(),
        "store_schedule": AsyncMock(),
        "activity": AsyncMock(),
        "add_labels": AsyncMock(),
        "notify": AsyncMock(),
        "migrate": AsyncMock(return_value=False),
        "threads": AsyncMock(side_effect=pages),
        "children": AsyncMock(return_value=defaults["children"]),
    }
    patches = [
        patch(f"{MODULE}.todo_repository.page_open_mail_threads", mocks["threads"]),
        patch(f"{_EXPIRY}.todo_repository.find_sub_todos", mocks["children"]),
        patch(f"{MODULE}.todo_repository.list_active_tracked_all_users", mocks["list"]),
        patch(
            f"{MODULE}.todo_repository.page_tracked_changed_since",
            mocks["migration_finder"],
            create=True,
        ),
        patch(f"{MODULE}.RedisPoolManager.get_pool", mocks["get_pool"]),
        patch(f"{MODULE}._read_canvas", mocks["canvas"]),
        patch(f"{MODULE}._health_check_verdict", mocks["health"]),
        patch(f"{MODULE}.tracked_todo_service.archive_tracked_todo", mocks["archive"]),
        patch(f"{MODULE}.schedule_execution", mocks["schedule"]),
        patch(f"{MODULE}.todo_repository.update", mocks["store_schedule"]),
        patch(f"{MODULE}.record_todo_activity", mocks["activity"]),
        patch(f"{MODULE}.todo_repository.add_labels", mocks["add_labels"]),
        patch(f"{MODULE}.tell_user", mocks["notify"]),
        patch(f"{MODULE}.tracked_todo_service.normalize_stored_canvas", mocks["migrate"]),
    ]
    return pool, mocks, patches


@contextmanager
def _sweep(**overrides) -> Generator[tuple[MagicMock, dict[str, AsyncMock]]]:
    """Run an end-to-end sweep with every seam mocked; yields (pool, mocks)."""
    pool, mocks, patches = _sweep_patches(**overrides)
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        yield pool, mocks


# ---------------------------------------------------------------------------
# _has_upcoming_schedule / _is_dormant — pure classification logic
# ---------------------------------------------------------------------------


class TestHasUpcomingSchedule:
    def test_future_scheduled_at_counts(self):
        assert _has_upcoming_schedule(_doc(scheduled_at=NOW + timedelta(hours=2)), NOW) is True

    def test_recent_recurring_execution_counts(self):
        assert (
            _has_upcoming_schedule(
                _doc(scheduled_at=NOW - timedelta(days=1), recurrence="daily"), NOW
            )
            is True
        )

    def test_stale_recurring_execution_is_orphaned(self):
        assert (
            _has_upcoming_schedule(
                _doc(scheduled_at=NOW - timedelta(days=5), recurrence="daily"), NOW
            )
            is False
        )

    def test_recurrence_without_schedule_is_orphaned(self):
        assert _has_upcoming_schedule(_doc(recurrence="daily"), NOW) is False

    def test_plain_todo_without_schedule(self):
        assert _has_upcoming_schedule(_doc(), NOW) is False


class TestIsDormant:
    def test_idle_past_threshold_without_schedule_is_dormant(self):
        assert _is_dormant(_doc(activity_at=NOW - timedelta(days=10)), NOW) is True

    def test_recently_updated_is_not_dormant(self):
        assert _is_dormant(_doc(activity_at=NOW - timedelta(days=2)), NOW) is False

    def test_idle_at_exactly_the_threshold_is_not_dormant(self):
        assert _is_dormant(_doc(activity_at=NOW - timedelta(days=DORMANT_DAYS)), NOW) is False

    def test_upcoming_schedule_rescues_an_idle_todo(self):
        doc = _doc(
            activity_at=NOW - timedelta(days=10),
            scheduled_at=NOW + timedelta(hours=1),
        )
        assert _is_dormant(doc, NOW) is False

    def test_fresh_blocking_label_suppresses_surfacing(self):
        doc = _doc(activity_at=NOW - timedelta(days=3), labels=["blocked"])
        assert _is_dormant(doc, NOW) is False

    def test_stuck_blocking_label_surfaces_after_max_days(self):
        doc = _doc(activity_at=NOW - timedelta(days=10), labels=["waiting-for-approval"])
        assert _is_dormant(doc, NOW) is True

    def test_blocking_label_at_exactly_max_days_is_not_yet_stuck(self):
        """Day 8 of an 8-day cap is the last quiet day, not the first escalated one."""
        doc = _doc(
            activity_at=NOW - timedelta(days=WAITING_LABEL_MAX_DAYS),
            labels=["waiting-for-approval"],
        )
        assert _is_dormant(doc, NOW) is False

    def test_missing_activity_at_is_never_dormant(self):
        assert _is_dormant(_doc(activity_at=None), NOW) is False


# ---------------------------------------------------------------------------
# _classify_tracked_todos — tier bucketing
# ---------------------------------------------------------------------------


class TestClassifyTrackedTodos:
    async def _classify(self, pool: MagicMock, todos: list[TodoDocument]):
        return await _classify_tracked_todos(pool, NOW, todos)

    async def test_buckets_expired_overdue_and_dormant(self):
        pool = _pool()
        todos = [
            _doc(
                id="dd7a946de80abf4179703633", expires_at=NOW - timedelta(hours=1), activity_at=NOW
            ),
            _doc(id="458a4770df2b51b57769fc80", due_date=NOW - timedelta(days=1), activity_at=NOW),
            _doc(id="f3cf3f52140e146702cb77f0", activity_at=NOW - timedelta(days=10)),
            _doc(id="d14a58bae804a2b80b5b76a0", activity_at=NOW),
        ]
        expired, overdue, dormant = await self._classify(pool, todos)

        assert [t.id for t in expired] == ["dd7a946de80abf4179703633"]
        assert [t.id for t in overdue] == ["458a4770df2b51b57769fc80"]
        assert [t.id for t in dormant] == ["f3cf3f52140e146702cb77f0"]

    async def test_todo_in_cooldown_is_skipped(self):
        pool = _pool()
        pool.exists = AsyncMock(
            side_effect=lambda key: 1 if "d7071d09ca908f903e13d1b4" in key else 0
        )
        todos = [
            _doc(id="d7071d09ca908f903e13d1b4", expires_at=NOW - timedelta(hours=1)),
            _doc(id="b75e015f04bde75854281e55", expires_at=NOW - timedelta(hours=1)),
        ]
        expired, _overdue, _dormant = await self._classify(pool, todos)

        assert [t.id for t in expired] == ["b75e015f04bde75854281e55"]

    async def test_due_todo_with_upcoming_schedule_is_not_overdue(self):
        pool = _pool()
        todos = [
            _doc(
                id="fcce4108ea679f58257505f2",
                due_date=NOW - timedelta(days=1),
                scheduled_at=NOW + timedelta(hours=1),
            )
        ]
        _expired, overdue, _dormant = await self._classify(pool, todos)
        assert overdue == []

    async def test_each_tier_is_capped_at_20(self):
        pool = _pool()
        todos = [_doc(id=f"exp-{i}", expires_at=NOW - timedelta(hours=1)) for i in range(25)] + [
            _doc(id=f"dor-{i}", activity_at=NOW - timedelta(days=10)) for i in range(25)
        ]
        expired, _overdue, dormant = await self._classify(pool, todos)

        assert len(expired) == 20
        assert len(dormant) == 20

    async def test_empty_scan_returns_empty_tiers(self):
        pool = _pool()
        expired, overdue, dormant = await self._classify(pool, [])
        assert (expired, overdue, dormant) == ([], [], [])


# ---------------------------------------------------------------------------
# _health_check_expired — archive / notify / mute
# ---------------------------------------------------------------------------


class TestHealthCheckExpired:
    async def test_archive_decision_archives_and_cooldowns(self):
        pool = _pool()
        archive = AsyncMock()
        verdict = AsyncMock(return_value="ARCHIVE: everything resolved itself")
        with (
            patch(f"{MODULE}._read_canvas", AsyncMock(return_value="canvas text")),
            patch(f"{MODULE}._health_check_verdict", verdict),
            patch(f"{MODULE}.tracked_todo_service.archive_tracked_todo", archive),
        ):
            outcome = await _health_check_expired(_doc(), pool)

        assert outcome == "archived"
        # The model call is metered to the todo's owner.
        assert last_await(verdict).args[0] == "user-1"
        archive.assert_awaited_once_with(
            "d7071d09ca908f903e13d1b4", "user-1", "everything resolved itself"
        )
        pool.set.assert_awaited_once_with(
            "gaia_maintenance_notified:d7071d09ca908f903e13d1b4", "1", ex=SECONDS_PER_DAY
        )

    # 02:00 on the 16th in Kolkata is still the 15th in UTC: the id is dated in UTC.
    @time_machine.travel(datetime(2026, 1, 16, 2, 0, tzinfo=ZoneInfo("Asia/Kolkata")), tick=False)
    async def test_notify_decision_sends_a_warning_notification(self):
        pool = _pool()
        notify = AsyncMock()
        with (
            patch(f"{MODULE}._read_canvas", AsyncMock(return_value="")),
            patch(
                f"{MODULE}._health_check_verdict",
                AsyncMock(return_value="NOTIFY: Your todo expired and needs a decision."),
            ),
            patch(f"{MODULE}.tell_user", notify),
            patch(f"{MODULE}.record_todo_activity", AsyncMock()) as activity,
        ):
            outcome = await _health_check_expired(_doc(title="Ship the report"), pool)

        assert outcome == "notified"
        activity.assert_awaited_once_with(
            "d7071d09ca908f903e13d1b4",
            "user-1",
            TodoActivityEvent.MAINTENANCE,
            {"told": "expired"},
        )
        request = last_await(notify).args[0]
        assert request.id == notification_id(
            "user-1", "todo_health", "d7071d09ca908f903e13d1b4", "2026-01-15"
        )
        assert request.user_id == "user-1"
        assert request.source == NotificationSourceEnum.BACKGROUND_JOB
        assert request.type == NotificationType.WARNING
        # Facts for GAIA to word, never "Expired: …" built here.
        assert request.facts == (
            TodoAttention(
                todo="Ship the report",
                state=TodoState.EXPIRED,
                finding="Your todo expired and needs a decision.",
            ),
        )
        assert request.links == (todo_link("d7071d09ca908f903e13d1b4"),)
        assert request.details == TodoNotification(
            kind=NotificationKind.TODO, todo_id="d7071d09ca908f903e13d1b4"
        )

    async def test_muted_todo_after_backoff_is_exhausted_sends_nothing(self):
        pool = _pool()
        pool.get = AsyncMock(return_value=b"4")
        notify = AsyncMock()
        with (
            patch(f"{MODULE}._read_canvas", AsyncMock(return_value="")),
            patch(
                f"{MODULE}._health_check_verdict",
                AsyncMock(return_value="NOTIFY: still expired"),
            ),
            patch(f"{MODULE}.tell_user", notify),
        ):
            outcome = await _health_check_expired(_doc(), pool)

        assert outcome == "muted"
        notify.assert_not_awaited()

    async def test_agent_failure_notifies_nobody(self):
        pool = _pool()
        notify = AsyncMock()
        with (
            patch(f"{MODULE}._read_canvas", AsyncMock(return_value="")),
            patch(
                f"{MODULE}._health_check_verdict",
                AsyncMock(side_effect=ValueError("No human message or selected tool")),
            ),
            patch(f"{MODULE}.tell_user", notify),
            pytest.raises(ValueError, match="No human message"),
        ):
            await _health_check_expired(_doc(), pool)

        notify.assert_not_awaited()


# ---------------------------------------------------------------------------
# _health_check_dormant — requeue / needs attention
# ---------------------------------------------------------------------------


class TestHealthCheckDormant:
    async def test_execute_decision_re_queues_with_jitter(self):
        pool = _pool()
        schedule = AsyncMock()
        store = AsyncMock()
        syslog = AsyncMock()
        verdict = AsyncMock(return_value="EXECUTE: send the follow-up email")
        with (
            patch(f"{MODULE}._read_canvas", AsyncMock(return_value="")),
            patch(f"{MODULE}._health_check_verdict", verdict),
            patch(f"{MODULE}.schedule_execution", schedule),
            patch(f"{MODULE}.todo_repository.update", store) as store,
            patch(f"{MODULE}.record_todo_activity", syslog),
        ):
            before = datetime.now(UTC)
            outcome = await _health_check_dormant(_doc(), pool)
            after = datetime.now(UTC)

        assert outcome == "requeued"
        # The model call is metered to the todo's owner.
        assert last_await(verdict).args[0] == "user-1"
        run_at = last_await(schedule).args[1]
        assert before <= run_at <= after + timedelta(seconds=120)
        assert last_await(schedule).args[0] == "d7071d09ca908f903e13d1b4"
        # Stored on the todo too: a run drops a fire its scheduled_at doesn't
        # name, and only a stored time lets the safety net recover a lost job.
        assert last_await(store).args == ("d7071d09ca908f903e13d1b4",)
        assert last_await(store).kwargs["user_id"] == "user-1"
        assert last_await(store).kwargs["update"].model_dump(exclude_unset=True) == {
            "scheduled_at": run_at
        }
        syslog.assert_awaited_once()
        todo_id, user_id, event, detail = last_await(syslog).args
        assert (todo_id, user_id, event) == (
            "d7071d09ca908f903e13d1b4",
            "user-1",
            TodoActivityEvent.MAINTENANCE,
        )
        assert detail["action"] == "send the follow-up email"
        assert set(detail) == {"requeued_after_idle_days", "action"}
        pool.set.assert_awaited_once_with(
            "gaia_maintenance_notified:d7071d09ca908f903e13d1b4", "1", ex=SECONDS_PER_DAY
        )

    @pytest.mark.parametrize(
        ("activity_at", "idle_days"),
        [(NOW - timedelta(days=12, hours=3), 12), (None, DORMANT_DAYS)],
    )
    @time_machine.travel(NOW, tick=False)
    async def test_the_idle_days_it_reports_come_from_the_last_activity(
        self, activity_at: datetime | None, idle_days: int
    ):
        syslog = AsyncMock()
        verdict = AsyncMock(return_value="EXECUTE: send the follow-up email")
        with (
            patch(f"{MODULE}._read_canvas", AsyncMock(return_value="")),
            patch(f"{MODULE}._health_check_verdict", verdict),
            patch(f"{MODULE}.schedule_execution", AsyncMock()),
            patch(f"{MODULE}.todo_repository.update", AsyncMock()),
            patch(f"{MODULE}.record_todo_activity", syslog),
        ):
            await _health_check_dormant(_doc(activity_at=activity_at), _pool())

        assert f"dormant for {idle_days} days" in last_await(verdict).args[1]
        assert last_await(syslog).args[3]["requeued_after_idle_days"] == idle_days

    async def test_needs_attention_does_not_touch_the_schedule(self):
        pool = _pool()
        schedule = AsyncMock()
        with (
            patch(f"{MODULE}._read_canvas", AsyncMock(return_value="")),
            patch(
                f"{MODULE}._health_check_verdict",
                AsyncMock(return_value="NEEDS_ATTENTION: blocked on client sign-off"),
            ),
            patch(f"{MODULE}.schedule_execution", schedule),
        ):
            outcome = await _health_check_dormant(_doc(), pool)

        assert outcome == "needs_attention"
        schedule.assert_not_awaited()
        pool.set.assert_not_awaited()

    async def test_agent_failure_is_not_a_needs_attention_verdict(self):
        pool = _pool()
        with (
            patch(f"{MODULE}._read_canvas", AsyncMock(return_value="")),
            patch(
                f"{MODULE}._health_check_verdict",
                AsyncMock(side_effect=ValueError("No human message or selected tool")),
            ),
            pytest.raises(ValueError, match="No human message"),
        ):
            await _health_check_dormant(_doc(), pool)
        pool.set.assert_not_awaited()


# ---------------------------------------------------------------------------
# _notify_overdue
# ---------------------------------------------------------------------------


class TestNotifyOverdue:
    async def test_notifies_and_labels_needs_follow_up(self):
        pool = _pool()
        notify = AsyncMock()
        add_labels = AsyncMock()
        with (
            patch(f"{MODULE}.tell_user", notify),
            patch(f"{MODULE}.todo_repository.add_labels", add_labels),
            patch(f"{MODULE}.record_todo_activity", AsyncMock()) as activity,
        ):
            # due_date is relative to real now — _notify_overdue computes
            # "days overdue" from its own clock, not the test's frozen NOW.
            result = await _notify_overdue(
                _doc(title="Pay the invoice", due_date=datetime.now(UTC) - timedelta(days=2)),
                pool,
            )

        assert result is True
        request = last_await(notify).args[0]
        assert request.facts == (
            TodoAttention(todo="Pay the invoice", state=TodoState.OVERDUE, days=2),
        )
        assert request.links == (todo_link("d7071d09ca908f903e13d1b4"),)
        add_labels.assert_awaited_once_with(
            "d7071d09ca908f903e13d1b4", user_id="user-1", labels=["needs-follow-up"]
        )
        activity.assert_awaited_once_with(
            "d7071d09ca908f903e13d1b4",
            "user-1",
            TodoActivityEvent.MAINTENANCE,
            {"told": "overdue", "days_overdue": 2},
        )

    async def test_muted_overdue_sends_nothing(self):
        pool = _pool()
        pool.get = AsyncMock(return_value="4")
        notify = AsyncMock()
        with (
            patch(f"{MODULE}.tell_user", notify),
            patch(f"{MODULE}.todo_repository.add_labels", AsyncMock()),
        ):
            result = await _notify_overdue(_doc(), pool)

        assert result is False
        notify.assert_not_awaited()


# ---------------------------------------------------------------------------
# _register_notification — the escalating backoff
# ---------------------------------------------------------------------------


class TestRegisterNotification:
    async def test_first_strike_sets_a_one_day_cooldown(self):
        pool = _pool()
        assert await _register_notification(pool, "d7071d09ca908f903e13d1b4") is True

        calls = [(c.args, c.kwargs) for c in pool.set.await_args_list]
        assert (
            ("gaia_maintenance_strikes:d7071d09ca908f903e13d1b4", "1"),
            {"ex": STRIKE_TTL_DAYS * SECONDS_PER_DAY},
        ) in calls
        assert (
            ("gaia_maintenance_notified:d7071d09ca908f903e13d1b4", "1"),
            {"ex": NOTIFICATION_BACKOFF_DAYS[0] * SECONDS_PER_DAY},
        ) in calls

    @pytest.mark.parametrize(
        ("strike", "expected_ex"),
        [("1", 3 * SECONDS_PER_DAY), (b"2", 7 * SECONDS_PER_DAY)],
    )
    async def test_strikes_escalate_through_the_ladder(self, strike, expected_ex):
        pool = _pool()
        pool.get = AsyncMock(return_value=strike)
        assert await _register_notification(pool, "d7071d09ca908f903e13d1b4") is True

        last_call = pool.set.await_args_list[-1]
        assert last_call.args[0] == "gaia_maintenance_notified:d7071d09ca908f903e13d1b4"
        assert last_call.kwargs["ex"] == expected_ex

    async def test_exhausted_ladder_mutes_for_a_month(self):
        pool = _pool()
        pool.get = AsyncMock(return_value="3")
        assert await _register_notification(pool, "d7071d09ca908f903e13d1b4") is False

        pool.set.assert_awaited_once_with(
            "gaia_maintenance_notified:d7071d09ca908f903e13d1b4",
            "1",
            ex=NOTIFICATION_MUTE_DAYS * SECONDS_PER_DAY,
        )


# ---------------------------------------------------------------------------
# _send_user_dormant_digest — the todo link itself is tested in test_todo_notifications.py
# ---------------------------------------------------------------------------


class TestSendUserDormantDigest:
    async def test_single_todo_digest(self):
        notify = AsyncMock()
        with patch(f"{MODULE}.tell_user", notify):
            await _send_user_dormant_digest(
                "user-1", [_doc(title="Unfinished thing", activity_at=NOW - timedelta(days=7))], NOW
            )

        request = last_await(notify).args[0]
        assert request.id == notification_id("user-1", "dormant_digest", "", "2026-01-15")
        assert request.user_id == "user-1"
        assert request.source == NotificationSourceEnum.BACKGROUND_JOB
        assert request.type == NotificationType.INFO
        assert request.facts == (
            TodoAttention(todo="Unfinished thing", state=TodoState.DORMANT, days=7),
        )
        assert request.details == DormantTodosNotification(
            kind=NotificationKind.DORMANT_TODOS, todo_count=1
        )
        assert request.links == (todo_link("d7071d09ca908f903e13d1b4"),)

    async def test_multi_todo_digest_counts_and_links_to_the_list(self):
        notify = AsyncMock()
        with patch(f"{MODULE}.tell_user", notify):
            await _send_user_dormant_digest(
                "user-1",
                [
                    _doc(id="ca978112ca1bbdcafac231b3", title="One"),
                    _doc(
                        id="3e23e8160039594a33894f65",
                        title="Two",
                        activity_at=NOW - timedelta(days=3),
                    ),
                ],
                NOW,
            )

        request = last_await(notify).args[0]
        # Several todos are one message GAIA writes, linking the list.
        assert request.facts == (
            TodoAttention(todo="One", state=TodoState.DORMANT, days=10),
            TodoAttention(todo="Two", state=TodoState.DORMANT, days=3),
        )
        assert request.links == (todo_link(None),)

    async def test_notification_failure_is_swallowed(self):
        with patch(
            f"{MODULE}.tell_user",
            AsyncMock(side_effect=RuntimeError("notification bus down")),
        ):
            await _send_user_dormant_digest("user-1", [_doc()], NOW)


# ---------------------------------------------------------------------------
# maintenance_sweep_tracked_todos — the cron end to end
# ---------------------------------------------------------------------------


class TestMigrateAllLegacyCanvases:
    """The cursor loop's own contract: it pages to a short page, sums every page's migrated count, and stops on the empty page."""

    async def test_empty_scan_returns_zero(self):
        with (
            patch(
                f"{MODULE}.todo_repository.page_tracked_changed_since",
                AsyncMock(return_value=[]),
                create=True,
            ),
            patch(f"{MODULE}._normalize_stored_canvases", AsyncMock(return_value=0)) as migrate,
        ):
            assert await _normalize_recent_canvases(NOW) == 0

        migrate.assert_not_awaited()

    async def test_sums_every_page_to_a_short_page(self):
        from app.workers.tasks.maintenance_sweep_tasks import _MIGRATION_PAGE_SIZE

        full = [_doc(id=f"a{i}", activity_at=NOW) for i in range(_MIGRATION_PAGE_SIZE)]
        short = [_doc(id="last", activity_at=NOW)]
        finder = AsyncMock(side_effect=[full, short])
        with (
            patch(
                f"{MODULE}.todo_repository.page_tracked_changed_since",
                finder,
                create=True,
            ),
            patch(f"{MODULE}._normalize_stored_canvases", AsyncMock(return_value=2)) as migrate,
        ):
            assert await _normalize_recent_canvases(NOW) == 4

        assert migrate.await_count == 2
        assert [c.args[0][0].id for c in migrate.await_args_list] == [
            stable_object_id("a0"),
            stable_object_id("last"),
        ]

    async def test_short_first_page_stops_immediately(self):
        """A first page shorter than the size is the whole scan — the loop must stop without a second fetch."""
        finder = AsyncMock(side_effect=[[_doc(id="f905b19542ed08c9a9c26543", activity_at=NOW)]])
        with (
            patch(
                f"{MODULE}.todo_repository.page_tracked_changed_since",
                finder,
                create=True,
            ),
            patch(f"{MODULE}._normalize_stored_canvases", AsyncMock(return_value=1)),
        ):
            assert await _normalize_recent_canvases(NOW) == 1

        finder.assert_awaited_once()


class TestMigrateLegacyCanvases:
    """The per-page loop's count: each migrated todo adds one, nothing else."""

    async def test_counts_each_migrated_todo(self):
        from app.workers.tasks.maintenance_sweep_tasks import _normalize_stored_canvases

        todos = [
            _doc(id="ca978112ca1bbdcafac231b3", activity_at=NOW),
            _doc(id="3e23e8160039594a33894f65", activity_at=NOW),
        ]
        with patch(
            f"{MODULE}.tracked_todo_service.normalize_stored_canvas",
            AsyncMock(side_effect=[True, True]),
        ) as migrate:
            assert await _normalize_stored_canvases(todos) == 2

        assert migrate.await_count == 2

    async def test_zero_when_nothing_migrates(self):
        from app.workers.tasks.maintenance_sweep_tasks import _normalize_stored_canvases

        with patch(
            f"{MODULE}.tracked_todo_service.normalize_stored_canvas",
            AsyncMock(return_value=False),
        ):
            assert (
                await _normalize_stored_canvases(
                    [_doc(id="ca978112ca1bbdcafac231b3", activity_at=NOW)]
                )
                == 0
            )

    async def test_a_failing_todo_is_logged_and_skipped(self):
        """One todo raising must not abort the batch, and the failure is logged with the todo id and the error."""
        from app.workers.tasks.maintenance_sweep_tasks import _normalize_stored_canvases

        with (
            patch(
                f"{MODULE}.tracked_todo_service.normalize_stored_canvas",
                AsyncMock(side_effect=RuntimeError("boom")),
            ),
            patch(f"{MODULE}.log") as mock_log,
        ):
            assert (
                await _normalize_stored_canvases(
                    [_doc(id="ca978112ca1bbdcafac231b3", activity_at=NOW)]
                )
                == 0
            )

        mock_log.warning.assert_called_once_with(
            "maintenance_sweep.canvas_normalization_failed",
            todo_id="ca978112ca1bbdcafac231b3",
            error_type="RuntimeError",
            error="boom",
        )

    async def test_a_failing_todo_does_not_stop_later_todos(self):
        from app.workers.tasks.maintenance_sweep_tasks import _normalize_stored_canvases

        with patch(
            f"{MODULE}.tracked_todo_service.normalize_stored_canvas",
            AsyncMock(side_effect=[RuntimeError("boom"), True]),
        ) as migrate:
            assert (
                await _normalize_stored_canvases(
                    [
                        _doc(id="ca978112ca1bbdcafac231b3", activity_at=NOW),
                        _doc(id="3e23e8160039594a33894f65", activity_at=NOW),
                    ]
                )
                == 1
            )

        assert migrate.await_count == 2


class TestMaintenanceSweep:
    async def test_every_tracked_todo_gets_the_legacy_canvas_migration(self):
        """The one-shot split rides the sweep over ALL tracked todos — active or completed — not just the active page the tiers classify."""
        todos = [
            _doc(id="ca978112ca1bbdcafac231b3", activity_at=NOW),
            _doc(id="3e23e8160039594a33894f65", completed=True, activity_at=NOW),
        ]
        with _sweep(migration=todos) as (pool, mocks):
            pool.exists = AsyncMock(return_value=1)
            await maintenance_sweep_tracked_todos({})

        assert [c.args[0].id for c in mocks["migrate"].await_args_list] == [
            "ca978112ca1bbdcafac231b3",
            "3e23e8160039594a33894f65",
        ]
        # Pins the scan bound: a changed literal would widen or unbind the page.
        mocks["list"].assert_awaited_once_with(limit=200)

    async def test_legacy_migration_pages_past_the_first_page(self):
        """The repair cursor walks every todo written in the last 6h to a short page, while classification keeps the active-only list."""
        from app.workers.tasks.maintenance_sweep_tasks import _MIGRATION_PAGE_SIZE

        active = [_doc(id="c8bd34cafdf6022f702ce29b", activity_at=NOW)]
        first_page = [_doc(id=f"migr-{i}", activity_at=NOW) for i in range(_MIGRATION_PAGE_SIZE)]
        last_page = [_doc(id="done-legacy", completed=True, activity_at=NOW)]
        finder = AsyncMock(side_effect=[first_page, last_page])
        classify = AsyncMock(return_value=([], [], []))
        with (
            patch(
                f"{MODULE}.todo_repository.list_active_tracked_all_users",
                AsyncMock(return_value=active),
            ),
            patch(
                f"{MODULE}.todo_repository.page_tracked_changed_since",
                finder,
                create=True,
            ),
            patch(f"{MODULE}.todo_repository.page_open_mail_threads", AsyncMock(return_value=[])),
            patch(f"{MODULE}._classify_tracked_todos", classify),
            patch(f"{MODULE}.RedisPoolManager.get_pool", AsyncMock(return_value=_pool())),
            patch(
                f"{MODULE}.tracked_todo_service.normalize_stored_canvas",
                AsyncMock(return_value=False),
            ) as migrate,
            time_machine.travel(NOW, tick=False),
        ):
            await maintenance_sweep_tracked_todos({})

        assert finder.await_count == 2
        assert finder.await_args_list[0].args == (NOW - timedelta(hours=6),)
        assert finder.await_args_list[0].kwargs == {
            "limit": _MIGRATION_PAGE_SIZE,
            "after_id": None,
        }
        assert finder.await_args_list[1].kwargs == {
            "limit": _MIGRATION_PAGE_SIZE,
            "after_id": stable_object_id(f"migr-{_MIGRATION_PAGE_SIZE - 1}"),
        }
        assert migrate.await_count == _MIGRATION_PAGE_SIZE + 1
        assert stable_object_id("done-legacy") in [c.args[0].id for c in migrate.await_args_list]
        assert last_await(classify).args[2] == active

    async def test_a_dormant_owners_todos_are_not_swept(self):
        """The health checks call the LLM and notify; for an absent user both are spend nobody reads."""
        away = _doc(
            id="378ce56a9d146d5174c89d1c",
            user_id="user-away",
            expires_at=datetime.now(UTC) - timedelta(hours=1),
        )
        here = _doc(
            id="fcec91509759ad995c2cd14b",
            user_id="user-here",
            expires_at=datetime.now(UTC) - timedelta(hours=1),
        )
        with (
            _sweep(list=[away, here], health="ARCHIVE: done") as (_pool, mocks),
            patch(
                f"{MODULE}.user_repository.find_activity_rows",
                AsyncMock(return_value=[UserActivityRow(id="user-away")]),
            ) as find,
        ):
            summary = await maintenance_sweep_tracked_todos({})

        find.assert_awaited_once_with(ActivityStatus.DORMANT, among={"user-away", "user-here"})
        assert summary.startswith("archived:1 ")
        assert [c.args[0] for c in mocks["archive"].await_args_list] == ["fcec91509759ad995c2cd14b"]

    async def test_a_mail_thread_quiet_a_week_with_nothing_pending_closes_as_expired(self):
        """Founder rule (Dec 14): 21 email todos were open, none ever expired; an owed reply never does."""
        opened = NOW - timedelta(days=8)
        quiet = _thread("a1a1a1a1a1a1a1a1a1a1a1a1", created_at=opened)
        owed = _thread(
            "b2b2b2b2b2b2b2b2b2b2b2b2",
            labels=[NEEDS_REPLY_LABEL],
            created_at=opened - timedelta(days=30),
            expires_at=opened,
        )
        mailed = _thread(
            "c3c3c3c3c3c3c3c3c3c3c3c3",
            created_at=opened,
            expires_at=NOW + timedelta(days=2),
            activity_at=NOW,
        )
        complete = AsyncMock(return_value=True)
        with (
            _sweep(list=[quiet, owed, mailed], health="ARCHIVE: done") as (_pool, mocks),
            patch(f"{MODULE}.complete_tracked_todo", complete),
            time_machine.travel(NOW, tick=False),
        ):
            await maintenance_sweep_tracked_todos({})

        complete.assert_awaited_once_with(
            quiet.id, quiet.user_id, summary=THREAD_EXPIRED_SUMMARY, by=TodoCompleter.SYSTEM
        )
        # The owed reply is neither closed nor handed to any health check.
        mocks["archive"].assert_not_awaited()
        mocks["health"].assert_not_awaited()

    async def test_a_quiet_thread_past_the_first_page_still_closes(self):
        """#2286 review: the scan read only the oldest 200 todos, so a later quiet thread never expired."""
        from app.workers.tasks.maintenance_sweep_tasks import _THREAD_PAGE_SIZE

        opened = NOW - timedelta(days=8)
        busy = [
            _thread(f"{n:024x}", expires_at=NOW + timedelta(days=1))
            for n in range(1, _THREAD_PAGE_SIZE + 1)
        ]
        late = _thread("f" * 24, created_at=opened)
        complete = AsyncMock(return_value=True)
        with (
            _sweep(list=[], thread_pages=[busy, [late]]) as (_pool, mocks),
            patch(f"{MODULE}.complete_tracked_todo", complete),
            time_machine.travel(NOW, tick=False),
        ):
            await maintenance_sweep_tracked_todos({})

        assert mocks["threads"].await_args_list[1].kwargs == {
            "limit": _THREAD_PAGE_SIZE,
            "after_id": busy[-1].id,
        }
        complete.assert_awaited_once_with(
            late.id, late.user_id, summary=THREAD_EXPIRED_SUMMARY, by=TodoCompleter.SYSTEM
        )

    async def test_a_quiet_thread_whose_sub_todo_awaits_a_reply_stays_open(self):
        """#2286 review: closing the quiet parent closed its needs-reply child with it."""
        parent = _thread("a1a1a1a1a1a1a1a1a1a1a1a1", created_at=NOW - timedelta(days=8))
        child = _doc(
            id="d4d4d4d4d4d4d4d4d4d4d4d4", labels=[NEEDS_REPLY_LABEL], parent_todo_id=parent.id
        )
        complete = AsyncMock(return_value=True)
        with (
            _sweep(list=[parent], children=[child]) as (_pool, mocks),
            patch(f"{MODULE}.complete_tracked_todo", complete),
            time_machine.travel(NOW, tick=False),
        ):
            await maintenance_sweep_tracked_todos({})

        complete.assert_not_awaited()
        mocks["children"].assert_awaited_once_with(parent.user_id, [parent.id])

    async def test_a_thread_that_fails_to_close_never_stops_the_next_and_is_not_counted(self):
        threads = [_doc(id=f"t{n}aaaaaaaaaaaaaaaaaaaaaaa"[:24]) for n in range(3)]
        complete = AsyncMock(side_effect=[RuntimeError("db hiccup"), True, True])
        with patch(f"{MODULE}.complete_tracked_todo", complete):
            closed = await _close_quiet_threads(threads)

        assert (closed, complete.await_count) == (2, 3)

    async def test_every_page_of_open_threads_is_closed_and_counted_from_the_first_cursor(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(maintenance_sweep_tasks, "_THREAD_PAGE_SIZE", 2)
        first = [_thread("a1a1a1a1a1a1a1a1a1a1a1a1"), _thread("b2b2b2b2b2b2b2b2b2b2b2b2")]
        last = [_thread("c3c3c3c3c3c3c3c3c3c3c3c3")]
        pages = AsyncMock(side_effect=[first, last])
        complete = AsyncMock(return_value=True)
        with (
            patch(f"{MODULE}.todo_repository.page_open_mail_threads", pages),
            patch(f"{MODULE}.quiet_threads", AsyncMock(side_effect=lambda page, _now: page)),
            patch(f"{MODULE}.complete_tracked_todo", complete),
        ):
            closed, closing = await _expire_quiet_threads(NOW)

        assert (closed, closing) == (3, {t.id for t in [*first, *last]})
        assert [c.kwargs for c in pages.await_args_list] == [
            {"limit": 2, "after_id": None},
            {"limit": 2, "after_id": first[-1].id},
        ]

    async def test_a_thread_deleted_before_it_closes_is_not_counted(self):
        threads = [_doc(id=f"t{n}aaaaaaaaaaaaaaaaaaaaaaa"[:24]) for n in range(2)]
        complete = AsyncMock(side_effect=[False, True])
        with patch(f"{MODULE}.complete_tracked_todo", complete):
            closed = await _close_quiet_threads(threads)

        assert (closed, complete.await_count) == (1, 2)

    async def test_migration_failure_does_not_abort_the_sweep(self):
        with _sweep(migration=[_doc(id="ca978112ca1bbdcafac231b3", activity_at=NOW)]) as (
            _pool,
            mocks,
        ):
            mocks["migrate"].side_effect = RuntimeError("database hiccup")
            summary = await maintenance_sweep_tracked_todos({})

        assert summary.startswith("archived:0")

    async def test_expired_todo_archived_by_the_health_check(self):
        with _sweep(
            list=[
                _doc(
                    id="6e20a742343bae1f14d088e7", expires_at=datetime.now(UTC) - timedelta(hours=1)
                )
            ],
            health="ARCHIVE: done",
        ) as (pool, mocks):
            summary = await maintenance_sweep_tracked_todos({})

        assert (
            summary == "archived:1 notified_expired:0 notified_overdue:0 requeued:0 digest_items:0"
        )
        mocks["archive"].assert_awaited_once()
        pool.set.assert_awaited()

    async def test_dormant_todo_needing_attention_lands_in_the_digest(self):
        with _sweep(
            list=[
                _doc(
                    id="31f060ffc4c020a70be53405",
                    activity_at=datetime.now(UTC) - timedelta(days=10),
                )
            ],
            health="NEEDS_ATTENTION: waiting on the user",
        ) as (_pool, mocks):
            summary = await maintenance_sweep_tracked_todos({})

        assert (
            summary == "archived:0 notified_expired:0 notified_overdue:0 requeued:0 digest_items:1"
        )
        mocks["notify"].assert_awaited_once()
        request = last_await(mocks["notify"]).args[0]
        assert [fact.state for fact in request.facts] == [TodoState.DORMANT]

    async def test_todo_inside_its_cooldown_is_skipped_entirely(self):
        def _exists(key: str) -> int:
            return 1 if "d5416878714c5e105a05db3e" in key else 0

        with _sweep(
            list=[
                _doc(
                    id="d5416878714c5e105a05db3e", expires_at=datetime.now(UTC) - timedelta(hours=1)
                )
            ]
        ) as (pool, mocks):
            pool.exists = AsyncMock(side_effect=_exists)
            summary = await maintenance_sweep_tracked_todos({})

        assert (
            summary == "archived:0 notified_expired:0 notified_overdue:0 requeued:0 digest_items:0"
        )
        mocks["health"].assert_not_awaited()

    async def test_summary_reflects_each_tier_count(self):
        """Pin the operator-visible summary format with the processing steps faked."""
        with (
            patch(f"{MODULE}.RedisPoolManager.get_pool", AsyncMock(return_value=_pool())),
            patch(
                f"{MODULE}.todo_repository.list_active_tracked_all_users",
                AsyncMock(return_value=[]),
            ),
            patch(
                f"{MODULE}.todo_repository.page_tracked_changed_since",
                AsyncMock(return_value=[]),
                create=True,
            ),
            patch(f"{MODULE}.todo_repository.page_open_mail_threads", AsyncMock(return_value=[])),
            patch(f"{MODULE}._classify_tracked_todos", AsyncMock(return_value=([], [], []))),
            patch(f"{MODULE}._process_expired", AsyncMock(return_value=(3, 2))),
            patch(f"{MODULE}._process_overdue", AsyncMock(return_value=4)),
            patch(f"{MODULE}._process_dormant", AsyncMock(return_value=(1, [MagicMock()]))),
            patch(f"{MODULE}._send_dormant_digest", AsyncMock()) as digest,
        ):
            summary = await maintenance_sweep_tracked_todos({})

        assert (
            summary == "archived:3 notified_expired:2 notified_overdue:4 requeued:1 digest_items:1"
        )
        digest.assert_awaited_once()


def _model_answering(text: str) -> AsyncMock:
    """Stand in for ainvoke_llm with a model that answers text."""
    return AsyncMock(return_value=AIMessage(content=text))


@pytest.mark.unit
class TestHealthCheckVerdict:
    async def test_the_prompt_goes_to_a_bare_model_with_no_tools_bound(self) -> None:
        # The sweep acts on the verdict; a check that could call a tool could act
        # on its own (call_executor was bound while it ran through comms).
        model = MagicMock(name="bare_model")
        invoke = _model_answering("  Still on track  ")
        with (
            patch(f"{MODULE}.resolve_model", return_value=model),
            patch(f"{MODULE}.ainvoke_llm", invoke),
        ):
            result = await _health_check_verdict("user-3", "is this todo alive?")

        assert result == "Still on track"
        invoke.assert_awaited_once_with(
            model,
            [HumanMessage(content="is this todo alive?")],
            label="todo_health_check",
            config=metered_config("user-3"),
        )
        model.bind_tools.assert_not_called()

    async def test_an_empty_model_answer_is_an_empty_verdict(self) -> None:
        # The sweep classifies the verdict by reading its text; substituting any
        # placeholder for a missing message would make an empty answer look like
        # a real one to every caller downstream.
        with (
            patch(f"{MODULE}.resolve_model", return_value=MagicMock()),
            patch(f"{MODULE}.ainvoke_llm", _model_answering("")),
        ):
            result = await _health_check_verdict("user-1", "is this todo alive?")

        assert result == ""

    async def test_a_model_failure_is_raised_not_turned_into_a_verdict(self) -> None:
        # A fabricated NEEDS_ATTENTION hid a health check that never ran for months,
        # and on the expired tier it became the body of the user's notification.
        with (
            patch(f"{MODULE}.resolve_model", return_value=MagicMock()),
            patch(f"{MODULE}.ainvoke_llm", AsyncMock(side_effect=TimeoutError("model down"))),
            pytest.raises(TimeoutError, match="model down"),
        ):
            await _health_check_verdict("user-1", "is this todo alive?")


# ---------------------------------------------------------------------------
# Canvas bounding + per-todo containment
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestCanvasBounding:
    @staticmethod
    def _prompt(invoke: AsyncMock) -> str:
        [message] = last_await(invoke).args[1]
        return str(message.content)

    @pytest.mark.regression
    async def test_an_oversized_canvas_does_not_break_the_health_check_request(self) -> None:
        # Prod: an oversized canvas overran the chat request bound and aborted the
        # whole cron for every user, so the prompt stays under MAX_MESSAGE_LENGTH.
        head = "## Current State\nwaiting on the vendor\n"
        tail = "FINAL CANVAS LINE"
        canvas = head + "x" * (60_000 - len(head) - len(tail)) + tail
        invoke = _model_answering("NEEDS_ATTENTION: still stuck")

        with (
            patch(f"{MODULE}._read_canvas", AsyncMock(return_value=canvas)),
            patch(f"{MODULE}.resolve_model", return_value=MagicMock()),
            patch(f"{MODULE}.ainvoke_llm", invoke),
        ):
            outcome = await _health_check_dormant(_doc(), _pool())

        assert outcome == "needs_attention"
        prompt = self._prompt(invoke)
        assert len(prompt) < MAX_MESSAGE_LENGTH

        # Current State lives near the top and the newest entries are appended
        # at the bottom, so both ends survive and the middle is what is dropped,
        # behind a marker accounting for exactly what went missing.
        marker = re.search(r"\n\[middle of canvas trimmed: (\d+) characters\]\n", prompt)
        assert marker is not None
        before, after = prompt.split(marker.group(0), 1)
        kept_head = before.split("Canvas:\n", 1)[1]
        kept_tail = after.split("\n\nIs there a clear", 1)[0]
        assert kept_head.startswith(head)
        assert kept_tail.endswith(tail)
        assert len(kept_head) + len(kept_tail) + int(marker.group(1)) == len(canvas)
        # The budget is split evenly, and all of it is used.
        assert len(kept_head) == len(kept_tail) == CANVAS_PROMPT_MAX_CHARS // 2

    async def test_a_canvas_under_the_bound_reaches_the_model_untouched(self) -> None:
        canvas = "y" * 1_000
        invoke = _model_answering("NEEDS_ATTENTION: still stuck")

        with (
            patch(f"{MODULE}._read_canvas", AsyncMock(return_value=canvas)),
            patch(f"{MODULE}.resolve_model", return_value=MagicMock()),
            patch(f"{MODULE}.ainvoke_llm", invoke),
        ):
            await _health_check_dormant(_doc(), _pool())

        prompt = self._prompt(invoke)
        assert f"Canvas:\n{canvas}\n" in prompt
        assert "trimmed" not in prompt


@pytest.mark.unit
class TestSweepSurvivesOneFailingTodo:
    async def test_a_raising_health_check_does_not_cost_the_other_todos_their_sweep(
        self,
    ) -> None:
        # The dormant loop had no per-todo guard, so anything raising inside one
        # health check took the whole cron down with it.
        todos = [
            _doc(id="31f060ffc4c020a70be53405", activity_at=datetime.now(UTC) - timedelta(days=10)),
            _doc(id="ff482e15f3661af2ae270368", activity_at=datetime.now(UTC) - timedelta(days=10)),
        ]
        with _sweep(list=todos) as (_p, mocks), patch(f"{MODULE}.log") as log:
            mocks["health"].side_effect = [
                RuntimeError("boom"),
                "NEEDS_ATTENTION: waiting on the user",
            ]
            summary = await maintenance_sweep_tracked_todos({})

        assert (
            summary == "archived:0 notified_expired:0 notified_overdue:0 requeued:0 digest_items:1"
        )
        # The survivor is digested; the failed todo is not notified on the
        # strength of a check that never produced a verdict.
        request = last_await(mocks["notify"]).args[0]
        assert [fact.state for fact in request.facts] == [TodoState.DORMANT]
        assert request.links == (todo_link("ff482e15f3661af2ae270368"),)

        # Failing loud is the other half of the fix — a silent skip would hide
        # the next oversized canvas exactly as long as this one hid.
        log.error.assert_called_once_with(
            "maintenance_sweep.dormant_health_check_error",
            todo_id="31f060ffc4c020a70be53405",
            user_id="user-1",
            error_type="RuntimeError",
        )


@pytest.mark.unit
class TestExpiredTierContainment:
    async def test_the_expired_prompt_carries_that_todo_s_bounded_canvas(self) -> None:
        # The canvas is the only todo-specific context the expired check gets:
        # reading someone else's canvas (or none at all) turns the verdict into
        # a guess about a todo the agent never saw.
        pool = _pool()
        doc = _doc()
        canvas = AsyncMock(return_value="canvas body text")
        health = AsyncMock(return_value="NOTIFY: still open")
        with (
            patch(f"{MODULE}._read_canvas", canvas),
            patch(f"{MODULE}._health_check_verdict", health),
            patch(f"{MODULE}.tell_user", AsyncMock()),
        ):
            outcome = await _health_check_expired(doc, pool)

        assert outcome == "notified"
        canvas.assert_awaited_once_with(doc)
        assert "Canvas:\ncanvas body text\n" in last_await(health).args[1]

    async def test_a_raising_expired_check_is_logged_and_the_other_todos_still_run(
        self,
    ) -> None:
        # Mirror of the dormant containment: one expired todo's failure must not
        # cost every later todo its sweep, and the failure must be loud.
        expired = [
            _doc(id="6e20a742343bae1f14d088e7", expires_at=datetime.now(UTC) - timedelta(hours=1)),
            _doc(id="75cff5fbfd6f3fdffc0ff0bb", expires_at=datetime.now(UTC) - timedelta(hours=1)),
        ]
        with _sweep(list=expired) as (_p, mocks), patch(f"{MODULE}.log") as log:
            mocks["health"].side_effect = [RuntimeError("boom"), "ARCHIVE: done"]
            summary = await maintenance_sweep_tracked_todos({})

        assert (
            summary == "archived:1 notified_expired:0 notified_overdue:0 requeued:0 digest_items:0"
        )
        mocks["archive"].assert_awaited_once_with("75cff5fbfd6f3fdffc0ff0bb", "user-1", "done")
        log.error.assert_called_once_with(
            "maintenance_sweep.expired_health_check_error",
            todo_id="6e20a742343bae1f14d088e7",
            user_id="user-1",
            error_type="RuntimeError",
        )

    async def test_a_notifying_expired_check_is_counted_as_notified(self) -> None:
        with _sweep(
            list=[
                _doc(
                    id="6e20a742343bae1f14d088e7", expires_at=datetime.now(UTC) - timedelta(hours=1)
                )
            ],
            health="NOTIFY: this one needs a decision",
        ) as (_p, mocks):
            summary = await maintenance_sweep_tracked_todos({})

        assert (
            summary == "archived:0 notified_expired:1 notified_overdue:0 requeued:0 digest_items:0"
        )
        mocks["notify"].assert_awaited_once()


@pytest.mark.unit
class TestOverdueTier:
    def _overdue(self, todo_id: str) -> TodoDocument:
        return _doc(id=todo_id, due_date=datetime.now(UTC) - timedelta(days=2))

    async def test_an_overdue_todo_is_notified_labelled_and_counted(self) -> None:
        with _sweep(list=[self._overdue("d4c532879b41de5d2d5835a7")]) as (_p, mocks):
            summary = await maintenance_sweep_tracked_todos({})

        assert (
            summary == "archived:0 notified_expired:0 notified_overdue:1 requeued:0 digest_items:0"
        )
        request = last_await(mocks["notify"]).args[0]
        assert [(fact.todo, fact.state) for fact in request.facts] == [
            ("Follow up with the client", TodoState.OVERDUE)
        ]
        mocks["add_labels"].assert_awaited_once_with(
            "d4c532879b41de5d2d5835a7", user_id="user-1", labels=["needs-follow-up"]
        )

    async def test_a_muted_overdue_todo_is_not_counted(self) -> None:
        with _sweep(list=[self._overdue("d4c532879b41de5d2d5835a7")]) as (pool, mocks):
            pool.get = AsyncMock(return_value=b"4")
            summary = await maintenance_sweep_tracked_todos({})

        assert (
            summary == "archived:0 notified_expired:0 notified_overdue:0 requeued:0 digest_items:0"
        )
        mocks["notify"].assert_not_awaited()

    async def test_a_raising_overdue_notification_is_logged_and_the_sweep_continues(
        self,
    ) -> None:
        notify_overdue = AsyncMock(side_effect=[RuntimeError("boom"), True])
        with (
            _sweep(
                list=[
                    self._overdue("d4c532879b41de5d2d5835a7"),
                    self._overdue("58e3d50ae1adfdf3a89016cd"),
                ]
            ) as (_p, _mocks),
            patch(f"{MODULE}._notify_overdue", notify_overdue),
            patch(f"{MODULE}.log") as log,
        ):
            summary = await maintenance_sweep_tracked_todos({})

        assert (
            summary == "archived:0 notified_expired:0 notified_overdue:1 requeued:0 digest_items:0"
        )
        log.error.assert_called_once_with(
            "maintenance_sweep.overdue_error",
            todo_id="d4c532879b41de5d2d5835a7",
            user_id="user-1",
            error_type="RuntimeError",
        )


@pytest.mark.unit
class TestDormantTierDetails:
    async def test_the_dormant_prompt_carries_that_todo_s_bounded_canvas(self) -> None:
        pool = _pool()
        doc = _doc()
        canvas = AsyncMock(return_value="canvas body text")
        health = AsyncMock(return_value="NEEDS_ATTENTION: blocked")
        with (
            patch(f"{MODULE}._read_canvas", canvas),
            patch(f"{MODULE}._health_check_verdict", health),
        ):
            outcome = await _health_check_dormant(doc, pool)

        assert outcome == "needs_attention"
        canvas.assert_awaited_once_with(doc)
        assert "Canvas:\ncanvas body text\n" in last_await(health).args[1]

    async def test_the_requeue_jitter_spans_ten_to_a_hundred_and_twenty_seconds(self) -> None:
        # The jitter exists to spread re-queued executions across the minutes
        # after a sweep; a zero lower bound would fire them all at once and a
        # wider upper bound would drift past the window the sweep reasons about.
        pool = _pool()
        now_before = datetime.now(UTC)
        with (
            patch(f"{MODULE}._read_canvas", AsyncMock(return_value="")),
            patch(
                f"{MODULE}._health_check_verdict",
                AsyncMock(return_value="EXECUTE: send the follow-up email"),
            ),
            patch(f"{MODULE}.schedule_execution", AsyncMock()) as schedule,
            patch(f"{MODULE}.todo_repository.update", AsyncMock()),
            patch(f"{MODULE}.record_todo_activity", AsyncMock()),
            patch(f"{MODULE}.random.randint", return_value=42) as randint,
        ):
            outcome = await _health_check_dormant(_doc(), pool)

        assert outcome == "requeued"
        randint.assert_called_once_with(10, 120)
        run_at = last_await(schedule).args[1]
        assert (
            now_before + timedelta(seconds=42)
            <= run_at
            <= datetime.now(UTC) + timedelta(seconds=42)
        )

    async def test_a_requeued_dormant_todo_cools_down_on_the_sweep_s_pool(self) -> None:
        # The pool is threaded from the sweep into the check purely so the
        # cooldown lands in Redis; losing it means the todo is re-processed on
        # the very next sweep, before its scheduled run has happened.
        with _sweep(
            list=[
                _doc(
                    id="31f060ffc4c020a70be53405",
                    activity_at=datetime.now(UTC) - timedelta(days=10),
                )
            ],
            health="EXECUTE: send the follow-up email",
        ) as (pool, mocks):
            summary = await maintenance_sweep_tracked_todos({})

        assert (
            summary == "archived:0 notified_expired:0 notified_overdue:0 requeued:1 digest_items:0"
        )
        mocks["schedule"].assert_awaited_once()
        pool.set.assert_awaited_once_with(
            "gaia_maintenance_notified:31f060ffc4c020a70be53405", "1", ex=SECONDS_PER_DAY
        )


@pytest.mark.unit
class TestCanvasBoundIsInclusive:
    async def test_a_canvas_of_exactly_the_bound_is_not_trimmed(self) -> None:
        # The bound is the largest canvas that still fits, not the first one that
        # doesn't: trimming at exactly the cap costs a character of real content
        # and stamps a "0 characters trimmed" marker on an untouched canvas.
        canvas = "z" * CANVAS_PROMPT_MAX_CHARS
        health = AsyncMock(return_value="NEEDS_ATTENTION: still stuck")
        with (
            patch(f"{MODULE}._read_canvas", AsyncMock(return_value=canvas)),
            patch(f"{MODULE}._health_check_verdict", health),
        ):
            await _health_check_dormant(_doc(), _pool())

        prompt = last_await(health).args[1]
        assert f"Canvas:\n{canvas}\n" in prompt
        assert "trimmed" not in prompt


def _thread(todo_id: str, **fields: object) -> TodoDocument:
    """Return an open mail-thread todo GAIA tracks, quiet unless fields say otherwise."""
    ref = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id=f"t-{todo_id}")
    return _doc(**{"id": todo_id, "labels": [ACTION_NEEDED_LABEL], "external_ref": ref, **fields})


async def test_the_strike_count_is_read_from_the_todos_own_key() -> None:
    stored = {"gaia_maintenance_strikes:t1": "1"}
    pool = _pool(get=AsyncMock(side_effect=stored.get))

    await _register_notification(pool, "t1")

    assert pool.set.await_args_list[0].args == ("gaia_maintenance_strikes:t1", "2")
