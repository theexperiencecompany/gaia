"""The code-written entries of a tracked todo's activity.md timeline: facts, never sentences."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.todos import ActivityActor, TodoActivityEvent, WaitingOn
from app.constants.workflows import WorkflowDelivery
from app.models.todo_models import TodoActivityEntry, TodoUpdate, TodoUpdateRequest
from app.services import todo_activity
from app.services.todo_activity import (
    activity_entries,
    activity_line,
    actor,
    agent_actor,
    record_field_changes,
    record_todo_activity,
    run_finished_marker,
    waiting_change_line,
)

pytestmark = pytest.mark.unit

_MOD = "app.services.todo_activity"
AT = datetime(2026, 9, 26, 4, 30, tzinfo=UTC)
_GAIA = agent_actor("00f7c88f-1d2c")


class TestActivityLine:
    def test_an_entry_is_a_stamped_dash_line_of_its_event_and_facts(self) -> None:
        line = activity_line(
            TodoActivityEvent.RUN_SKIPPED, {"reason": "chat_busy", "events": 2}, at=AT
        )

        assert line == "- 2026-09-26T04:30:00+00:00 [run_skipped] reason=chat_busy events=2"

    def test_a_fact_with_spaces_is_quoted_so_it_reads_back_whole(self) -> None:
        line = activity_line(TodoActivityEvent.COMPLETED, {"summary": "Sent the deck's v2"}, at=AT)

        assert line == "- 2026-09-26T04:30:00+00:00 [completed] summary='Sent the deck'\"'\"'s v2'"
        [entry] = activity_entries(line)
        assert entry.facts == {"summary": "Sent the deck's v2"}

    def test_a_fact_whose_value_holds_an_equals_sign_reads_back_whole(self) -> None:
        line = activity_line(TodoActivityEvent.MAINTENANCE, {"action": "set a=1 b=2"}, at=AT)

        [entry] = activity_entries(line)
        assert entry.facts == {"action": "set a=1 b=2"}
        [bare] = activity_entries(activity_line(TodoActivityEvent.MAINTENANCE, {"q": "x=1"}, at=AT))
        assert bare.facts == {"q": "x=1"}

    def test_an_entry_with_no_facts_has_no_trailing_space(self) -> None:
        assert activity_line(TodoActivityEvent.CREATED, at=AT).endswith("[created]")

    def test_an_unstamped_entry_is_stamped_now_in_utc(self) -> None:
        stamp = activity_line(TodoActivityEvent.CREATED).split(" ")[1]

        assert datetime.fromisoformat(stamp).utcoffset() == timedelta(0)


class TestActivityEntries:
    def test_each_line_reads_back_as_its_event_and_facts_or_as_text(self) -> None:
        log = (
            "- 2026-09-26T04:30:00+00:00 [retry_scheduled] attempt=2 of=3\n"
            "\n"
            "- Looked at the inbox; nothing new.\n"
            "- 2026-09-26T04:31:00+00:00 [scheduled] run at 2026-09-27T09:00:00, by GAIA\n"
            "- 2026-09-26T04:32:00+00:00 [reminder_issued] Reminder delivered.\n"
        )

        assert activity_entries(log) == [
            TodoActivityEntry(
                at=AT, event=TodoActivityEvent.RETRY_SCHEDULED, facts={"attempt": "2", "of": "3"}
            ),
            TodoActivityEntry(text="Looked at the inbox; nothing new."),
            TodoActivityEntry(
                at=AT + timedelta(minutes=1),
                event=TodoActivityEvent.SCHEDULED,
                text="run at 2026-09-27T09:00:00, by GAIA",
            ),
            TodoActivityEntry(
                text="2026-09-26T04:32:00+00:00 [reminder_issued] Reminder delivered."
            ),
        ]

    @pytest.mark.parametrize("log", [None, "", "\n\n"])
    def test_an_empty_log_has_no_entries(self, log: str | None) -> None:
        assert activity_entries(log) == []

    def test_an_entry_with_no_facts_reads_back_with_none(self) -> None:
        [entry] = activity_entries(activity_line(TodoActivityEvent.SCHEDULE_CLEARED, at=AT))

        assert entry == TodoActivityEntry(at=AT, event=TodoActivityEvent.SCHEDULE_CLEARED)


class TestRecordActivity:
    async def test_the_entry_is_appended_to_that_todos_activity(self) -> None:
        with patch(f"{_MOD}.append_activity", AsyncMock(return_value=True)) as append:
            recorded = await record_todo_activity(
                "t1", "u1", TodoActivityEvent.COMPLETED, {"by": "user"}
            )

        todo_id, user_id, line = append.await_args.args
        assert (recorded, todo_id, user_id) == (True, "t1", "u1")
        assert line.endswith(" [completed] by=user")

    async def test_a_failed_append_costs_the_entry_not_the_caller(self) -> None:
        with (
            patch(f"{_MOD}.append_activity", AsyncMock(side_effect=RuntimeError("db down"))),
            patch(f"{_MOD}.log") as log,
        ):
            assert await record_todo_activity("t1", "u1", TodoActivityEvent.COMPLETED) is False

        log.warning.assert_called_once_with(
            "tracked_todo.activity_append_failed",
            todo_id="t1",
            activity_event="completed",
            error_type="RuntimeError",
        )


class TestActors:
    def test_gaia_in_a_conversation_names_it(self) -> None:
        assert agent_actor("c1") == {"by": "gaia", "conversation": "c1"}

    def test_an_actor_with_no_conversation_is_just_who(self) -> None:
        assert actor(ActivityActor.USER) == {"by": "user"}


class TestRecordFieldChanges:
    async def _recorded(
        self, update: TodoUpdate | TodoUpdateRequest
    ) -> list[tuple[str, dict[str, str | int]]]:
        with patch(f"{_MOD}.record_todo_activity", AsyncMock(return_value=True)) as record:
            await record_field_changes("t1", "u1", update, by=_GAIA)
        assert {c.args[:2] for c in record.await_args_list} <= {("t1", "u1")}
        return [(c.args[2].value, dict(c.args[3])) for c in record.await_args_list]

    async def test_a_schedule_names_the_time_and_who_set_it(self) -> None:
        """Regression for 2026-09-26: a wrong todo was scheduled and nothing on it said so."""
        entries = await self._recorded(TodoUpdate(scheduled_at=AT))

        assert entries == [("scheduled", {"run_at": AT.isoformat(), **_GAIA})]

    async def test_clearing_each_field_is_recorded_as_cleared(self) -> None:
        update = TodoUpdate(scheduled_at=None, recurrence=None, expires_at=None, due_date=None)

        entries = await self._recorded(update)

        assert entries == [
            ("schedule_cleared", dict(_GAIA)),
            ("recurrence_changed", dict(_GAIA)),
            ("expiry_changed", dict(_GAIA)),
            ("due_date_changed", dict(_GAIA)),
        ]

    async def test_setting_each_field_records_its_value(self) -> None:
        update = TodoUpdate(recurrence="daily", expires_at=AT, due_date=AT)

        entries = await self._recorded(update)

        assert entries == [
            ("recurrence_changed", {"recurrence": "daily", **_GAIA}),
            ("expiry_changed", {"expires_at": AT.isoformat(), **_GAIA}),
            ("due_date_changed", {"due_date": AT.isoformat(), **_GAIA}),
        ]

    @pytest.mark.parametrize("delivery", list(WorkflowDelivery))
    async def test_a_delivery_change_records_the_setting(self, delivery: WorkflowDelivery) -> None:
        entries = await self._recorded(TodoUpdateRequest(delivery=delivery))

        assert entries == [("delivery_changed", {"delivery": delivery.value, **_GAIA})]

    async def test_a_delivery_setting_sent_as_null_records_nothing(self) -> None:
        """An explicit null leaves the setting as it was, so nothing changed."""
        assert await self._recorded(TodoUpdateRequest(delivery=None)) == []

    async def test_fields_the_update_did_not_set_record_nothing(self) -> None:
        assert await self._recorded(TodoUpdateRequest(title="renamed", priority=None)) == []


class TestRecentRunOutcomes:
    """What GAIA itself recorded about each run's message: the narrator's ground truth."""

    LOG = (
        "- 2026-11-06T05:30:00+00:00 [run_started] woken_by=schedule conversation=c1\n"
        "- 2026-11-06T05:31:00+00:00 [reminder_issued] Reminder delivered to Dhruv.\n"
        "- 2026-11-06T05:32:00+00:00 [run_finished] run=r1 outcome=silenced\n"
        "- 2026-11-06T06:32:00+00:00 [run_finished] run=r2 outcome=delivered platform=telegram\n"
        "- 2026-11-06T07:32:00+00:00 [run_finished] run=r3 outcome=delivered platform=telegram\n"
    )

    def test_only_gaias_finish_entries_count_never_a_runs_own_claim(self) -> None:
        outcomes = todo_activity.recent_run_outcomes(self.LOG, limit=5)

        assert len(outcomes) == 3
        assert not any("reminder_issued" in line for line in outcomes)

    def test_the_newest_come_last_and_the_limit_holds(self) -> None:
        outcomes = todo_activity.recent_run_outcomes(self.LOG, limit=2)

        assert [line.split(" run=", 1)[1][:2] for line in outcomes] == ["r2", "r3"]

    @pytest.mark.parametrize("log", [None, "", "- 2026-11-06T05:30:00+00:00 [run_started] x\n"])
    def test_a_todo_with_no_finished_run_has_none(self, log: str | None) -> None:
        assert todo_activity.recent_run_outcomes(log, limit=3) == []

    def test_a_runs_marker_finds_its_own_entry_and_no_other(self) -> None:
        assert run_finished_marker("r2") in self.LOG
        assert run_finished_marker("r") not in self.LOG


class TestWaitingChangeLine:
    def test_what_the_todo_now_waits_on_is_one_stamped_entry(self) -> None:
        line = waiting_change_line(TodoUpdate(waiting_on=WaitingOn.EVENT), by=_GAIA, at=AT)

        assert line == (
            "- 2026-09-26T04:30:00+00:00 [waiting_changed] waiting_on=event by=gaia "
            "conversation=00f7c88f-1d2c"
        )

    def test_clearing_what_it_waits_on_is_recorded(self) -> None:
        line = waiting_change_line(TodoUpdate(waiting_on=None), by=actor(ActivityActor.USER), at=AT)

        assert line == "- 2026-09-26T04:30:00+00:00 [waiting_changed] by=user"

    def test_an_update_that_sets_no_waiting_field_records_nothing(self) -> None:
        assert waiting_change_line(TodoUpdate(title="renamed"), by=_GAIA, at=AT) is None
