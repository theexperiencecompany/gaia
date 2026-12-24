"""Holding a playbook to the runs it was written from: what is refused, in which words, and what is let be."""

from collections.abc import Sequence
from datetime import UTC, datetime
import json
from unittest.mock import AsyncMock, patch

import pytest

from app.models.playbook_models import (
    ForEachStep,
    PickStep,
    PlaybookBody,
    PlaybookRefusal,
    PlaybookStep,
    ToolStep,
)
from app.models.workflow_execution_models import RECORD_CUT_MARKER, RecordedCall
from app.services.workflow.playbook import covering
from app.services.workflow.playbook.covering import ShownRun, problems_across, run_problems
from app.services.workflow.playbook.evaluator import PlaybookUser
from app.services.workflow.playbook.record import record_entries

MODULE = "app.services.workflow.playbook.covering"
ADA = PlaybookUser(email="ada@acme.com", name="Ada", timezone="UTC")
TUESDAY = datetime(2026, 12, 1, 9, tzinfo=UTC)
ORDERS = {"found": [{"id": "o-10"}, {"id": "o-11"}], "until": "c-77", "sheet": "week 49"}
NEVER_CALLED = "Give the step a when, or leave it out if it is chance"


def _call(tool: str, result: object = None, **args: object) -> RecordedCall:
    digest = result if isinstance(result, str) else json.dumps(result or {"ok": True})
    return RecordedCall(tool_name=tool, args=dict(args), result_digest=digest)


def _fetched(result: object = ORDERS) -> RecordedCall:
    return _call("FETCH", result, query="new")


def _run(calls: Sequence[RecordedCall], words: str = "Log the new orders") -> ShownRun:
    return ShownRun(
        name="run1", words=words, started=TUESDAY, entries=record_entries(calls, (), run="run1.")
    )


def _told(steps: Sequence[PlaybookStep], *calls: RecordedCall, words: str = "") -> list[str]:
    """Return each refusal as where it is and what it says, without the run's name."""
    issues = run_problems(PlaybookBody(description="d", steps=list(steps)), _run(calls, words), ADA)
    assert {issue.kind for issue in issues} <= {PlaybookRefusal.RUN_NOT_COVERED}
    assert all(issue.problem.startswith("run1: ") for issue in issues)
    return [f"{issue.where}| {issue.problem.removeprefix('run1: ')}" for issue in issues]


def _step(tool: str, step_id: str = "", when: object = None, **args: object) -> ToolStep:
    return ToolStep.model_validate({"id": step_id, "tool": tool, "args": args, "when": when})


FETCH = _step("FETCH", "orders", query="new")


def _each(
    source: object = "$steps.orders.found", max_items: int = 5, step_id: str = "", **args: object
) -> ForEachStep:
    return ForEachStep.model_validate(
        {
            "id": step_id,
            "tool": "ADD",
            "args": args or {"order": "$item.id"},
            "for_each": source,
            "max_items": max_items,
        }
    )


class TestOneCall:
    def test_a_playbook_that_makes_the_runs_own_calls_holds(self) -> None:
        steps = [FETCH, _step("NOTE", text="$steps.orders.until", to="$user.email")]

        assert _told(steps, _fetched(), _call("NOTE", text="c-77", to="ada@acme.com")) == []

    def test_a_value_that_would_be_another_is_told_with_both(self) -> None:
        steps = [FETCH, _step("NOTE", "note", text="$steps.orders.until", to="$user.email")]

        assert _told(steps, _fetched(), _call("NOTE", text="c-78", to="bob@acme.com")) == [
            "note| text would be 'c-77', but the run sent 'c-78'",
            "note| to would be 'ada@acme.com', but the run sent 'bob@acme.com'",
        ]

    def test_a_number_and_its_text_are_the_same_thing_sent(self) -> None:
        steps = [_step("FETCH", "orders"), _step("NOTE", text="$steps.orders.count")]

        assert _told(steps, _call("FETCH", {"count": 7}), _call("NOTE", text="7")) == []

    def test_a_whole_value_where_a_part_belongs_says_to_ask_for_it(self) -> None:
        steps = [FETCH, _step("NOTE", text="$steps.orders.sheet")]

        assert _told(steps, _fetched(), _call("NOTE", text="49")) == [
            "NOTE| text would be 'week 49', but the run sent '49'. "
            "Ask for the part that belongs there"
        ]

    def test_a_field_the_result_did_not_have_is_told_in_the_replays_words(self) -> None:
        steps = [FETCH, _step("NOTE", text="$steps.orders.total")]

        [told] = _told(steps, _fetched(), _call("NOTE", text="2"))

        assert told.startswith("NOTE| $steps.orders.total")

    def test_what_a_model_writes_and_what_only_the_event_knows_are_let_be(self) -> None:
        steps = [
            _step("NOTE", text={"$ask": "Say hello"}, by="$trigger.trigger_data.who", at="$now")
        ]

        assert _told(steps, _call("NOTE", text="Hi!", by="Dana", at="yesterday")) == []

    def test_the_arguments_after_one_that_is_let_be_are_still_read(self) -> None:
        steps = [
            FETCH,
            _step(
                "NOTE",
                "note",
                text={"$ask": "Say hello and name $steps.orders.sheet"},
                kind="plain",
                by="$trigger.trigger_data.who",
                rows=[["a", "$steps.orders.until"], ["$steps.orders.sheet"]],
            ),
        ]
        sent = {
            "text": "Hi, it is 2026-12-02",
            "kind": "plain",
            "by": "Dana",
            "rows": [["a", "c-77"], ["week 50"]],
        }

        assert _told(steps, _fetched(), _call("NOTE", None, **sent)) == [
            "note| rows.1.0 would be 'week 49', but the run sent 'week 50'"
        ]

    @pytest.mark.parametrize("nothing", [None, ""])
    def test_an_argument_the_run_left_out_was_sent_empty(self, nothing: str | None) -> None:
        steps = [FETCH, _step("NOTE", "note", text="$steps.orders.note")]

        assert _told(steps, _fetched({"note": nothing, "until": "c"}), _call("NOTE")) == []

    def test_a_step_through_execute_is_the_tool_it_runs(self) -> None:
        through = _step(
            "execute", "note", tool_name="NOTE", data={"text": "$steps.orders.until"}, account="a"
        )

        assert _told([FETCH, through], _fetched(), _call("NOTE", text="c-78")) == [
            "note| text would be 'c-77', but the run sent 'c-78'"
        ]

    def test_what_a_choice_decides_is_let_be(self) -> None:
        pick = PickStep.model_validate(
            {"id": "which", "pick": {"$ask": "Which team?"}, "options": ["web", "phone"]}
        )
        steps = [pick, _step("NOTE", team="$steps.which.choice.name", at="$steps.which.choice")]

        assert _told(steps, _call("NOTE", team="phone", at="web")) == []

    def test_each_step_takes_the_call_it_comes_nearest_to(self) -> None:
        steps = [
            _step("FETCH", "new", kind="new"),
            _step("FETCH", "old", kind="old"),
            _step("NOTE", text="$steps.new.id then $steps.old.id"),
        ]

        assert (
            _told(
                steps,
                _call("FETCH", {"id": "o-1"}, kind="old"),
                _call("FETCH", {"id": "n-1"}, kind="new"),
                _call("NOTE", text="n-1 then o-1"),
            )
            == []
        )

    def test_a_call_that_failed_was_not_made(self) -> None:
        failed = _fetched().model_copy(update={"failed": True})

        assert _told([FETCH], failed) == [f"orders| never called FETCH. {NEVER_CALLED}"]


class TestWhen:
    HAS_ORDERS = "$steps.orders.found"

    @pytest.mark.parametrize(
        ("orders", "was_made", "told"),
        [
            pytest.param([{"id": "1"}], True, [], id="holds and made"),
            pytest.param([], False, [], id="does not hold and not made"),
            pytest.param(
                [{"id": "1"}],
                False,
                ["note| its when holds, but the run did not make NOTE"],
                id="holds and not made",
            ),
            pytest.param(
                [],
                True,
                ["note| its when does not hold, but the run made NOTE"],
                id="does not hold and made",
            ),
        ],
    )
    def test_a_step_with_a_when_was_made_just_when_it_holds(
        self, orders: list[object], was_made: bool, told: list[str]
    ) -> None:
        steps = [FETCH, _step("NOTE", "note", when=self.HAS_ORDERS, text="hi")]
        made = [_call("NOTE", text="hi")] if was_made else []

        assert _told(steps, _fetched({"found": orders, "until": "c"}), *made) == told

    @pytest.mark.parametrize("when", ["$trigger.trigger_data.urgent", {"$ask": "Is it urgent?"}])
    @pytest.mark.parametrize("was_made", [True, False])
    def test_a_when_no_record_can_answer_is_not_judged(self, when: object, was_made: bool) -> None:
        made = [_call("NOTE", text="hi")] if was_made else []

        assert _told([_step("NOTE", "note", when=when, text="hi")], *made) == []

    def test_a_when_on_a_field_that_was_not_there_is_refused_for_that(self) -> None:
        steps = [FETCH, _step("NOTE", "note", when="$steps.orders.total", text="hi")]

        [told] = _told(steps, _fetched(), _call("NOTE", text="hi"))

        assert told.startswith("note| $steps.orders.total")

    def test_what_reads_a_step_that_did_not_run_does_not_run_either(self) -> None:
        steps = [
            FETCH,
            _step("OPEN", "opened", when=self.HAS_ORDERS, first="$steps.orders.until"),
            _step("PRINT", "printed", page="$steps.opened.page"),
            _step("NOTE", "note", text="$steps.printed.where"),
        ]

        assert _told(steps, _fetched({"found": [], "until": "c"})) == []


class TestForEach:
    MADE = (_call("ADD", order="o-11"), _call("ADD", order="o-10"))

    def test_a_call_for_each_thing_found_holds_in_any_order(self) -> None:
        assert _told([FETCH, _each(max_items=2)], _fetched(), *self.MADE) == []

    def test_more_calls_than_a_replay_would_make_are_refused(self) -> None:
        assert _told([FETCH, _each(max_items=1)], _fetched(), *self.MADE) == [
            "ADD| made it 2 times, over max_items"
        ]

    def test_a_thing_the_run_passed_over_is_refused(self) -> None:
        assert _told([FETCH, _each()], _fetched(), self.MADE[0]) == [
            "ADD| $steps.orders.found held 1 more than the 1 the run made ADD for. "
            "Say which ones with an ask in for_each"
        ]

    def test_a_call_for_something_that_was_not_found_is_refused(self) -> None:
        assert _told([FETCH, _each()], _fetched(), *self.MADE, _call("ADD", order="o-12")) == [
            "ADD| $steps.orders.found held 2, but the run made ADD for 3"
        ]

    def test_the_nearest_thing_is_the_one_a_call_is_told_apart_from(self) -> None:
        step = _each(order="$item.id", sheet="$steps.orders.sheet")

        assert _told(
            [FETCH, step],
            _fetched(),
            _call("ADD", order="o-11", sheet="week 50"),
            _call("ADD", order="o-10", sheet="week 49"),
        ) == ["ADD| sheet would be 'week 49', but the run sent 'week 50'"]

    def test_things_the_record_cannot_tell_apart_are_let_be(self) -> None:
        step = _each(text={"$ask": "Thank them"})

        assert (
            _told([FETCH, step], _fetched(), _call("ADD", text="Hi"), _call("ADD", text="Ho")) == []
        )

    def test_a_list_a_model_names_is_not_counted_and_a_difference_is_told_once(self) -> None:
        named = {"$ask": "Which ones are urgent?"}
        step = _each(named, order="$item", sheet="$steps.orders.sheet")

        def told(sheet: str) -> list[str]:
            return _told(
                [FETCH, step],
                _fetched(),
                _call("ADD", order="o-10", sheet=sheet),
                _call("ADD", order="o-99", sheet=sheet),
            )

        assert told("week 49") == []
        assert told("week 50") == ["ADD| sheet would be 'week 49', but the run sent 'week 50'"]

    def test_what_is_not_a_list_is_refused(self) -> None:
        assert _told([FETCH, _each("$steps.orders.until")], _fetched()) == [
            "ADD| $steps.orders.until is str, not a list"
        ]

    def test_a_list_that_was_null_was_nothing_to_do(self) -> None:
        assert _told([FETCH, _each()], _fetched({"found": None, "until": "c"})) == []

    def test_a_list_that_was_not_there_is_refused_once(self) -> None:
        [told] = _told([FETCH, _each("$steps.orders.rows")], _fetched(), *self.MADE)

        assert told.startswith("ADD| $steps.orders.rows")

    def test_a_later_step_reads_what_every_call_returned(self) -> None:
        steps = [FETCH, _each(step_id="rows"), _step("NOTE", text="row $steps.rows.1.row")]
        made = [_call("ADD", {"row": n}, order=f"o-1{n}") for n in (0, 1)]

        assert _told(steps, _fetched(), *made, _call("NOTE", text="row 1")) == []


class TestAResultCutToFitTheRecord:
    CUT = json.dumps(
        {"found": [{"id": "o-10"}], "note": f"abc{RECORD_CUT_MARKER}"}, ensure_ascii=False
    )

    def test_what_may_have_been_cut_off_is_not_held_against_a_step(self) -> None:
        steps = [
            FETCH,
            _each(),
            _step("NOTE", text="$steps.orders.until", more="$steps.orders.note"),
        ]

        assert (
            _told(
                steps,
                _fetched(self.CUT),
                _call("ADD", order="o-10"),
                _call("ADD", order="o-11"),
                _call("NOTE", text="c-77", more="abcdef"),
            )
            == []
        )

    def test_a_result_that_fills_the_record_may_have_lost_its_end(self) -> None:
        full = {"found": [{"id": f"order-{n:05}"} for n in range(5000)]}
        digest = json.dumps(full)[: covering.RESULT_DIGEST_MAX_CHARS - 10]
        kept = digest[: digest.rindex("}") + 1] + "]}"

        assert _told([FETCH, _each()], _fetched(kept), _call("ADD", order="order-90000")) == []

    def test_a_result_is_whole_up_to_three_quarters_of_what_the_record_holds(self) -> None:
        edge = covering.RESULT_DIGEST_MAX_CHARS * 3 // 4
        rows = json.dumps({"found": [{"id": "o-10"}, {"id": "o-11"}], "pad": ""})

        def told(length: int) -> list[str]:
            padded = rows.replace('"pad": ""', f'"pad": "{"x" * (length - len(rows))}"')
            assert len(padded) == length
            return _told([FETCH, _each()], _fetched(padded), _call("ADD", order="o-10"))

        assert len(told(edge)) == 1
        assert told(edge + 1) == []

    def test_a_result_kept_whole_is_held_against_it(self) -> None:
        steps = [_step("OTHER", "other"), FETCH, _each()]

        assert _told(
            steps, _call("OTHER", f"cut{RECORD_CUT_MARKER}"), _fetched(), _call("ADD", order="o-10")
        ) == [
            "ADD| $steps.orders.found held 1 more than the 1 the run made ADD for. "
            "Say which ones with an ask in for_each"
        ]


class TestAFixedValue:
    """A value the step always sends is wrong only where the run's own belonged to its day."""

    @staticmethod
    def _told(
        sent: object, *before: RecordedCall, fixed: object = "other", words: str = ""
    ) -> bool:
        told = _told(
            [_step("NOTE", "note", text=fixed)], *before, _call("NOTE", text=sent), words=words
        )
        if told:
            assert told == [
                f"note| text would always be {fixed!r}, but the run sent {sent!r}: it changes per "
                "run, so put it in vary"
            ]
        return bool(told)

    @pytest.mark.parametrize("sent", ["2026-12-02", "after:2026/12/02 is:unread"])
    def test_a_date_belongs_to_its_day(self, sent: str) -> None:
        assert self._told(sent)
        assert self._told(sent, words=f"Since {sent}")

    @pytest.mark.parametrize("sent", [50, "asc", "a style of its own"])
    def test_a_choice_nothing_returned_is_the_agents_own(self, sent: object) -> None:
        assert not self._told(sent, _fetched())

    @pytest.mark.parametrize(
        "result",
        [
            {"rows": [{"n": "INV1042"}]},
            {"rows": [["x", {"n": 1042}]]},
            "Next is INV1042.",
        ],
    )
    def test_a_value_an_earlier_call_returned_belongs_to_its_day(self, result: object) -> None:
        assert self._told("1042", _call("READ", result))

    def test_a_word_an_earlier_call_returned_belongs_to_its_day(self) -> None:
        assert self._told("Dana", _call("READ", {"summary": "Call with Dana, then lunch"}))

    @pytest.mark.parametrize(
        "result", [{"Dana": 1}, {"summary": "Danas"}, {"summary": "MyDana"}, {"summary": "dana"}]
    )
    def test_a_word_is_not_found_in_a_name_of_a_field_or_in_another_word(
        self, result: object
    ) -> None:
        assert not self._told("Dana", _call("READ", result))

    def test_a_word_of_the_task_itself_is_the_same_every_day(self) -> None:
        before = _call("READ", {"summary": "Call with Dana"})

        assert not self._told("Dana", before, words="Remind Dana of the call")
        assert self._told("Dana", before, words="Remind them of the call")

    def test_only_what_came_before_the_call_can_be_where_a_value_is_from(self) -> None:
        told = _told(
            [_step("NOTE", "note", text="Report A"), _step("READ")],
            _call("NOTE", {"title": "Report B"}, text="Report B"),
            _call("READ", {"title": "Report B"}),
        )

        assert told == []


class TestAllTheRuns:
    @staticmethod
    async def _told(
        steps: Sequence[PlaybookStep], *runs: Sequence[RecordedCall]
    ) -> list[tuple[PlaybookRefusal, str, str]]:
        resolve = AsyncMock(side_effect=lambda user_id, name: (user_id, name))
        reads = AsyncMock(side_effect=lambda resolved: resolved == ("u1", "FETCH"))
        with patch(f"{MODULE}.resolve_tool", resolve), patch(f"{MODULE}.reads_only", reads):
            issues = await problems_across(
                PlaybookBody(description="d", steps=list(steps)),
                [_run(calls) for calls in runs],
                "u1",
            )
        return [(issue.kind, issue.where, issue.problem) for issue in issues]

    async def test_a_read_that_never_found_anything_shows_nothing(self) -> None:
        nothing = _fetched({"found": []})

        assert await self._told([FETCH], [nothing], [nothing]) == [
            (
                PlaybookRefusal.EMPTY_RESULT,
                "steps",
                "FETCH found nothing in any of these runs, so they do not show what the task does "
                "with a find. It is not worth it yet",
            )
        ]
        assert await self._told([FETCH], [nothing], [_fetched()]) == []

    async def test_a_read_no_step_makes_may_be_left_out(self) -> None:
        assert await self._told([_step("NOTE")], [_fetched({"found": []}), _call("NOTE")]) == []

    async def test_a_change_that_returns_nothing_is_not_a_look_that_found_nothing(self) -> None:
        assert await self._told([_step("NOTE")], [_call("NOTE", {"ok": True})]) == []

    async def test_what_most_runs_changed_may_not_be_left_out(self) -> None:
        did, did_not = [_fetched(), _call("NOTE")], [_fetched()]

        assert await self._told([FETCH], did, did, did_not) == [
            (
                PlaybookRefusal.DROPS_ACTION,
                "steps",
                "NOTE changed something in 2 of 3 runs and no step does it",
            )
        ]
        assert await self._told([FETCH], did, did_not) == []

    async def test_a_choice_is_not_a_call(self) -> None:
        pick = PickStep.model_validate({"id": "NOTE", "pick": {"$ask": "Which?"}})

        assert [kind for kind, *_ in await self._told([pick, FETCH], [_call("NOTE")])] == [
            PlaybookRefusal.DROPS_ACTION
        ]
