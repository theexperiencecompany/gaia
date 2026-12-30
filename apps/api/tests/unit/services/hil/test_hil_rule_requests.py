"""A run sets a standing approval rule only when the user's own message asked for one."""

from langchain_core.tools import StructuredTool
import pytest

from app.constants.hil import (
    GRANT_STANDING_PERMISSION_TOOL,
    HIL_STATUS_KWARG,
    REVOKE_STANDING_PERMISSION_TOOL,
)
from app.services.hil.gate import decide_tool_call
from app.services.hil.intent import AutoContext, IntentDecision
from app.services.hil.jev_judge import JevIntentJudge
from app.services.hil.prompts import RULE_NOT_ASKED_REFUSAL
from shared.py.approvals import HilAskReason, HilRunReason

from .conftest import (
    CONVERSATION_ID,
    STREAM_ID,
    USER_ID,
    GateSeams,
    gated_request,
    make_request,
)

_RULE = {"rule": "dont_ask", "tool": "browser_submit:submit"}
_GRANT = {"grant": "yes", "scope": "task", "tool": "browser_submit"}


@pytest.mark.parametrize(
    ("name", "args"), [("set_approval_rule", _RULE), (GRANT_STANDING_PERMISSION_TOOL, _GRANT)]
)
async def test_a_bare_yes_never_asks_for_a_standing_rule(
    gate_seams: GateSeams, name: str, args: dict[str, object]
) -> None:
    gate_seams.judge.return_value = IntentDecision(HilRunReason.AUTHORIZED, "")
    request = gated_request(
        name=name, args=args, user_messages=["Actually, use my other email", "yes"]
    )

    refused = await decide_tool_call(request)

    assert refused is not None
    assert refused.additional_kwargs[HIL_STATUS_KWARG] == "denied"
    assert refused.content == RULE_NOT_ASKED_REFUSAL
    gate_seams.ledger.register.assert_not_awaited()


async def test_a_numbered_yes_is_put_to_the_judge_not_read_as_a_card_answer(
    gate_seams: GateSeams,
) -> None:
    """A number names an approval: with none open, "yes 1" is no bare card answer, so the judge reads it."""
    gate_seams.judge.return_value = IntentDecision(HilAskReason.JUDGE_NO_MATCH, "")
    request = gated_request(name="set_approval_rule", args=_RULE, user_messages=["yes 1"])

    await decide_tool_call(request)

    gate_seams.judge.assert_awaited_once()


@pytest.mark.parametrize(
    "asked", ["stop asking me about Notion", "approve it and stop asking me about this"]
)
async def test_a_rule_the_user_asked_for_is_put_to_them(gate_seams: GateSeams, asked: str) -> None:
    gate_seams.judge.return_value = IntentDecision(HilRunReason.AUTHORIZED, "")
    request = gated_request(name="set_approval_rule", args=_RULE, user_messages=[asked])

    await decide_tool_call(request)

    judged = gate_seams.judge.await_args
    assert judged is not None
    assert judged.args == (AutoContext(user_id=USER_ID),)
    assert judged.kwargs["user_messages"][-1] == asked
    assert judged.kwargs["prior_calls"] == []
    assert isinstance(judged.kwargs["judge"], JevIntentJudge)
    call = judged.kwargs["call"]
    assert (call.tool_name, call.args) == ("set_approval_rule", _RULE)
    assert isinstance(call.description, str) and call.summary
    gate_seams.ledger.register.assert_awaited_once()


async def test_a_rule_the_judge_reads_as_unasked_is_refused(gate_seams: GateSeams) -> None:
    gate_seams.judge.return_value = IntentDecision(
        HilAskReason.JUDGE_NO_MATCH, "the user asked to fill a form"
    )
    request = gated_request(
        name="set_approval_rule", args=_RULE, user_messages=["fill the signup form"]
    )

    refused = await decide_tool_call(request)

    assert refused is not None
    assert refused.additional_kwargs[HIL_STATUS_KWARG] == "denied"
    gate_seams.ledger.register.assert_not_awaited()


async def test_revoking_a_permission_needs_no_rule_request(gate_seams: GateSeams) -> None:
    request = gated_request(
        name=REVOKE_STANDING_PERMISSION_TOOL,
        args={"permission_id": "sp1", "words": "ask me again"},
        user_messages=["yes"],
    )

    await decide_tool_call(request)

    gate_seams.ledger.register.assert_awaited_once()


async def test_a_rule_whose_judge_fails_is_refused_as_unasked(gate_seams: GateSeams) -> None:
    """A4: the intent judge's failure escaped the gate instead of failing closed."""
    gate_seams.judge.side_effect = TimeoutError("judge timed out")
    request = gated_request(
        name="set_approval_rule", args=_RULE, user_messages=["stop asking me about Notion"]
    )

    refused = await decide_tool_call(request)

    assert refused is not None
    assert refused.additional_kwargs[HIL_STATUS_KWARG] == "denied"
    gate_seams.ledger.register.assert_not_awaited()


async def test_the_judge_reads_the_rule_tools_own_description(gate_seams: GateSeams) -> None:
    gate_seams.judge.return_value = IntentDecision(HilRunReason.AUTHORIZED, "")
    rule_tool = StructuredTool.from_function(
        coroutine=_unused, name="set_approval_rule", description="Set a standing approval rule."
    )
    request = make_request(
        name="set_approval_rule",
        args=_RULE,
        tool=rule_tool,
        configurable={
            "stream_id": STREAM_ID,
            "user_id": USER_ID,
            "conversation_id": CONVERSATION_ID,
            "user_messages": ["stop asking me about Notion"],
        },
    )

    await decide_tool_call(request)

    judged = gate_seams.judge.await_args
    assert judged is not None
    assert judged.kwargs["call"].description == "Set a standing approval rule."


async def _unused(rule: str, tool: str) -> str:
    raise AssertionError("the gate never runs the tool")
