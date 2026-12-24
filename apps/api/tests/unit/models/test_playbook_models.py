"""Unit tests for app.models.playbook_models — the inline $ask slot.

The slot key is the address a written value is looked up by: the runner lists
it to the model that fills it and the evaluator substitutes by it, so a key
derived differently on either side is a hole reaching a real tool. The input
models are the tool boundary, lenient where a stray key is harmless and strict
exactly where silence would store less than the author wrote.
"""

from typing import Any

from pydantic import TypeAdapter, ValidationError
import pytest

from app.models.playbook_models import (
    DEFAULT_ASK_MAX_TOKENS,
    AskSlot,
    ForEachStep,
    PickStep,
    PlaybookAskAnswer,
    PlaybookStep,
    TimeSlot,
    ToolStep,
    ask_slots,
    walk_ask_slots,
    walk_time_slots,
)


class TestAskSlotKeys:
    """The key one slot answers to.

    The runner lists these keys to the model that writes the values and the
    evaluator substitutes by the same key. A key derived differently on either
    side is a slot that is written and never substituted, so the raw slot dict
    reaches a real tool.
    """

    def test_a_nested_argument_path_is_spelled_out_from_the_step_id(self) -> None:
        steps = [
            ToolStep(
                id="send",
                tool="send_mail",
                args={"body": [{"text": {"$ask": "the opening line"}}]},
            )
        ]

        located = ask_slots(steps)

        assert [item.key for item in located] == ["send.body.0.text"]
        assert located[0].slot.prompt == "the opening line"

    def test_a_step_without_an_id_is_addressed_by_its_tool_name(self) -> None:
        steps = [ToolStep(tool="web_search_tool", args={"query_text": {"$ask": "what to look up"}})]

        assert [item.key for item in ask_slots(steps)] == ["web_search_tool.query_text"]

    def test_slots_come_back_in_execution_order(self) -> None:
        steps: list[PlaybookStep] = [
            ToolStep(id="first", tool="a", args={"x": {"$ask": "one"}}),
            ToolStep(id="second", tool="b", args={"y": {"$ask": "two"}}),
            ToolStep(id="third", tool="c", args={"z": {"$ask": "three"}}),
        ]

        assert [item.key for item in ask_slots(steps)] == ["first.x", "second.y", "third.z"]


class TestAskSlot:
    def test_the_prompt_is_read_from_the_dollar_ask_key(self) -> None:
        assert AskSlot.model_validate({"$ask": "what to write"}).prompt == "what to write"
        assert AskSlot.model_validate({"$ask": "what to write"}).max_tokens == (
            DEFAULT_ASK_MAX_TOKENS
        )

    @pytest.mark.parametrize(
        "value",
        [
            {"$ask": "what to write", "uses": ["agenda"]},
            {"$ask": "what to write", "prompt": "again"},
            {"$ask": ""},
            {"$ask": "what to write", "max_tokens": 0},
            {"$ask": "what to write", "max_tokens": 8193},
        ],
        ids=["legacy-uses", "aliased-name", "empty-prompt", "zero-budget", "over-budget"],
    )
    def test_a_slot_that_is_not_exactly_a_prompt_and_a_budget_is_refused(
        self, value: dict[str, Any]
    ) -> None:
        """The budget bound keeps one replay from turning into an unbounded generation."""
        with pytest.raises(ValidationError):
            AskSlot.model_validate(value)


@pytest.mark.unit
class TestForEachSourceShape:
    """A loop source is the whole value: one placeholder or one ask slot."""

    def test_a_loop_source_woven_into_prose_is_refused_with_the_reason(self) -> None:
        with pytest.raises(ValidationError) as raised:
            ForEachStep(id="s", tool="t", args={}, for_each="overdue-$steps.list", max_items=2)
        assert (
            "for_each must be the whole value, either one placeholder naming a list "
            "($steps.<step_id>.<field>) or an $ask slot, but it is 'overdue-$steps.list'; a "
            "placeholder inside a longer string resolves to text, and text is not a list"
        ) in str(raised.value)


@pytest.mark.unit
class TestStoredDocuments:
    def test_an_ask_source_is_stored_without_its_defaults(self) -> None:
        step = ForEachStep(
            id="s",
            tool="t",
            args={},
            for_each=AskSlot.model_validate({"$ask": "pick the overdue ones"}),
            max_items=2,
        )
        assert step.to_document()["for_each"] == {"$ask": "pick the overdue ones"}

    def test_the_old_single_models_nulls_are_refused(self) -> None:
        """The transfer strips them; a read never coerces a shape only the old store held."""
        stored = {"id": "agenda", "tool": "list_events", "args": {}, "handoff": None, "steps": []}
        with pytest.raises(ValidationError, match="handoff"):
            TypeAdapter(PlaybookStep).validate_python(stored)

    @pytest.mark.parametrize(
        "stored",
        [
            {"id": "h", "handoff": "gmail", "steps": [{"id": "f", "tool": "GMAIL_FETCH_EMAILS"}]},
            {"id": "h", "tool": "GMAIL_FETCH_EMAILS", "handoff": "gmail"},
        ],
        ids=["handoff-step", "tool-with-handoff"],
    )
    def test_a_stored_handoff_step_is_refused(self, stored: dict[str, Any]) -> None:
        """No compat read: the flatten migration rewrites these before the deploy."""
        with pytest.raises(ValidationError, match="handoff"):
            TypeAdapter(PlaybookStep).validate_python(stored)

    def test_a_step_that_is_already_a_model_passes_through(self) -> None:
        step = ToolStep(id="agenda", tool="list_events", args={})
        assert TypeAdapter(PlaybookStep).validate_python(step) is step


@pytest.mark.unit
class TestTimeSlot:
    @pytest.mark.parametrize("placeholder", ["$now", " $today + 1d 09:00 ", "$now - 2h"])
    def test_a_time_root_with_an_optional_offset_and_clock_is_a_time(
        self, placeholder: str
    ) -> None:
        slot = TimeSlot.model_validate({"$time": placeholder, "format": "%Y"})
        assert slot.placeholder == placeholder.strip()

    @pytest.mark.parametrize("placeholder", ["$trigger", "$trigger.when", "$now.hour", "hello"])
    def test_anything_else_is_refused_with_the_grammar(self, placeholder: str) -> None:
        with pytest.raises(ValidationError) as raised:
            TimeSlot.model_validate({"$time": placeholder, "format": "%Y"})
        assert (
            "$time takes one time placeholder ($now or $today, with an optional offset and "
            f"clock such as $today + 1d 09:00), not {placeholder!r}"
        ) in str(raised.value)

    def test_a_layout_has_to_carry_a_field(self) -> None:
        with pytest.raises(ValidationError) as raised:
            TimeSlot.model_validate({"$time": "$now", "format": "year"})
        assert "format 'year' carries no strftime field" in str(raised.value)

    def test_a_time_slot_is_a_leaf_for_the_ask_walk(self) -> None:
        assert list(walk_ask_slots({"$time": {"$ask": "when"}, "format": "%Y"})) == []


@pytest.mark.unit
class TestAskAnswerKinds:
    @pytest.mark.parametrize(
        "answer",
        [{"name": "mail.body"}, {"name": "mail.body", "text": "hi", "items": ["a"]}],
        ids=["neither", "both"],
    )
    def test_an_answer_is_text_or_items_never_both_or_neither(self, answer: dict[str, Any]) -> None:
        with pytest.raises(ValidationError) as raised:
            PlaybookAskAnswer.model_validate(answer)
        assert (
            "mail.body: answer with text, or with items for a for_each slot, not both and "
            "not neither"
        ) in str(raised.value)


@pytest.mark.unit
class TestWalkTimeSlots:
    def test_every_time_slot_is_found_with_the_path_that_addresses_it(self) -> None:
        whole = {"$time": "$now", "format": "%Y"}
        nested = {"$time": "$today", "format": "%d"}

        assert list(walk_time_slots(whole)) == [((), whole)]
        assert list(walk_time_slots({"window": ["first", nested]})) == [(("window", 1), nested)]

    def test_an_ask_slot_is_a_leaf_and_plain_values_hold_none(self) -> None:
        prompt_naming_a_time = {"$ask": {"$time": "$now", "format": "%Y"}}

        assert list(walk_time_slots(prompt_naming_a_time)) == []
        assert list(walk_time_slots(["text", 3, {"plain": "value"}])) == []


class TestWhatAStepWaitsOn:
    """A step runs only when one whole value is there, or when a yes-or-no question says so."""

    @pytest.mark.parametrize(
        "when",
        ["$steps.mail.id", "$trigger.trigger_data.urgent", "$last_run.GMAIL_FETCH_EMAILS.id"],
    )
    def test_any_result_a_step_can_read_may_be_waited_on(self, when: str) -> None:
        assert ToolStep(tool="NOTE", when=when).when == when

    @pytest.mark.parametrize("when", ["$now.date", "if $steps.mail.id", "urgent", ""])
    def test_anything_else_is_refused_with_how_to_say_it(self, when: str) -> None:
        with pytest.raises(ValidationError) as refused:
            ToolStep(tool="NOTE", when=when)
        [error] = refused.value.errors()
        assert error["msg"] == (
            "Value error, when must be the whole value, either one placeholder naming a result to "
            f"look for ($steps.<step_id>.<field>) or a yes-or-no $ask, but it is {when!r}"
        )

    def test_a_question_is_stored_as_it_was_asked(self) -> None:
        step = ToolStep.model_validate({"tool": "NOTE", "when": {"$ask": "Is it urgent?"}})
        assert step.to_document()["when"] == {"$ask": "Is it urgent?"}


class TestWhatAChoiceIsMadeFrom:
    @pytest.mark.parametrize("options", ["everyone", "the $steps.mail.senders", "$"])
    def test_words_that_name_no_list_are_refused(self, options: str) -> None:
        with pytest.raises(ValidationError) as refused:
            PickStep.model_validate({"id": "who", "pick": {"$ask": "Whom?"}, "options": options})
        [error] = refused.value.errors()
        assert error["msg"] == (
            f"Value error, options must be a list or one placeholder naming one, not {options!r}"
        )

    def test_a_choice_is_stored_as_it_was_written(self) -> None:
        said = {"id": "who", "pick": {"$ask": "Whom?"}, "options": "$steps.mail.senders"}
        assert PickStep.model_validate(said).to_document() == said
