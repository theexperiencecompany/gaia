"""What the comms model sees when it decides whether an Inbox desk briefing reaches the user.

Regression for the live desk run whose briefing (FYI and Today sections) was answered
with SILENCE, "nothing new needs your attention", although the desk's Standing rule
says every briefing with content is delivered whole. The rule reached the decision;
it read as one more input that the routine-check default outweighed. No model runs
here: what is pinned is the request the step builds for the run, after comms'
pre-model hooks.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AnyMessage, HumanMessage
import pytest
from tests._harness.context_chain import ContextSeed, effective_context, text_of
from tests.factories import make_task_run
from tests.unit.services.conversation.log_helpers import todo_run as typed_todo_run

from app.agents.context.tiers import AgentTier
from app.agents.prompts.inbox_desk_prompts import INBOX_DESK_DELIVERY_RULE
from app.constants.comms import STAY_SILENT_TOOL_NAME
from app.constants.conversation import WORK_DONE_NOTE
from app.constants.task_work import INBOX_DESK_TITLE
from app.constants.tasks import (
    TaskAssignee,
    TaskDelivery,
    TaskDocumentKind,
    TaskOrigin,
)
from app.models.conversation_log_models import TodoRun
from app.models.task_models import TaskDocument, TaskNote, TaskRunDocument
from app.services.canvas_markdown import starting_canvas
from app.services.tasks.engine import delivering

pytestmark = pytest.mark.unit

USER_ID = "6812f0b3c9a14e2b7d5a91ce"
DESK = TaskDocument(
    id="task-desk",
    user_id=USER_ID,
    title=INBOX_DESK_TITLE,
    assignee=TaskAssignee.GAIA,
    origin=TaskOrigin.SYSTEM,
    delivery=TaskDelivery.BRIEF,
    created_at=datetime(2026, 12, 1, tzinfo=UTC),
)
CANVAS = starting_canvas(INBOX_DESK_TITLE, [INBOX_DESK_DELIVERY_RULE])
BRIEFING = "FYI: HDFC statement for September.\nToday: dentist at 16:00."
DEFAULTS = "Anything else is not worth a message"
BINDING = (
    "They bind this decision above every default here and in your instructions, the "
    f"{STAY_SILENT_TOOL_NAME} rule included: when one asks to hear this task's results, a report with "
    "content is sent whole"
)
PASS_THROUGH = (
    "a long-form deliverable: its headings and line items as written, in its order, with "
    "at most one line of your own before it, never retold as prose and never shortened."
)
SHORT_DEFAULT = "keep it short"


async def _note_after(run: TodoRun, past: list[TaskRunDocument]) -> str:
    """Write the note for a run of the desk that has these runs behind it, newest first."""
    notes = [TaskNote(kind=TaskDocumentKind.CANVAS, body=CANVAS, updated_at=DESK.created_at)]
    tasks = MagicMock(notes=AsyncMock(return_value=notes))
    runs = MagicMock(page=AsyncMock(return_value=past))
    with (
        patch.object(delivering, "task_repository", tasks),
        patch.object(delivering, "task_run_repository", runs),
    ):
        return await delivering.write_up_note(run, DESK)


async def _delivered_request() -> HumanMessage:
    """Build what the step hands comms for the desk's run: its write-up note, then the finished work."""
    run = typed_todo_run().model_copy(
        update={"run_id": "run-now", "title": DESK.title, "runs_once": False}
    )
    note = await _note_after(run, [])
    return HumanMessage(content=f"{note}\n{WORK_DONE_NOTE.format(report=BRIEFING)}")


async def _comms_context() -> str:
    request = await _delivered_request()
    messages: list[AnyMessage] = await effective_context(
        AgentTier.COMMS, ContextSeed(query=text_of(request))
    )
    return "\n".join(text_of(message) for message in messages)


class TestTheDesksDeliveryRuleBindsTheDecision:
    async def test_the_rule_reaches_comms_with_the_briefing(self) -> None:
        context = await _comms_context()

        assert f"- {INBOX_DESK_DELIVERY_RULE}" in context
        assert BRIEFING in context

    async def test_the_rules_are_binding_and_overrule_the_silence_default(self) -> None:
        context = await _comms_context()

        assert BINDING in context

    async def test_the_rules_are_the_last_word_after_the_defaults(self) -> None:
        context = await _comms_context()

        assert context.index(DEFAULTS) < context.index(f"- {INBOX_DESK_DELIVERY_RULE}")


class TestTheDesksBriefingKeepsItsSections:
    """Regression: comms retold a sectioned desk briefing as one prose paragraph under its "whole" rule."""

    async def test_a_whole_report_passes_through_with_its_headings_and_items(self) -> None:
        context = await _comms_context()

        assert PASS_THROUGH in context

    async def test_the_pass_through_comes_after_the_keep_it_short_default(self) -> None:
        context = await _comms_context()

        assert context.index(SHORT_DEFAULT) < context.index(PASS_THROUGH)


def _past(run_id: str, day: int, **told: object) -> TaskRunDocument:
    return make_task_run(
        id=run_id,
        user_id=DESK.user_id,
        task_id=DESK.id,
        started_at=datetime(2026, 12, day, 6, tzinfo=UTC),
        **told,
    )


@pytest.mark.regression
async def test_the_record_says_what_reached_the_user_not_only_that_the_run_worked() -> None:
    """A run that kept quiet read as "success", so its news counted as already told."""
    run = typed_todo_run().model_copy(update={"run_id": "run-now", "title": DESK.title})
    note = await _note_after(
        run,
        [
            _past("run-now", 9, status="running"),
            _past("e", 8, status="skipped", summary="No usage left"),
            _past("d", 7, status="failed", summary=None),
            _past("c", 6, delivery=TaskDelivery.BRIEF, summary="Two invoices"),
            _past("b", 5, summary="Nothing new"),
            _past("a", 4, delivery=TaskDelivery.NOW, summary="Call dad"),
        ],
    )

    assert (
        "what this task's last runs did with their message:\n"
        "- 2026-12-04T06:00:00+00:00 sent: Call dad\n"
        "- 2026-12-05T06:00:00+00:00 kept quiet: Nothing new\n"
        "- 2026-12-06T06:00:00+00:00 held for their brief: Two invoices\n"
        "- 2026-12-07T06:00:00+00:00 broke before it had anything to say\n"
    ) in note
    assert "run-now" not in note
    assert "No usage left" not in note
