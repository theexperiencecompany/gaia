"""The workflow assistant's finalized draft, as the parser reads it and the user reviews it."""

import json

import pytest

from app.constants.trigger_gates import TRIGGER_GATE_CONDITION_MAX_CHARS
from app.constants.triggers import GMAIL_NEW_MESSAGE_TRIGGER_NAME
from app.constants.workflows import WorkflowDelivery
from app.models.workflow_models import DraftedWorkflow
from app.services.workflow.subagent_output import FinalizedOutput, parse_subagent_response
from app.services.workflow.workflow_utils import drafted_workflow
from tests.helpers import emitted_log_records

pytestmark = pytest.mark.unit

BILLING = "The email is from a customer and is about billing, an invoice or a refund."


def _reply(**fields: object) -> str:
    draft: dict[str, object] = {
        "type": "finalized",
        "title": "Billing replies",
        "description": "Drafts a reply to customer billing emails",
        "prompt": "1. Read the email\n2. Draft a reply in Gmail",
        "trigger_type": "integration",
        "trigger_slug": GMAIL_NEW_MESSAGE_TRIGGER_NAME,
        "integration_ids": ["gmail"],
        **fields,
    }
    return f"Here it is.\n```json\n{json.dumps(draft)}\n```"


class TestRunsOnlyWhen:
    def test_an_integration_draft_carries_its_condition_to_the_drafted_workflow(self) -> None:
        result = parse_subagent_response(_reply(runs_only_when=BILLING))

        assert result.mode == "finalized"
        assert result.draft is not None
        assert _drafted(result.draft, WorkflowDelivery.NOW).runs_only_when == BILLING

    @pytest.mark.parametrize("fields", [{}, {"runs_only_when": None}], ids=["omitted", "null"])
    def test_a_draft_that_wants_every_event_carries_none(self, fields: dict[str, object]) -> None:
        result = parse_subagent_response(_reply(**fields))

        assert result.mode == "finalized"
        assert result.draft is not None
        assert _drafted(result.draft, WorkflowDelivery.NOW).runs_only_when is None

    def test_a_condition_on_a_scheduled_draft_is_sent_back_for_correction(self) -> None:
        result = parse_subagent_response(
            _reply(trigger_type="scheduled", cron_expression="0 9 * * *", runs_only_when=BILLING)
        )

        assert result.mode == "parse_error"
        assert result.parse_error is not None
        assert (
            "runs_only_when is only for integration triggers; omit it for a scheduled workflow"
            in result.parse_error
        )

    def test_a_condition_longer_than_a_gate_holds_is_sent_back_for_correction(self) -> None:
        result = parse_subagent_response(
            _reply(runs_only_when="x" * (TRIGGER_GATE_CONDITION_MAX_CHARS + 1))
        )

        assert result.mode == "parse_error"


class TestReplyParsing:
    def test_a_bare_json_reply_with_no_fence_is_still_the_draft(self) -> None:
        reply = json.dumps(
            {
                "type": "finalized",
                "title": "Digest",
                "description": "A daily digest",
                "prompt": "Summarise my inbox",
                "trigger_type": "manual",
            }
        )

        result = parse_subagent_response(reply)

        assert result.mode == "finalized"
        assert result.draft is not None
        assert result.draft.title == "Digest"
        assert result.raw_response == reply

    def test_a_clarifying_reply_carries_its_question(self) -> None:
        reply = 'One thing first.\n```json\n{"type": "clarifying", "message": "Which inbox?"}\n```'

        result = parse_subagent_response(reply)

        assert result.mode == "clarifying"
        assert result.message == "Which inbox?"
        assert result.raw_response == reply

    def test_a_clarifying_reply_with_no_question_asks_the_whole_reply(self) -> None:
        reply = 'Which inbox should I watch?\n```json\n{"type": "clarifying"}\n```'

        result = parse_subagent_response(reply)

        assert result.mode == "clarifying"
        assert result.message == reply

    def test_a_draft_its_model_refuses_is_sent_back_for_correction(self) -> None:
        reply = '```json\n{"type": "finalized", "title": "Digest"}\n```'

        result = parse_subagent_response(reply)

        assert result.mode == "parse_error"
        assert result.parse_error is not None
        assert result.parse_error.startswith("Invalid finalized output: ")
        assert result.raw_response == reply

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("fields", "message"),
        [
            ({}, "Successfully parsed finalized workflow"),
            ({"trigger_type": "my divorce"}, "Failed to parse finalized output"),
        ],
        ids=["accepted", "refused"],
    )
    def test_a_draft_is_logged_without_what_it_says(
        self, fields: dict[str, object], message: str
    ) -> None:
        with emitted_log_records() as records:
            result = parse_subagent_response(_reply(title="my divorce", **fields))

        assert [r["message"].endswith(message) for r in records] == [True]
        assert "my divorce" not in str(records)
        assert "my divorce" not in (result.parse_error or "")

    def test_a_refused_draft_names_the_field_to_correct(self) -> None:
        with emitted_log_records() as records:
            result = parse_subagent_response(_reply(trigger_type="hourly"))

        [record] = records
        assert "trigger_type" in record["extra"]["error"]
        assert result.parse_error == f"Invalid finalized output: {record['extra']['error']}"

    def test_json_that_names_no_kind_of_ours_is_read_as_the_question(self) -> None:
        reply = 'Here is the data.\n```json\n{"type": "summary", "count": 3}\n```'

        result = parse_subagent_response(reply)

        assert result.mode == "clarifying"
        assert result.message == reply


def _drafted(draft: FinalizedOutput, delivery: WorkflowDelivery) -> DraftedWorkflow:
    return drafted_workflow(draft, delivery, "Asia/Kolkata")


def test_the_drafted_workflow_carries_the_agents_delivery() -> None:
    result = parse_subagent_response(_reply())

    assert result.draft is not None
    drafted = _drafted(result.draft, WorkflowDelivery.BRIEF)

    assert drafted.delivery is WorkflowDelivery.BRIEF
    assert drafted.title == "Billing replies"


@pytest.mark.parametrize(
    ("fields", "trigger"),
    [
        (
            {},
            {
                "type": "integration",
                "trigger_name": GMAIL_NEW_MESSAGE_TRIGGER_NAME,
                "cron_expression": None,
            },
        ),
        (
            {"trigger_type": "scheduled", "trigger_slug": None, "cron_expression": "0 9 * * *"},
            {"type": "schedule", "trigger_name": None, "cron_expression": "0 9 * * *"},
        ),
    ],
    ids=["integration", "scheduled"],
)
def test_the_drafted_workflow_carries_the_drafts_trigger(
    fields: dict[str, object], trigger: dict[str, object]
) -> None:
    result = parse_subagent_response(_reply(**fields))

    assert result.draft is not None
    drafted = _drafted(result.draft, WorkflowDelivery.NOW)
    shown = drafted.trigger_config.model_dump(mode="json")
    assert {key: shown[key] for key in trigger} == trigger
    assert shown["timezone"] == "Asia/Kolkata"
    assert (drafted.prompt, drafted.integration_ids) == (
        "1. Read the email\n2. Draft a reply in Gmail",
        ["gmail"],
    )
