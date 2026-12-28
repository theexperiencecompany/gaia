"""The code-written entries of a tracked todo's activity.md timeline: facts, never sentences."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, call, patch

import pytest
import time_machine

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
    run_finished_markers,
    run_finished_recorded,
    waiting_change_line,
)
from tests.helpers import last_await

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

    @pytest.mark.parametrize(
        "value",
        ["too pricey\nplease revise", 'say "no"', "Sent the deck's v2", "a=1 b=2", "\\path"],
        ids=["newline", "double-quotes", "apostrophe", "equals-signs", "backslash"],
    )
    def test_any_value_stays_on_one_line_and_reads_back_whole(self, value: str) -> None:
        """Feedback with a line break once split its entry, and the whole canvas failed to load."""
        line = activity_line(TodoActivityEvent.APPROVAL_DENIED, {"feedback": value}, at=AT)

        assert "\n" not in line
        [entry] = activity_entries(line)
        assert entry.facts == {"feedback": value}

    def test_a_fact_with_spaces_is_quoted_so_it_reads_back_whole(self) -> None:
        line = activity_line(TodoActivityEvent.COMPLETED, {"summary": "Sent the deck's v2"}, at=AT)

        assert line == '- 2026-09-26T04:30:00+00:00 [completed] summary="Sent the deck\'s v2"'
        [entry] = activity_entries(line)
        assert entry.facts == {"summary": "Sent the deck's v2"}

    def test_a_fact_whose_value_holds_an_equals_sign_reads_back_whole(self) -> None:
        line = activity_line(TodoActivityEvent.MAINTENANCE, {"action": "set a=1 b=2"}, at=AT)

        [entry] = activity_entries(line)
        assert entry.facts == {"action": "set a=1 b=2"}
        [bare] = activity_entries(activity_line(TodoActivityEvent.MAINTENANCE, {"q": "x=1"}, at=AT))
        assert bare.facts == {"q": "x=1"}

    def test_a_legacy_quoted_detail_that_is_not_json_stays_text(self) -> None:
        """Regression: a summary like path="C:\\work" failed the whole canvas, not just its entry."""
        line = '- 2026-09-26T04:30:00+00:00 [completed] path="C:\\work"'

        [entry] = activity_entries(line)

        assert entry.facts == {}
        assert entry.text is not None and "C:\\work" in entry.text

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

    @pytest.mark.parametrize(
        "line",
        [
            "- 2026-09-26T04:30:00+00:00 [completed] Sent the deck's v2",
            '- 2026-09-26T04:30:00+00:00 [completed] said "yes',
        ],
        ids=["unbalanced-apostrophe", "unbalanced-quote"],
    )
    def test_an_entry_from_before_facts_reads_back_as_its_text(self, line: str) -> None:
        """A summary with an apostrophe, written before entries were facts, once broke the canvas read."""
        [entry] = activity_entries(line)

        assert (entry.event, entry.facts, entry.text) == (
            TodoActivityEvent.COMPLETED,
            {},
            line.split("[completed] ", 1)[1],
        )

    def test_a_line_shaped_like_an_entry_with_no_real_time_is_text(self) -> None:
        line = "- yesterday-ish [completed] wrapped it up"

        assert activity_entries(line) == [TodoActivityEntry(text=line.removeprefix("- "))]

    @pytest.mark.parametrize("log", [None, "", "\n\n"])
    def test_an_empty_log_has_no_entries(self, log: str | None) -> None:
        assert activity_entries(log) == []

    def test_an_entry_with_no_facts_reads_back_with_none(self) -> None:
        [entry] = activity_entries(activity_line(TodoActivityEvent.SCHEDULE_CLEARED, at=AT))

        assert entry == TodoActivityEntry(at=AT, event=TodoActivityEvent.SCHEDULE_CLEARED)


class TestRecordActivity:
    async def test_the_entry_is_appended_to_that_todos_activity(self) -> None:
        with patch(f"{_MOD}.append_activity", AsyncMock(return_value=True)) as append:
            with patch(f"{_MOD}.record_run_event", AsyncMock()) as told:
                recorded = await record_todo_activity(
                    "t1", "u1", TodoActivityEvent.COMPLETED, {"by": "user"}
                )
                await record_todo_activity("t1", "u1", TodoActivityEvent.CREATED)

        todo_id, user_id, line = append.await_args_list[0].args
        assert (recorded, todo_id, user_id) == (True, "t1", "u1")
        assert line.endswith(" [completed] by=user")
        assert told.await_args_list == [
            call("t1", "u1", TodoActivityEvent.COMPLETED, {"by": "user"}),
            call("t1", "u1", TodoActivityEvent.CREATED, {}),
        ]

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
        assert run_finished_recorded(self.LOG, "r2")
        assert not run_finished_recorded(self.LOG, "r")

    def test_a_finish_written_in_the_older_sentence_form_is_found_too(self) -> None:
        """A finish job re-run across the deploy that changed the form once wrote a second entry."""
        old = "- 2026-11-06T05:32:00+00:00 [run_finished] run r1: result sent on telegram\n"

        assert run_finished_recorded(old, "r1")
        assert not run_finished_recorded(old, "r10")
        assert not run_finished_recorded(None, "r1")

    async def test_recording_a_finish_names_both_forms_so_neither_is_doubled(self) -> None:
        with (
            patch(f"{_MOD}.append_activity", AsyncMock(return_value=True)) as append,
            time_machine.travel(AT, tick=False),
        ):
            await todo_activity.record_run_finished("t1", "u1", "r1", "outcome=delivered")

        assert last_await(append).args == (
            "t1",
            "u1",
            "- 2026-09-26T04:30:00+00:00 [run_finished] run=r1 outcome=delivered",
        )
        assert last_await(append).kwargs == {"once": run_finished_markers("r1")}
        assert run_finished_markers("r1") == (
            "[run_finished] run=r1 ",
            "[run_finished] run r1:",
        )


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


async def test_a_finish_with_no_facts_ends_without_a_trailing_space() -> None:
    with (
        patch(f"{_MOD}.append_activity", AsyncMock(return_value=True)) as append,
        time_machine.travel(AT, tick=False),
    ):
        await todo_activity.record_run_finished("t1", "u1", "r1", "")

    assert last_await(append).args[2] == "- 2026-09-26T04:30:00+00:00 [run_finished] run=r1"
