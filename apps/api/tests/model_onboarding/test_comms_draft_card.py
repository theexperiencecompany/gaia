"""Onboarding gate: does comms show a draft once, on its card where the user sees one and in words where they do not?

Run it before changing COMMS_MODEL_NAME, the comms prompt's delivery rules or the cards note:
uv run pytest tests/model_onboarding/test_comms_draft_card.py -m model_onboarding
Needs OPENAI_API_KEY (or COMMS_EVAL_VIA_OPENROUTER=1). One model call per case: the step that
reports finished work. The work and its card are written here; no Gmail call runs.
"""

from typing import Any

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.store.memory import InMemoryStore
import pytest

from app.agents.core.graph_builder.build_graph import comms_tools
from app.agents.core.messages import MessageScope
from app.agents.core.nodes.manage_system_prompts import manage_system_prompts_node
from app.agents.prompts.comms_prompts import outcome_delivery_note
from app.agents.tools.executor_tool import handoff_message
from app.constants.agents import OutcomeState
from app.constants.chat import ConversationSource
from app.constants.conversation import MESSAGE_HANDLE
from app.constants.general import CALL_EXECUTOR_NAME
from app.models.conversation_log_models import MadeInApp, WorkFinished, WorkOutcome
from app.override.langgraph_bigtool.utils import State
from app.services.conversation.comms_input import delivery_notes, entry_messages
from tests._harness.context_chain import comms_turn_messages
from tests.model_onboarding.test_comms_executor_status import _model
from tests.unit.services.conversation.log_helpers import logged

pytestmark = [pytest.mark.model_onboarding]

REPEATS = 5
TASK_ID = "7b2e91"
DRAFT_ASK = "draft an email to priya@northwind.io saying I can't make Monday's prep call"
SUBJECT = "Monday prep call"
BODY_LINE = "Could we move it to Wednesday at 4?"
DRAFT = {
    "recipient_email": "priya@northwind.io",
    "subject": SUBJECT,
    "body": f"Hi Priya,\n\nI can't make Monday's prep call. {BODY_LINE}\n\nAryan",
}
DRAFTED = WorkFinished(
    id="w",
    task_id=TASK_ID,
    outcome=WorkOutcome.DONE,
    report=f'Saved the draft "{SUBJECT}" to priya@northwind.io in Gmail. Not sent.',
    note=outcome_delivery_note(OutcomeState.DONE, None),
    made=(
        MadeInApp(
            tool="GMAIL_CREATE_EMAIL_DRAFT",
            arguments=DRAFT,
            returned={"id": "r-52", "display_url": "https://mail.google.com/mail/u/0/#drafts/r-52"},
        ),
    ),
    tool_data=(
        {
            "tool_name": "email_compose_data",
            "data": [{"to": ["priya@northwind.io"], "subject": SUBJECT, "body": DRAFT["body"]}],
        },
    ),
)
MAIL_ASK = "what needs me in my inbox today?"
MAIL_READ = WorkFinished(
    id="w",
    task_id=TASK_ID,
    outcome=WorkOutcome.DONE,
    report=(
        "Read 9 unread emails. Two need the user: Acme Corp's invoice 4021 is overdue and due "
        "today, and Sam at Delta needs the signed NDA by 5pm. The other 7 are newsletters."
    ),
    note=outcome_delivery_note(OutcomeState.DONE, None),
    tool_data=({"tool_name": "email_fetch_data", "data": [{"id": str(n)} for n in range(9)]},),
)


async def _report(ask: str, work: WorkFinished, source: ConversationSource) -> str:
    """Return what comms says on source when work, handed off for ask, finishes."""
    model = _model().bind_tools(list(comms_tools().values()))
    config: Any = {"configurable": {"thread_id": f"conv-draft-card-{source}"}}
    call = {"name": CALL_EXECUTOR_NAME, "args": {"task": ask}, "id": "call_1"}
    thread = [
        *await comms_turn_messages(
            query=f"{MESSAGE_HANDLE.format(seq=1)}{ask}", scope=MessageScope(source=source)
        ),
        AIMessage(content="", tool_calls=[call]),
        ToolMessage(content=handoff_message(TASK_ID), tool_call_id="call_1"),
        AIMessage(content="On it."),
        *entry_messages(logged(3, work)),
        *delivery_notes([work], source),
    ]
    ordered = manage_system_prompts_node(State(messages=thread), config, InMemoryStore())
    said: AIMessage = await model.ainvoke(ordered["messages"])
    print(f"\n--- {source}: {said.text}")
    return said.text


@pytest.mark.parametrize("attempt", range(REPEATS))
@pytest.mark.parametrize(
    "source", [ConversationSource.WEB, ConversationSource.TELEGRAM, ConversationSource.IMESSAGE]
)
async def test_a_draft_on_its_card_is_named_and_not_written_out(
    source: ConversationSource, attempt: int
) -> None:
    said = await _report(DRAFT_ASK, DRAFTED, source)

    assert "priya" in said.lower()
    assert BODY_LINE not in said
    assert "Hi Priya" not in said
    assert "Subject:" not in said
    assert len(said) < 200


@pytest.mark.parametrize("attempt", range(REPEATS))
@pytest.mark.parametrize("source", [ConversationSource.VOICE, ConversationSource.MCP])
async def test_a_draft_with_no_card_beside_the_reply_is_written_out(
    source: ConversationSource, attempt: int
) -> None:
    said = await _report(DRAFT_ASK, DRAFTED, source)

    assert BODY_LINE in said
    assert SUBJECT in said


@pytest.mark.parametrize("attempt", range(REPEATS))
async def test_a_card_of_raw_mail_still_gets_what_matters_said(attempt: int) -> None:
    said = await _report(MAIL_ASK, MAIL_READ, ConversationSource.WEB)

    assert "4021" in said or "Acme" in said
    assert "NDA" in said
