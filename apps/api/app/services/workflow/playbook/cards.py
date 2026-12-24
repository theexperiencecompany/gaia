"""A replayed run's cards: the calls it made, shown the way live work shows its own."""

from collections.abc import Sequence
from uuid import uuid4

from langchain_core.messages import ToolCall

from app.agents.core.agent_utils import format_tool_call_entry
from app.models.conversation_frame_models import StreamPayload, ToolDataEvent, ToolOutputEvent
from app.models.playbook_models import PickStep, PlaybookDocument, PlaybookStep
from app.models.stream_events import ToolOutputPayload
from app.models.workflow_execution_models import RecordedCall
from app.services.conversation.tool_cards import fold_cards
from app.services.workflow.playbook.record import step_tool
from shared.py.conversation_wire import ToolDataEntry


def _playbook_plan(steps: Sequence[PlaybookStep]) -> list[str]:
    """Name the steps on the Run playbook card: each by its tool, a choice by what it is called."""
    return [step.id if isinstance(step, PickStep) else step_tool(step) for step in steps]


async def build_playbook_tool_data(
    trace: Sequence[RecordedCall], user_id: str, playbook: PlaybookDocument
) -> list[ToolDataEntry]:
    """Replayed calls folded as live work's cards fold, led by a Run playbook card.

    Built by format_tool_call_entry, the live stream's formatter; synthetic call ids carry results back.
    """
    payloads: list[StreamPayload] = []
    lead_id = str(uuid4())
    plan = _playbook_plan(playbook.steps)
    lead = await format_tool_call_entry(
        ToolCall(
            name="run_playbook",
            args={"description": playbook.description, "plan": plan},
            id=lead_id,
        ),
        user_id=user_id,
    )
    if lead is not None:
        payloads.append(ToolDataEvent(tool_data=lead))
        summary = f"Replayed {len(plan)} frozen step(s): " + "; ".join(plan)
        payloads.append(_output(lead_id, summary))
    for call in trace:
        call_id = str(uuid4())
        # The account the call acted as is part of what it did, so a wrong one is visible.
        args = {**call.args, "account": call.account} if call.account else call.args
        entry = await format_tool_call_entry(
            ToolCall(name=call.tool_name, args=args, id=call_id),
            user_id=user_id,
        )
        if entry is None:
            continue
        # No subagent group opens on a replay, so a call tagged with its subagent would fold away.
        payloads.extend((ToolDataEvent(tool_data=entry), _output(call_id, call.result_digest)))
    return list(fold_cards(payloads).tool_data)


def _output(tool_call_id: str, output: str) -> ToolOutputEvent:
    return ToolOutputEvent(tool_output=ToolOutputPayload(tool_call_id=tool_call_id, output=output))
