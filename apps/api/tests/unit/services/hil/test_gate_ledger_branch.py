"""Ledger branch of the approval gate (flag on: register, never interrupt)."""

from datetime import UTC, datetime, timedelta
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool
from pydantic import BaseModel
import pytest
import time_machine

from app.constants import hil as hil_constants
from app.constants.browser import SECRET_MASK, BrowserTool, IrreversibleKind
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.hil import (
    ASK_SENTENCES,
    HIL_APPROVAL_TIMEOUT_SECONDS,
    HIL_STATUS_KWARG,
)
from app.constants.log_tags import LogTag
from app.constants.mcp import MCP_INTEGRATION_ID_METADATA_KEY, MCP_SERVER_NAME_METADATA_KEY
from app.models import agent_config, hil_models, mail_models
from app.models.conversation_log_models import ApprovalRequested
from app.models.hil_models import (
    ApprovalDetail,
    ApprovalLedgerDocument,
    ApprovalProposal,
)
from app.models.integrations.outlook import OutlookMessageArguments
from app.models.jev_models import JudgeScores
from app.models.typed_answer import TypedAnswer
from app.services.hil import draft_send, gate, intent, prompts
from app.services.hil.describe import describe_call
from app.services.hil.fingerprint import approval_fingerprint
from app.services.hil.intent import (
    AutoContext,
    IntentDecision,
    JudgedCall,
    summarize_history,
)
from app.services.hil.jev_judge import JevIntentJudge
from app.services.hil.policy import CallPolicy
from app.services.hil.prompts import GATE_ERROR_TEMPLATE
from app.services.hil.utils import GatedApproval, GatedCall, WhyAsked, unpack_tool_call
from app.services.hil.when import UserClock
from app.utils.general_utils import ELLIPSIS
from app.utils.timezone import Timezone
from shared.py.approvals import (
    ApprovalOutcome,
    HilAskReason,
    HilGuardSource,
    HilRunReason,
    JevChoice,
)
from tests.factories import make_tool
from tests.helpers import last_await, present
from tests.integration_account_factories import (
    make_integration_account,
    make_integration_record,
)

from .conftest import (
    ASK_POLICY,
    AUTO_POLICY,
    CONVERSATION_ID,
    GATED_ACCOUNT,
    GATED_ACCOUNT_SUMMARY,
    GATED_ARGS,
    GATED_SUMMARY,
    GATED_TOOL,
    STREAM_ID,
    USER_ID,
    GateSeams,
    account_gated_request,
    gated_request,
    make_request,
)

MODULE = "app.services.hil.gate"
LEDGER_ASK = "app.services.hil.ledger_ask"
DRAFT_SEND = "app.services.hil.draft_send"
UNREAD_DRAFT = "GAIA couldn't read this draft, so who gets it and what it says are missing."
OUTLOOK_DRAFT_SEND = GatedCall(
    name="OUTLOOK_SEND_DRAFT", id="tc-outlook", args={"message_id": "AAMk="}, account=None
)

_ANSWER = TypedAnswer(question="Which flat?", words="The one on Hill Road")


@pytest.fixture(autouse=True)
def _quiet_log():
    with patch(f"{MODULE}.log"):
        yield


def _ledger(
    live: Any = None, denied: Any = None, registered_id: str = "ap_abc1234567"
) -> MagicMock:
    ledger = MagicMock()
    ledger.find_live = AsyncMock(return_value=live)
    ledger.find_latest_ended = AsyncMock(return_value=denied)
    ledger.find_amended = AsyncMock(return_value=None)
    ledger.register = AsyncMock(return_value=registered_id)
    return ledger


_JUDGED_RUN = gate.GateContext(STREAM_ID, USER_ID, CONVERSATION_ID, ["send it"], False)


def _call(name: str) -> GatedCall:
    return GatedCall(name=name, id="call-1", args={})


def _gated_request(**overrides: Any) -> ToolCallRequest:
    return make_request(
        name="GMAIL_SEND_EMAIL",
        args={"to": "b@x"},
        configurable={
            "stream_id": STREAM_ID,
            "user_id": USER_ID,
            "conversation_id": CONVERSATION_ID,
            "user_messages": ["send it"],
            **overrides,
        },
    )


@pytest.mark.unit
class TestLedgerBranch:
    async def test_registers_pending_and_never_interrupts(self) -> None:
        ledger = _ledger()
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True),
        ):
            result = await gate.decide_tool_call(_gated_request())

        ledger.register.assert_awaited_once()
        assert result is not None
        assert "PENDING ap_abc1234567" in str(result.content)
        assert "needs the user's explicit approval" in str(result.content)
        assert 'execute(tool_name="revoke"' in str(result.content)
        assert "approve ticket" in str(result.content)
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "pending"

    async def test_the_approval_is_logged_on_the_work_its_run_belongs_to(
        self, logged_work: AsyncMock
    ) -> None:
        ledger = _ledger()
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True),
        ):
            await gate.decide_tool_call(_gated_request())

        assert ledger.register.await_args.args[0].task_id == "t1"
        (_, _, request), _ = present(logged_work.await_args)
        assert (request.task_id, request.approval_id) == ("t1", "ap_abc1234567")

    async def test_a_request_the_log_refuses_leaves_no_ledger_row(
        self, logged_work: AsyncMock
    ) -> None:
        """Regression for review finding 8: the row was registered first, so a failed log append left a live row with no card."""
        ledger = _ledger()
        logged_work.side_effect = ConnectionError("db blip")
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True),
        ):
            result = await gate.decide_tool_call(_gated_request())

        ledger.register.assert_not_awaited()
        assert result is not None and "NOT performed" in str(result.content)

    async def test_a_request_that_loses_the_register_race_withdraws_and_points_at_the_winner(
        self,
    ) -> None:
        winner = ApprovalLedgerDocument(
            approval_id="ap_winner00001",
            conversation_id=CONVERSATION_ID,
            user_id=USER_ID,
            fingerprint="fp",
            tool_name="GMAIL_SEND_EMAIL",
            summary="Send it",
            owner_agent="executor",
        )
        ledger = _ledger(registered_id="ap_winner00001")
        ledger.get_by_approval_id = AsyncMock(
            side_effect=lambda approval_id: winner if approval_id == "ap_winner00001" else None
        )
        withdrawn = AsyncMock()
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True) as announced,
            patch(f"{LEDGER_ASK}.record_approval_decided", new=withdrawn),
        ):
            result = await gate.decide_tool_call(_gated_request())

        withdrawn.assert_awaited_once_with(
            CONVERSATION_ID, USER_ID, "ap_abc1234567", ApprovalOutcome.WITHDRAWN, None
        )
        announced.assert_not_called()
        assert result is not None and "ap_winner00001" in str(result.content)
        assert "ap_abc1234567" not in str(result.content)

    async def test_a_call_from_no_logged_work_is_refused_and_never_registered(self) -> None:
        ledger = _ledger()
        unlogged = AsyncMock(side_effect=LookupError("run s1 is no logged work"))
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True),
            patch(f"{MODULE}.work_of_run", new=unlogged),
        ):
            result = await gate.decide_tool_call(_gated_request())

        ledger.register.assert_not_awaited()
        assert result is not None and "NOT performed" in str(result.content)

    async def test_background_pending_points_at_its_conversation(self) -> None:
        """A background run has no watcher: the card waits in its conversation, so the guidance must say so instead of "when this run ends"."""
        ledger = _ledger()
        request = _gated_request(execution_mode="background")
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True),
        ):
            result = await gate.decide_tool_call(request)
        assert result is not None
        assert "this conversation, which shows in their chat list" in str(result.content)
        assert "Approvals tab" not in str(result.content)
        assert "when this run ends" not in str(result.content)

    async def test_background_workflow_run_tags_the_ledger_owner(self) -> None:
        """The resume driver needs to know WHAT parked: a background workflow run stamps its owner on the row; nothing else does."""
        ledger = _ledger()
        request = _gated_request(execution_mode="background", workflow_id="wf-1", answered=_ANSWER)
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True),
        ):
            await gate.decide_tool_call(request)

        assert ledger.register.await_args.args[0].owner_run_type == "workflow"
        assert ledger.register.await_args.args[0].owner_id == "wf-1"
        # The run its approval resumes goes on with what the user had answered this one.
        assert ledger.register.await_args.args[0].answered == _ANSWER

    async def test_background_todo_run_tags_the_ledger_owner(self) -> None:
        ledger = _ledger()
        request = _gated_request(
            execution_mode="background", active_todo_id="todo-9", answered=_ANSWER
        )
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True),
        ):
            await gate.decide_tool_call(request)

        assert ledger.register.await_args.args[0].owner_run_type == "todo"
        assert ledger.register.await_args.args[0].owner_id == "todo-9"
        # The run its approval resumes goes on with what the user had answered this one.
        assert ledger.register.await_args.args[0].answered == _ANSWER

    async def test_live_run_with_ids_tags_no_owner(self) -> None:
        """Owner tagging is resume-scoped: a live run resumes through the executor inbox and must never re-enqueue, even carrying the keys."""
        ledger = _ledger()
        request = _gated_request(workflow_id="wf-1", active_todo_id="todo-9", answered=_ANSWER)
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True),
        ):
            await gate.decide_tool_call(request)

        assert ledger.register.await_args.args[0].owner_run_type is None
        assert ledger.register.await_args.args[0].owner_id is None
        assert ledger.register.await_args.args[0].answered is None

    async def test_live_duplicate_returns_existing_id_without_register(self) -> None:
        live = MagicMock(approval_id="ap_live", summary="Send it")
        live.outcome = None
        live.action = None
        ledger = _ledger(live=live)
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
        ):
            result = await gate.decide_tool_call(_gated_request())

        ledger.register.assert_not_awaited()
        assert result is not None
        assert "PENDING ap_live" in str(result.content)
        assert "already requested" in str(result.content)

    async def test_live_approved_row_is_not_called_awaiting_decision(self) -> None:
        live = MagicMock(approval_id="ap_live", summary="Send it")
        live.outcome = ApprovalOutcome.APPROVED
        live.action = None
        ledger = _ledger(live=live)
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
        ):
            result = await gate.decide_tool_call(_gated_request())

        ledger.register.assert_not_awaited()
        assert result is not None
        assert "APPROVED ap_live" in str(result.content)
        assert "awaiting redeem" in str(result.content)

    async def test_same_run_denied_reissue_is_refused(self) -> None:
        denied = MagicMock(
            proposing_run_id=STREAM_ID,
            outcome=ApprovalOutcome.DENIED,
            feedback="too broad",
            decided_at=None,
        )
        ledger = _ledger(denied=denied)
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
        ):
            result = await gate.decide_tool_call(_gated_request())

        ledger.register.assert_not_awaited()
        assert result is not None
        assert "REFUSED" in str(result.content)
        assert "DO NOT re-request" in str(result.content)
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "denied"

    async def test_older_denied_run_registers_with_the_why_attached(self) -> None:
        denied = MagicMock(
            proposing_run_id="other-stream",
            outcome=ApprovalOutcome.DENIED,
            feedback="wrong day",
            decided_at=None,
        )
        ledger = _ledger(denied=denied)
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True),
        ):
            result = await gate.decide_tool_call(_gated_request())

        ledger.register.assert_awaited_once()
        assert result is not None
        assert "PENDING ap_abc1234567" in str(result.content)
        assert "wrong day" in str(result.content)

    async def test_ledger_failure_fails_closed_without_interrupt(self) -> None:
        ledger = _ledger()
        ledger.find_live = AsyncMock(side_effect=ConnectionError("db down"))
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
        ):
            result = await gate.decide_tool_call(_gated_request())
        assert result is not None
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "error"


@pytest.mark.unit
class TestLedgerAutoParity:
    async def test_auto_aligned_call_runs_without_card_or_row(self) -> None:
        """Auto mode keeps its intent judge on the ledger path: an aligned call clears to run with no card and no ledger row, exactly like the barrier path."""
        ledger = _ledger()
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=AUTO_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(
                f"{MODULE}._judge",
                new=AsyncMock(
                    return_value=IntentDecision(because=HilRunReason.AUTHORIZED, reason="asked")
                ),
            ),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True) as pub,
        ):
            result = await gate.decide_tool_call(_gated_request())

        assert result is None
        ledger.register.assert_not_awaited()
        pub.assert_not_called()

    async def test_auto_mode_asks_for_a_call_in_a_connected_apps_conversation_whatever_the_judge_says(
        self,
    ) -> None:
        """An app's text reads as the user's own words to the judge, so it never authorizes a call."""
        ledger = _ledger()
        judge = AsyncMock(
            return_value=IntentDecision(because=HilRunReason.AUTHORIZED, reason="asked")
        )
        with (
            patch(
                "app.services.hil.policy.get_hil_preferences",
                new=AsyncMock(return_value=hil_models.HILPreferences(mode="auto")),
            ),
            patch(
                "app.services.hil.classification.destructive_source",
                new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
            ),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{MODULE}._judge", new=judge),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True) as announce,
        ):
            result = await gate.decide_tool_call(_gated_request(connected_app_grant_id="grant-1"))

        assert result is not None
        assert "PENDING ap_abc1234567" in str(result.content)
        ledger.register.assert_awaited_once()
        judge.assert_not_awaited()
        assert announce.call_args.args[0].why == WhyAsked(
            HilAskReason.CONNECTED_APP, HilGuardSource.CLASSIFIED
        )

    async def test_auto_misaligned_call_still_registers(self) -> None:
        ledger = _ledger()
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=AUTO_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(
                f"{MODULE}._judge",
                new=AsyncMock(
                    return_value=IntentDecision(
                        because=HilAskReason.JUDGE_NO_MATCH, reason="unclear"
                    )
                ),
            ),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True),
        ):
            result = await gate.decide_tool_call(_gated_request())

        ledger.register.assert_awaited_once()
        assert result is not None
        assert "PENDING ap_abc1234567" in str(result.content)
        assert "auto-approve did not cover" in str(result.content)


class _StrictArgs(BaseModel):
    to: str
    subject: str


def _strict_tool() -> StructuredTool:
    return StructuredTool.from_function(
        func=lambda: None,
        name="GMAIL_SEND_EMAIL",
        description="Send.",
        args_schema=_StrictArgs,
    )


@pytest.mark.unit
class TestLedgerBranchValidatesArgs:
    async def test_invalid_args_fail_before_any_card_exists(self) -> None:
        """No card for malformed args: the user must never approve a call the model will have to retry."""
        ledger = _ledger()
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.gated_tool_object", new=AsyncMock(return_value=_strict_tool())),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True) as pub,
        ):
            result = await gate.decide_tool_call(_gated_request())

        ledger.register.assert_not_awaited()
        pub.assert_not_called()
        assert result is not None
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "error"
        assert "subject" in str(result.content)
        assert "No approval was requested" in str(result.content)

    async def test_unresolvable_tool_skips_validation(self) -> None:
        """Resolution failure must not gate: execution validates authoritatively, the gate only pre-filters what it can read."""
        ledger = _ledger()
        with (
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=ASK_POLICY)),
            patch(f"{MODULE}.approval_ledger_repository", new=ledger),
            patch(f"{LEDGER_ASK}.approval_ledger_repository", new=ledger),
            patch(f"{MODULE}.gated_tool_object", new=AsyncMock(return_value=None)),
            patch(f"{MODULE}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.integration_name_of", new=AsyncMock(return_value="gmail")),
            patch(f"{LEDGER_ASK}.announce_approval", autospec=True) as pub,
        ):
            result = await gate.decide_tool_call(_gated_request())

        ledger.register.assert_awaited_once()
        pub.assert_called_once()
        assert result is not None
        assert "PENDING ap_abc1234567" in str(result.content)


def _row(**overrides: Any) -> ApprovalLedgerDocument:
    fields: dict[str, Any] = {
        "approval_id": "ap_old",
        "conversation_id": CONVERSATION_ID,
        "user_id": USER_ID,
        "fingerprint": approval_fingerprint(GATED_TOOL, GATED_ARGS),
        "tool_name": GATED_TOOL,
        "summary": "Send the old one",
    }
    return ApprovalLedgerDocument(**{**fields, **overrides})


def _assert_pending(result: ToolMessage | None) -> None:
    assert result is not None
    assert result.additional_kwargs[HIL_STATUS_KWARG] == "pending"


@pytest.mark.unit
class TestLedgerRegistration:
    """A fresh gated call becomes one exact ledger row and one card, and the model is told so."""

    async def test_the_proposal_carries_the_whole_call_and_its_provenance(
        self, gate_seams: GateSeams
    ) -> None:
        result = present(await gate.decide_tool_call(gated_request(thread_id="gmail_conv-1")))

        fingerprint = approval_fingerprint(GATED_TOOL, GATED_ARGS)
        gate_seams.ledger.find_live.assert_awaited_once_with(fingerprint, CONVERSATION_ID)
        gate_seams.ledger.find_latest_ended.assert_awaited_once_with(
            fingerprint, CONVERSATION_ID, frozenset({ApprovalOutcome.DENIED})
        )
        gate_seams.ledger.register.assert_awaited_once_with(
            ApprovalProposal(
                conversation_id=CONVERSATION_ID,
                user_id=USER_ID,
                fingerprint=fingerprint,
                tool_name=GATED_TOOL,
                tool_key=GATED_TOOL,
                args=GATED_ARGS,
                summary=GATED_SUMMARY,
                preview='{"to": "b@x"}',
                about="Gmail",
                owner_agent="gmail_conv-1",
                proposing_run_id=STREAM_ID,
                task_id="t1",
            ),
            "ap_abc1234567",
        )
        gate_seams.announce.assert_called_once_with(
            GatedApproval(
                approval_id="ap_abc1234567",
                stream_id=STREAM_ID,
                user_id=USER_ID,
                conversation_id=CONVERSATION_ID,
                tool_call=GatedCall(name=GATED_TOOL, id="call-1", args=GATED_ARGS),
                summary=GATED_SUMMARY,
                description=describe_call(
                    GATED_TOOL, GATED_ARGS, "Gmail", clock=UserClock.current(Timezone.utc())
                ),
                integration_name="Gmail",
                why=WhyAsked(HilAskReason.MODE, HilGuardSource.REVIEWED_LIST),
                integration_id="gmail",
            ),
            background=False,
        )
        _assert_pending(result)
        assert (result.name, result.tool_call_id) == (GATED_TOOL, "call-1")

    @time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
    async def test_the_log_records_the_request_with_everything_its_card_shows(
        self, gate_seams: GateSeams
    ) -> None:
        with (
            patch(f"{LEDGER_ASK}.asks_every_time", new=MagicMock(return_value=True)) as asks,
            patch(f"{MODULE}.work_of_run", new=AsyncMock(return_value="t1")) as work,
            patch(
                f"{LEDGER_ASK}.readable_args", new=MagicMock(return_value={"to": "b@x"})
            ) as shown,
        ):
            result = await gate.decide_tool_call(gated_request())

        work.assert_awaited_once_with(CONVERSATION_ID, USER_ID, STREAM_ID)
        asks.assert_called_once_with(GATED_TOOL, GATED_ARGS, None)
        assert shown.call_args_list == [call(GATED_TOOL, GATED_ARGS)] * 2
        gate_seams.requested.assert_awaited_once_with(
            CONVERSATION_ID,
            USER_ID,
            ApprovalRequested(
                id="approval:ap_abc1234567",
                task_id="t1",
                approval_id="ap_abc1234567",
                description=describe_call(
                    GATED_TOOL, GATED_ARGS, "Gmail", clock=UserClock.current(Timezone.utc())
                ),
                expires_at=datetime(2026, 11, 14, 12, 0, tzinfo=UTC)
                + timedelta(seconds=HIL_APPROVAL_TIMEOUT_SECONDS),
                tool_call_id="call-1",
                gated_tool_name=GATED_TOOL,
                integration_name="Gmail",
                args_preview={"to": "b@x"},
                always_asks=True,
            ),
        )
        assert result is not None
        assert 'execute(tool_name="revoke", data={"id": "ap_abc1234567"})' in str(result.content)

    async def test_a_credential_is_stored_only_in_the_call_an_approval_runs(
        self, gate_seams: GateSeams
    ) -> None:
        password = "hunter2-Correct-Horse"
        args = {
            "task": f"Sign in with {password}",
            "secrets": {"pw": {"value": password, "site": "github.com"}},
        }
        shown = {
            "task": "Sign in with <secret>pw</secret>",
            "secrets": {"pw": {"value": SECRET_MASK, "site": "github.com"}},
        }

        await gate.decide_tool_call(gated_request(name=BrowserTool.OPEN, args=args))

        requested = present(gate_seams.requested.await_args).args[2]
        assert requested.args_preview == shown
        assert password not in requested.model_dump_json()
        proposal = present(gate_seams.ledger.register.await_args).args[0]
        assert proposal.args == args
        assert proposal.preview == json.dumps(shown)
        assert password not in proposal.model_copy(update={"args": {}}).model_dump_json()

    async def test_only_the_call_carrying_the_amendment_id_is_the_re_ask(
        self, gate_seams: GateSeams
    ) -> None:
        """Two calls of the amended tool follow a yes with a change; only the one naming it is its redo."""
        todo = "create_todo"
        amended = _row(
            outcome=ApprovalOutcome.APPROVED,
            tool_name=todo,
            approval_id="ap_before",
            args={"title": "Pay rent", "priority": None},
            feedback="yes but make it high priority",
        )

        async def find_amended(
            approval_id: str, conversation_id: str
        ) -> ApprovalLedgerDocument | None:
            linked = (approval_id, conversation_id) == ("ap_before", CONVERSATION_ID)
            return amended if linked else None

        gate_seams.ledger.find_amended.side_effect = find_amended
        redo = {
            "task_description": "Create the todo",
            "tool_name": todo,
            "data": {"title": "Pay rent", "priority": "high"},
            "amends": "ap_before",
        }
        await gate.decide_tool_call(
            gated_request(name=todo, args={"title": "Pay rent", "priority": "low"})
        )
        await gate.decide_tool_call(gated_request(name=EXECUTE_TOOL_NAME, args=redo))

        unrelated, redone = (
            call.args[2].description for call in gate_seams.requested.await_args_list
        )
        assert unrelated.changes == []
        assert redone.changes == [ApprovalDetail(label="Priority", value="high")]
        assert redone.details[0] == ApprovalDetail(label="Priority", value="high")
        gate_seams.ledger.find_amended.assert_awaited_once_with("ap_before", CONVERSATION_ID)

    async def test_a_call_on_a_named_account_is_its_own_approval(
        self, gate_seams: GateSeams
    ) -> None:
        """Approving a send from one mailbox must never clear the same send from another."""
        await gate.decide_tool_call(account_gated_request())

        fingerprint = approval_fingerprint(GATED_TOOL, GATED_ARGS, GATED_ACCOUNT)
        assert fingerprint != approval_fingerprint(GATED_TOOL, GATED_ARGS)
        gate_seams.ledger.find_live.assert_awaited_once_with(fingerprint, CONVERSATION_ID)
        proposal = present(gate_seams.ledger.register.await_args).args[0]
        assert (proposal.fingerprint, proposal.account, proposal.summary) == (
            fingerprint,
            GATED_ACCOUNT,
            GATED_ACCOUNT_SUMMARY,
        )
        assert gate_seams.announce.call_args.args[0].summary == GATED_ACCOUNT_SUMMARY

    async def test_a_browser_submit_is_kept_under_the_kind_of_step_it_commits(
        self, gate_seams: GateSeams
    ) -> None:
        args = {"index": 7, "label": "Send", "site": "mail.example.com", "kind": "send"}

        await gate.decide_tool_call(gated_request(name=BrowserTool.SUBMIT, args=args))

        proposal = present(gate_seams.ledger.register.await_args).args[0]
        assert proposal.tool_key == f"{BrowserTool.SUBMIT}:{IrreversibleKind.SEND}"

    async def test_a_worker_with_no_thread_is_recorded_as_unknown(
        self, gate_seams: GateSeams
    ) -> None:
        await gate.decide_tool_call(gated_request())

        assert gate_seams.ledger.register.await_args.args[0].owner_agent == "unknown"

    async def test_a_background_run_with_no_owner_stamps_none(self, gate_seams: GateSeams) -> None:
        result = await gate.decide_tool_call(gated_request(execution_mode="background"))

        proposal = present(gate_seams.ledger.register.await_args).args[0]
        assert (proposal.owner_run_type, proposal.owner_id) == (None, None)
        assert gate_seams.announce.call_args.kwargs["background"] is True
        _assert_pending(result)

    async def test_a_long_or_non_json_argument_still_previews(self, gate_seams: GateSeams) -> None:
        args: dict[str, Any] = {"to": "b@x", "at": datetime(2026, 1, 1), "note": "n" * 600}

        await gate.decide_tool_call(gated_request(args=args))

        preview = gate_seams.ledger.register.await_args.args[0].preview
        assert preview.startswith('{"to": "b@x", "at": "2026-01-01 00:00:00", "note": "nnn')
        assert len(preview) == 500 + len(ELLIPSIS)
        assert preview.endswith(ELLIPSIS)

    async def test_an_older_denial_still_leaves_the_call_pending(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.ledger.find_latest_ended.return_value = _row(
            outcome=ApprovalOutcome.DENIED,
            action=None,
            proposing_run_id="other-stream",
            feedback="wrong day",
            decided_at=datetime(2026, 9, 1, 12, 0, tzinfo=UTC),
        )

        result = await gate.decide_tool_call(gated_request())

        _assert_pending(result)
        gate_seams.ledger.find_latest_ended.assert_awaited_once()
        gate_seams.ledger.register.assert_awaited_once()

    async def test_a_bare_older_denial_still_leaves_the_call_pending(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.ledger.find_latest_ended.return_value = _row(
            outcome=ApprovalOutcome.DENIED, action=None, proposing_run_id="other-stream"
        )

        result = await gate.decide_tool_call(gated_request())

        _assert_pending(result)
        gate_seams.ledger.find_latest_ended.assert_awaited_once()
        gate_seams.ledger.register.assert_awaited_once()

    async def test_a_registry_failure_is_reported_and_denies(self, gate_seams: GateSeams) -> None:
        gate_seams.ledger.register.side_effect = RuntimeError("db down")

        result = await gate.decide_tool_call(gated_request())

        assert result is not None
        assert result.content == GATE_ERROR_TEMPLATE.format(tool=GATED_TOOL)
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "error"
        gate_seams.log.error.assert_called_once()
        assert "Ledger gate failed; denying" in gate_seams.log.error.call_args.args[0]
        assert gate_seams.log.error.call_args.kwargs == {
            "name": GATED_TOOL,
            "error": "db down",
            "error_type": "RuntimeError",
        }


@pytest.mark.unit
class TestLedgerCollapsesIntoExistingRows:
    async def test_an_approved_twin_points_at_its_redeem(self, gate_seams: GateSeams) -> None:
        gate_seams.ledger.find_live.return_value = _row(
            approval_id="ap_live", outcome=ApprovalOutcome.APPROVED, action=None
        )

        result = await gate.decide_tool_call(gated_request())

        assert result is not None
        assert result.content == (
            "APPROVED ap_live: Send the old one already approved, awaiting redeem — not "
            "awaiting the user's decision. Do not re-request it; redeem it or continue "
            "other work."
        )
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "pending"
        gate_seams.ledger.register.assert_not_awaited()

    @pytest.mark.parametrize("background", [False, True], ids=["live", "background"])
    async def test_a_pending_twin_returns_pending_without_registering(
        self, gate_seams: GateSeams, background: bool
    ) -> None:
        gate_seams.ledger.find_live.return_value = _row(approval_id="ap_live")
        extra: dict[str, Any] = {"execution_mode": "background"} if background else {}

        result = await gate.decide_tool_call(gated_request(**extra))

        expected_destination = (
            gate.ApprovalDestination.CONVERSATION if background else gate.ApprovalDestination.CHAT
        )
        assert gate._approval_destination(background=background) is expected_destination
        _assert_pending(result)
        assert result is not None
        content = str(result.content)
        where = gate._DESTINATION_WORDING[expected_destination]
        assert content.startswith(
            "PENDING ap_live: Send the old one already requested and awaiting the user's "
            f"decision. The approval request appears to the user in {where}, "
        )
        assert 'execute(tool_name="revoke", data={"id": "ap_live"})' in content
        gate_seams.ledger.register.assert_not_awaited()
        gate_seams.announce.assert_not_called()

    @pytest.mark.parametrize(
        ("feedback", "said"),
        [("too broad", " The user said: 'too broad'."), (None, "")],
        ids=["with-words", "bare"],
    )
    async def test_a_same_run_reissue_is_refused(
        self, gate_seams: GateSeams, feedback: str | None, said: str
    ) -> None:
        gate_seams.ledger.find_latest_ended.return_value = _row(
            outcome=ApprovalOutcome.DENIED,
            action=None,
            proposing_run_id=STREAM_ID,
            feedback=feedback,
        )

        result = await gate.decide_tool_call(gated_request())

        assert result is not None
        assert result.content == (
            f"REFUSED ap_old: the user denied Send the old one in this run.{said} "
            "DO NOT re-request it. State what you skipped and continue without it."
        )
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "denied"


@pytest.mark.unit
class TestLedgerValidatesArgsAgainstTheRealTool:
    async def test_malformed_args_answer_with_the_schema_error(self, gate_seams: GateSeams) -> None:
        result = await gate.decide_tool_call(gated_request(args={}))

        assert result is not None
        content = str(result.content)
        assert content.startswith(f"Invalid arguments for {GATED_TOOL}: ")
        assert "to" in content
        assert " No approval was requested. Nothing ran." in content
        # The call was never loaded, so the answer has to say what the tool takes.
        assert f"{GATED_TOOL} takes (? = optional):\n" in content
        assert "\nto: str" in content
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "error"
        gate_seams.ledger.register.assert_not_awaited()

    async def test_an_unresolvable_tool_is_reported_and_skips_the_check(
        self, gate_seams: GateSeams
    ) -> None:
        # Down only while the args are checked; the ask reads the tool again for its rule key.
        gate_seams.gated_tool.side_effect = [RuntimeError("catalog down"), gate_seams.tool]

        result = await gate.decide_tool_call(gated_request(args={}))

        assert result is not None
        assert str(result.content).startswith("PENDING ap_abc1234567")
        gate_seams.log.warning.assert_called_once()
        assert "Pre-validation tool resolve failed" in gate_seams.log.warning.call_args.args[0]
        assert gate_seams.log.warning.call_args.kwargs == {
            "tool": GATED_TOOL,
            "error_type": "RuntimeError",
        }


@pytest.mark.unit
class TestLedgerAutoMode:
    """Auto mode on the ledger path: the judge sees the real call, and its verdict decides."""

    async def test_the_judge_rules_on_the_real_call_with_the_users_memory(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        rows = [
            _row(
                outcome=ApprovalOutcome.DENIED,
                action=None,
                feedback="no",
                decided_at=datetime(2026, 9, 1, tzinfo=UTC),
            )
        ]
        gate_seams.ledger.recent_tool_outcomes.side_effect = lambda uid, tool: (
            rows if (uid, tool) == (USER_ID, GATED_TOOL) else []
        )
        messages = [AIMessage(content="Your draft to b@x is ready.")]

        await gate.decide_tool_call(gated_request(messages=messages))

        kwargs = last_await(gate_seams.judge).kwargs
        assert last_await(gate_seams.judge).args == (
            AutoContext(user_id=USER_ID, history=summarize_history(rows), never_auto=False),
        )
        assert kwargs["call"] == JudgedCall(
            tool_name=GATED_TOOL,
            description="Send an email.",
            args=GATED_ARGS,
            summary=GATED_SUMMARY,
            tool_schema=gate_seams.tool.args,
        )
        assert kwargs["assistant"] == intent.AssistantTurns(run=("Your draft to b@x is ready.",))
        assert isinstance(kwargs["judge"], JevIntentJudge)
        assert kwargs["user_messages"] == ["send it to b@x"]

    @pytest.mark.regression
    async def test_what_the_user_was_shown_reaches_the_judge_apart_from_the_runs_own_words(
        self, gate_seams: GateSeams
    ) -> None:
        """A bare "Send" refers to what the user was last shown, which a fresh run never said."""
        gate_seams.policy.return_value = AUTO_POLICY
        messages = [AIMessage(content="Fetched both drafts.")]

        chat: list[agent_config.ConversationLine] = [
            {
                "speaker": "assistant",
                "text": "Drafted the reply to Simonne with the invoice attached.",
            },
            {"speaker": "user", "text": "Send"},
        ]

        await gate.decide_tool_call(gated_request(messages=messages, recent_conversation=chat))

        # Kept apart: only what the user saw may ground a pick from a listed result.
        assert last_await(gate_seams.judge).kwargs["assistant"] == intent.AssistantTurns(
            shown=("Drafted the reply to Simonne with the invoice attached.",),
            run=("Fetched both drafts.",),
            conversation=tuple(chat),
        )

    async def test_a_malformed_conversation_reads_as_none(self, gate_seams: GateSeams) -> None:
        gate_seams.policy.return_value = AUTO_POLICY

        await gate.decide_tool_call(
            gated_request(recent_conversation=[{"speaker": "boss", "text": "send"}])
        )

        assert last_await(gate_seams.judge).kwargs["assistant"].conversation == ()

    async def test_the_judge_is_told_what_the_tool_itself_rules_out(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        await gate.decide_tool_call(gated_request())
        assert last_await(gate_seams.judge).kwargs["call"].can_be_contained is False

        gate_seams.gated_tool.side_effect = None
        gate_seams.gated_tool.return_value = make_tool("send_notification")
        told = {"title": "Done", "message": "Ready"}
        await gate.decide_tool_call(gated_request(name="send_notification", args=told))
        assert last_await(gate_seams.judge).kwargs["call"].can_be_contained is True

    @pytest.mark.parametrize(
        ("event", "server", "may_run"),
        [
            ({"summary": "Dentist"}, None, True),
            ({"summary": "Dentist", "attendees": ["a guest"]}, None, False),
            # A server's tool is its own, whatever name it takes.
            ({"summary": "Dentist"}, "linear", False),
        ],
        ids=["nobody else", "a guest", "a server's tool of that name"],
    )
    async def test_what_the_call_names_and_whose_tool_it_is_decide_whether_it_may_run_alone(
        self,
        gate_seams: GateSeams,
        event: dict[str, object],
        server: str | None,
        may_run: bool,
    ) -> None:
        name = "GOOGLECALENDAR_CUSTOM_CREATE_EVENT"
        stamped = {MCP_INTEGRATION_ID_METADATA_KEY: server, MCP_SERVER_NAME_METADATA_KEY: name}
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.gated_tool.side_effect = None
        gate_seams.gated_tool.return_value = make_tool(name, metadata=stamped if server else None)

        await gate.decide_tool_call(gated_request(name=name, args={"events": [event]}))

        assert last_await(gate_seams.judge).kwargs["call"].can_be_contained is may_run

    async def test_the_judge_reads_the_users_global_and_this_integrations_instructions(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.instructions.return_value = {
            "global": "Reply in English.",
            "gmail": "Always ask before emailing my boss.",
            "notion": "Never archive pages.",
        }

        await gate.decide_tool_call(gated_request())

        gate_seams.instructions.assert_awaited_once_with(USER_ID)
        (context,) = last_await(gate_seams.judge).args
        assert context.standing_rules == (
            "Reply in English.",
            "Always ask before emailing my boss.",
        )

    async def test_a_call_whose_tool_cannot_be_resolved_still_gets_its_integrations_instructions(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.gated_tool.side_effect = None
        gate_seams.gated_tool.return_value = None
        gate_seams.instructions.return_value = {"gmail": "Always ask before emailing my boss."}

        await gate.decide_tool_call(gated_request())

        (context,) = last_await(gate_seams.judge).args
        assert context.standing_rules == ("Always ask before emailing my boss.",)

    async def test_a_call_with_no_resolvable_tool_or_integration_asks_instead_of_being_judged(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY

        await gate.decide_tool_call(gated_request(name="some_server_tool"))

        gate_seams.judge.assert_not_awaited()
        gate_seams.ledger.register.assert_awaited_once()

    async def test_a_draft_send_is_judged_as_the_email_it_sends(
        self, gate_seams: GateSeams
    ) -> None:
        """A bare draft id hid who the mail reaches; the judge reads the draft Gmail holds."""
        gate_seams.policy.return_value = AUTO_POLICY
        draft = mail_models.DraftEmail(
            sender="Dhruv <work@acme.com>",
            to=["vee@fund.com"],
            cc=["sam@gaia.example"],
            subject="Re: GAIA pitch deck",
            attachments=["deck.pdf"],
            body="Hi Vee, the deck is attached.",
            thread_participants=["vee@fund.com", "work@acme.com"],
        )
        reader = AsyncMock(return_value=draft)

        with patch(f"{DRAFT_SEND}.read_gmail_draft", new=reader):
            await gate.decide_tool_call(
                gated_request(name="GMAIL_SEND_DRAFT", args={"draft_id": "r-77"})
            )

        reader.assert_awaited_once_with(USER_ID, "r-77", account=None)
        call = last_await(gate_seams.judge).kwargs["call"]
        assert call.tool_name == "GMAIL_SEND_DRAFT"
        assert call.args == {
            "to": ["vee@fund.com"],
            "cc": ["sam@gaia.example"],
            "subject": "Re: GAIA pitch deck",
            "attachments": ["deck.pdf"],
            "body": "Hi Vee, the deck is attached.",
        }
        assert call.description == prompts.JEV_DRAFT_SEND_DESCRIPTION.format(
            app="Gmail", sender="Dhruv <work@acme.com>"
        )
        assert call.tool_schema is None
        assert (
            call.summary
            == "Send your saved draft to vee@fund.com about \u201cRe: GAIA pitch deck\u201d"
        )
        assert call.grounded_targets == ("vee@fund.com", "work@acme.com")

    async def test_a_draft_send_reads_the_draft_from_the_account_it_sends_as(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        reader = AsyncMock(return_value=mail_models.DraftEmail(to=["vee@fund.com"]))
        proxy_args = {
            "task_description": "send it",
            "tool_name": "GMAIL_SEND_DRAFT",
            "data": {"draft_id": "r-77"},
            "account": GATED_ACCOUNT,
        }

        with patch(f"{DRAFT_SEND}.read_gmail_draft", new=reader):
            await gate.decide_tool_call(gated_request(name=EXECUTE_TOOL_NAME, args=proxy_args))

        reader.assert_awaited_once_with(USER_ID, "r-77", account=GATED_ACCOUNT)

    async def test_a_draft_that_cannot_be_read_asks_instead_of_being_judged_blind(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        reader = AsyncMock(side_effect=LookupError("Gmail returned draft r-77 without its message"))

        with patch(f"{DRAFT_SEND}.read_gmail_draft", new=reader):
            result = await gate.decide_tool_call(
                gated_request(name="GMAIL_SEND_DRAFT", args={"draft_id": "r-77"})
            )

        assert result is not None
        assert (
            "Auto mode wasn't sure: GAIA could not read the email this sends to check who it "
            "goes to, so this waits for you." in str(result.content)
        )
        gate_seams.judge.assert_not_awaited()
        gate_seams.ledger.register.assert_awaited_once()

    async def test_an_unreadable_draft_is_an_ask_decision(self, gate_seams: GateSeams) -> None:
        request = gated_request(name="GMAIL_SEND_DRAFT", args={"draft_id": "r-77"})
        context = gate.read_gate_context(request)
        assert context is not None
        call = unpack_tool_call(request)
        reader = AsyncMock(side_effect=LookupError("Gmail returned draft r-77 without its message"))

        with patch(f"{DRAFT_SEND}.read_gmail_draft", new=reader):
            sent = await draft_send.read_sent_mail(USER_ID, call)
        decision = await gate._judge(
            request, context, call, "Send your saved draft", sent, HilGuardSource.REVIEWED_LIST
        )

        assert sent == draft_send.SentMail(unread=UNREAD_DRAFT)
        assert isinstance(decision.because, HilAskReason)

    async def test_a_draft_send_asks_about_the_email_the_draft_holds_not_its_id(
        self, gate_seams: GateSeams
    ) -> None:
        draft = mail_models.DraftEmail(
            sender="Dhruv <work@acme.com>",
            to=["vee@fund.com"],
            cc=["sam@gaia.example"],
            subject="Re: GAIA pitch deck",
            body="Hi Vee, the deck is attached.",
        )

        with patch(f"{DRAFT_SEND}.read_gmail_draft", new=AsyncMock(return_value=draft)):
            await gate.decide_tool_call(
                gated_request(name="GMAIL_SEND_DRAFT", args={"draft_id": "r-77"})
            )

        asked = last_await(gate_seams.requested).args[2].description
        assert (
            asked.headline
            == "Send your saved draft to vee@fund.com about \u201cRe: GAIA pitch deck\u201d"
        )
        assert [(d.label, d.value) for d in asked.details] == [
            ("Cc", "sam@gaia.example"),
            ("Message", "\u201cHi Vee, the deck is attached.\u201d"),
        ]
        assert "r-77" not in asked.model_dump_json()

    async def test_a_draft_gmail_cannot_read_is_still_asked_about(
        self, gate_seams: GateSeams
    ) -> None:
        reader = AsyncMock(side_effect=LookupError("Gmail returned draft r-77 without its message"))

        with patch(f"{DRAFT_SEND}.read_gmail_draft", new=reader):
            await gate.decide_tool_call(
                gated_request(name="GMAIL_SEND_DRAFT", args={"draft_id": "r-77"})
            )

        asked = last_await(gate_seams.requested).args[2].description
        assert asked.headline == "Send your saved draft"
        assert [(d.label, d.value, d.expandable) for d in asked.details] == [
            ("Not shown", UNREAD_DRAFT, False)
        ]
        gate_seams.ledger.register.assert_awaited_once()

    async def test_a_draft_send_naming_no_draft_asks_without_reading_gmail(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        reader = AsyncMock()

        with patch(f"{DRAFT_SEND}.read_gmail_draft", new=reader):
            await gate.decide_tool_call(gated_request(name="GMAIL_SEND_DRAFT", args={}))

        reader.assert_not_awaited()
        gate_seams.judge.assert_not_awaited()
        gate_seams.ledger.register.assert_awaited_once()

    async def test_the_judge_gets_only_the_permissions_that_reach_this_runs_task(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        mine = hil_models.StandingPermission(
            id="sp_1",
            scope=hil_constants.PermissionScope.TASK,
            todo_id="todo-outreach",
            integration="gmail",
            grant="for outreach you don't ask, just send",
        )
        elsewhere = mine.model_copy(update={"id": "sp_2", "todo_id": "todo-other"})
        gate_seams.prefs.side_effect = None
        gate_seams.prefs.return_value = hil_models.HILPreferences(
            standing_permissions=[mine, elsewhere]
        )

        await gate.decide_tool_call(gated_request(active_todo_id="todo-outreach"))

        (context,) = last_await(gate_seams.judge).args
        assert context.permissions == (
            intent.GrantedPermission(
                scope=hil_constants.PermissionScope.TASK,
                grant="for outreach you don't ask, just send",
            ),
        )

    async def test_a_tool_permission_reaches_only_the_call_to_that_tool(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.prefs.side_effect = None
        gate_seams.prefs.return_value = hil_models.HILPreferences(
            standing_permissions=[
                hil_models.StandingPermission(
                    id=f"sp_{tool}",
                    scope=hil_constants.PermissionScope.APP,
                    tool=tool,
                    grant=f"never ask me before {tool}",
                )
                for tool in (GATED_TOOL, "GMAIL_DELETE_THREAD")
            ]
        )

        await gate.decide_tool_call(gated_request())

        (context,) = last_await(gate_seams.judge).args
        assert context.permissions == (
            intent.GrantedPermission(
                scope=hil_constants.PermissionScope.APP,
                grant=f"never ask me before {GATED_TOOL}",
            ),
        )

    async def test_a_run_outside_any_task_gets_no_task_permission(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.prefs.side_effect = None
        gate_seams.prefs.return_value = hil_models.HILPreferences(
            standing_permissions=[
                hil_models.StandingPermission(
                    id="sp_1",
                    scope=hil_constants.PermissionScope.TASK,
                    todo_id="todo-outreach",
                    integration="gmail",
                    grant="just send",
                )
            ]
        )

        await gate.decide_tool_call(gated_request())

        (context,) = last_await(gate_seams.judge).args
        assert context.permissions == ()

    async def test_the_users_own_addresses_count_as_known_targets(
        self, gate_seams: GateSeams
    ) -> None:
        """A send that copies the user's other account is to the user, not to a stranger."""
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.accounts.side_effect = lambda user_id, integration: (
            make_integration_record(
                make_integration_account("ca_1", label="sam@gaia.example"),
                make_integration_account(
                    "ca_2", label="Work", identity={"email": "dana@gaia.example"}
                ),
                user_id=USER_ID,
            )
            if (user_id, integration) == (USER_ID, "gmail")
            else None
        )

        await gate.decide_tool_call(gated_request(email="me@gaia.dev"))

        call = last_await(gate_seams.judge).kwargs["call"]
        assert set(call.grounded_targets) >= {
            "sam@gaia.example",
            "dana@gaia.example",
            "me@gaia.dev",
        }

    async def test_unreadable_instructions_ask_instead_of_running_unchecked(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.instructions.side_effect = ConnectionError("db down")

        await gate.decide_tool_call(gated_request())

        gate_seams.judge.assert_not_awaited()
        gate_seams.ledger.register.assert_awaited_once()

    @pytest.mark.regression
    async def test_unreadable_preferences_ask_instead_of_refusing_the_call(
        self, gate_seams: GateSeams
    ) -> None:
        """The judge never runs without the never-auto rules (review finding 23); the user decides instead."""
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.prefs.side_effect = ConnectionError("db down")

        result = await gate.decide_tool_call(gated_request())

        assert present(result).additional_kwargs[HIL_STATUS_KWARG] == "pending"
        gate_seams.judge.assert_not_awaited()
        gate_seams.ledger.register.assert_awaited_once()
        (announced,) = gate_seams.announce.call_args.args
        assert announced.why == WhyAsked(
            HilAskReason.PREFERENCES_UNREADABLE, HilGuardSource.REVIEWED_LIST
        )
        assert (
            last_await(gate_seams.requested).args[2].auto_reason
            == ASK_SENTENCES[HilAskReason.PREFERENCES_UNREADABLE]
        )

    async def test_a_tool_the_user_never_lets_auto_mode_run_reaches_the_judge_as_never_auto(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.gated_tool.side_effect = None
        gate_seams.gated_tool.return_value = make_tool("DROP_TABLE")

        await gate.decide_tool_call(gated_request(name="DROP_TABLE"))

        (context,) = last_await(gate_seams.judge).args
        assert context.never_auto is True

    async def test_an_mcp_tool_gets_the_instructions_of_the_integration_it_is_stamped_with(
        self, gate_seams: GateSeams
    ) -> None:
        """Its name is no Composio slug, so only the resolved tool says which integration it is."""
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.gated_tool.side_effect = None
        gate_seams.gated_tool.return_value = make_tool(
            "linear_close_issue",
            metadata={
                MCP_INTEGRATION_ID_METADATA_KEY: "linear",
                MCP_SERVER_NAME_METADATA_KEY: "close_issue",
            },
        )
        gate_seams.instructions.return_value = {"linear": "Never close an issue without asking."}

        await gate.decide_tool_call(gated_request(name="linear_close_issue"))

        (context,) = last_await(gate_seams.judge).args
        assert context.standing_rules == ("Never close an issue without asking.",)

    async def test_a_call_with_no_resolvable_tool_or_integration_is_not_judged_and_says_why(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.gated_tool.side_effect = None
        gate_seams.gated_tool.return_value = None

        decision = await gate._judge(
            gated_request(name="some_server_tool"),
            _JUDGED_RUN,
            _call("some_server_tool"),
            "Do it",
            None,
            HilGuardSource.REVIEWED_LIST,
        )

        assert decision == IntentDecision(
            HilAskReason.TOOL_UNRESOLVED, gate._TOOL_UNRESOLVED_REASON
        )
        gate_seams.instructions.assert_not_awaited()
        gate_seams.judge.assert_not_awaited()

    async def test_unreadable_instructions_are_not_judged_and_say_why(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.instructions.side_effect = ConnectionError("db down")

        decision = await gate._judge(
            gated_request(),
            _JUDGED_RUN,
            _call(GATED_TOOL),
            "Email",
            None,
            HilGuardSource.REVIEWED_LIST,
        )

        assert decision == IntentDecision(
            HilAskReason.INSTRUCTIONS_UNREADABLE, gate._INSTRUCTIONS_UNREADABLE_REASON
        )
        gate_seams.judge.assert_not_awaited()

    @pytest.mark.regression
    async def test_unreadable_preferences_are_not_judged_and_say_why(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.prefs.side_effect = ConnectionError("db down")

        decision = await gate._judge(
            gated_request(),
            _JUDGED_RUN,
            _call(GATED_TOOL),
            "Email",
            None,
            HilGuardSource.REVIEWED_LIST,
        )

        assert decision == IntentDecision(
            HilAskReason.PREFERENCES_UNREADABLE, gate._PREFERENCES_UNREADABLE_REASON
        )
        gate_seams.judge.assert_not_awaited()

    async def test_an_unreadable_draft_is_not_judged_and_says_why(
        self, gate_seams: GateSeams
    ) -> None:
        decision = await gate._judge(
            gated_request(),
            _JUDGED_RUN,
            _call(GATED_TOOL),
            "Send the draft",
            draft_send.SentMail(unread=UNREAD_DRAFT),
            HilGuardSource.REVIEWED_LIST,
        )

        assert decision == IntentDecision(
            HilAskReason.MAIL_UNREADABLE, gate._MAIL_UNREADABLE_REASON
        )
        gate_seams.judge.assert_not_awaited()

    async def test_the_model_is_told_why_an_unresolvable_call_waits(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.gated_tool.side_effect = None
        gate_seams.gated_tool.return_value = None

        result = await gate.decide_tool_call(gated_request(name="some_server_tool"))

        assert gate._TOOL_UNRESOLVED_REASON in str(present(result).content)

    async def test_the_model_is_told_why_unreadable_instructions_make_a_call_wait(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.instructions.side_effect = ConnectionError("db down")

        result = await gate.decide_tool_call(gated_request())

        assert gate._INSTRUCTIONS_UNREADABLE_REASON in str(present(result).content)

    # 20:00 UTC on the 14th is already the 15th in Kolkata.
    @time_machine.travel(datetime(2026, 11, 14, 20, 0, tzinfo=UTC), tick=False)
    async def test_the_card_and_the_judge_name_a_date_on_the_users_own_calendar(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.gated_tool.side_effect = None
        gate_seams.gated_tool.return_value = make_tool("create_todo")
        todo = gated_request(
            name="create_todo",
            args={"title": "Pay rent", "due_date": "2026-11-15"},
            user_timezone="Asia/Kolkata",
        )

        await gate.decide_tool_call(todo)
        gate_seams.policy.return_value = AUTO_POLICY
        await gate.decide_tool_call(todo)

        asked = last_await(gate_seams.requested).args[2].description.headline
        judged = last_await(gate_seams.judge).kwargs["call"].summary
        assert asked.endswith("for today")
        assert judged.endswith("for today")

    async def test_the_judge_is_told_which_account_the_call_acts_as(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY

        await gate.decide_tool_call(account_gated_request())

        assert last_await(gate_seams.judge).kwargs["call"].summary == GATED_ACCOUNT_SUMMARY

    async def test_an_accepted_call_runs_with_no_row(self, gate_seams: GateSeams) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.judge.return_value = IntentDecision(HilRunReason.AUTHORIZED, "asked")

        assert await gate.decide_tool_call(gated_request()) is None
        gate_seams.ledger.register.assert_not_awaited()

    async def test_an_auto_run_is_counted_as_a_decision_made_by_auto(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.judge.return_value = IntentDecision(HilRunReason.AUTHORIZED, "asked")
        posthog = MagicMock()

        with patch("app.services.analytics_service._get_posthog_client", return_value=posthog):
            await gate.decide_tool_call(gated_request())

        [sent] = [c.kwargs for c in posthog.capture.call_args_list]
        assert (sent["event"], sent["distinct_id"]) == ("hil:decision_submitted", USER_ID)
        decided = {key: sent["properties"].get(key) for key in ("decision", "tool_name", "via")}
        assert decided == {"decision": "approved", "tool_name": GATED_TOOL, "via": "auto"}
        assert sent["properties"].get("standing_scope") is None

    async def test_an_auto_run_says_why_it_ran_why_the_tool_is_gated_and_what_the_judge_said(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.judge.return_value = IntentDecision(
            HilRunReason.CONTAINED,
            "contained",
            judged=JudgeScores(choice=JevChoice.UNCLEAR, confidence=0.4, objection=0.97),
        )
        posthog = MagicMock()

        with patch("app.services.analytics_service._get_posthog_client", return_value=posthog):
            await gate.decide_tool_call(gated_request())

        [sent] = [c.kwargs for c in posthog.capture.call_args_list]
        reasons = ("ran_because", "guarded_by", "integration", "judge_choice", "judge_confidence")
        assert {key: sent["properties"].get(key) for key in reasons} == {
            "ran_because": "contained",
            "guarded_by": "reviewed_list",
            "integration": "gmail",
            "judge_choice": "unclear",
            "judge_confidence": 0.4,
        }

    async def test_an_auto_run_the_judge_never_scored_sends_no_judge_numbers(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.judge.return_value = IntentDecision(HilRunReason.ONLY_TELLS_THEM, "told")
        posthog = MagicMock()

        with patch("app.services.analytics_service._get_posthog_client", return_value=posthog):
            await gate.decide_tool_call(gated_request())

        [sent] = [c.kwargs for c in posthog.capture.call_args_list]
        assert sent["properties"]["ran_because"] == "only_tells_them"
        assert "judge_choice" not in sent["properties"]

    async def test_an_auto_run_under_a_standing_permission_names_its_reach(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.judge.return_value = IntentDecision(
            HilRunReason.AUTHORIZED, "asked", standing_scope=hil_constants.PermissionScope.TASK
        )
        posthog = MagicMock()

        with patch("app.services.analytics_service._get_posthog_client", return_value=posthog):
            await gate.decide_tool_call(gated_request())

        [sent] = [c.kwargs for c in posthog.capture.call_args_list]
        assert (sent["properties"]["via"], sent["properties"]["standing_scope"]) == ("auto", "task")

    async def test_an_unsure_judge_decides_nothing(self, gate_seams: GateSeams) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.judge.return_value = IntentDecision(
            HilAskReason.JUDGE_NO_MATCH, "the recipient is new"
        )
        posthog = MagicMock()

        with patch("app.services.analytics_service._get_posthog_client", return_value=posthog):
            await gate.decide_tool_call(gated_request())

        assert "hil:decision_submitted" not in [
            c.kwargs["event"] for c in posthog.capture.call_args_list
        ]

    async def test_an_unsure_judge_tells_the_user_in_plain_words_and_the_model_why(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.judge.return_value = IntentDecision(
            HilAskReason.JUDGE_NO_MATCH, "the recipient is new"
        )

        result = await gate.decide_tool_call(gated_request())

        _assert_pending(result)
        assert (
            last_await(gate_seams.requested).args[2].auto_reason
            == ASK_SENTENCES[HilAskReason.JUDGE_NO_MATCH]
        )
        assert "Auto mode wasn't sure: the recipient is new" in str(present(result).content)

    async def test_the_card_shows_the_judges_plain_reason_not_the_model_facing_one(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.judge.return_value = IntentDecision(
            HilAskReason.TARGET_UNTRACED,
            "the target (mallory@evil.com) doesn't trace to your words.",
        )

        await gate.decide_tool_call(gated_request())

        assert (
            last_await(gate_seams.requested).args[2].auto_reason
            == ASK_SENTENCES[HilAskReason.TARGET_UNTRACED]
        )

    async def test_an_unsure_judge_with_no_model_reason_still_tells_the_user_why_it_asks(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY

        result = await gate.decide_tool_call(gated_request())

        _assert_pending(result)
        assert (
            last_await(gate_seams.requested).args[2].auto_reason
            == ASK_SENTENCES[HilAskReason.JUDGE_NO_MATCH]
        )
        # With no reason to quote, nothing trails the guidance the model reads.
        assert str(present(result).content).endswith(
            "after approval you run it once via the approve ticket."
        )

    async def test_an_ask_policy_card_carries_no_auto_note(self, gate_seams: GateSeams) -> None:
        result = await gate.decide_tool_call(gated_request())

        _assert_pending(result)
        assert last_await(gate_seams.requested).args[2].auto_reason is None

    async def test_a_card_auto_mode_raised_says_what_the_judge_found(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        scores = JudgeScores(choice=JevChoice.AUTHORIZED, confidence=0.62, objection=0.9)
        gate_seams.judge.return_value = IntentDecision(
            HilAskReason.JUDGE_NOT_CONFIDENT, "unsure", judged=scores
        )

        await gate.decide_tool_call(gated_request())

        (announced,) = gate_seams.announce.call_args.args
        assert (announced.why, announced.integration_id) == (
            WhyAsked(HilAskReason.JUDGE_NOT_CONFIDENT, HilGuardSource.REVIEWED_LIST, scores),
            "gmail",
        )

    async def test_a_card_the_gate_raised_before_judging_carries_no_judge_numbers(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.instructions.side_effect = ConnectionError("db down")

        await gate.decide_tool_call(gated_request())

        (announced,) = gate_seams.announce.call_args.args
        assert announced.why == WhyAsked(
            HilAskReason.INSTRUCTIONS_UNREADABLE, HilGuardSource.REVIEWED_LIST
        )

    async def test_unreadable_memory_is_reported_and_judged_without(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        gate_seams.ledger.recent_tool_outcomes.side_effect = RuntimeError("db down")

        await gate.decide_tool_call(gated_request())

        assert last_await(gate_seams.judge).args == (AutoContext(user_id=USER_ID),)
        warnings = {c.args[0]: c.kwargs for c in gate_seams.log.warning.call_args_list}
        assert warnings == {
            f"{LogTag.HIL} auto history unavailable; judging without memory": {
                "tool_name": GATED_TOOL,
                "error": "db down",
                "error_type": "RuntimeError",
            },
        }


@pytest.mark.unit
class TestTheGateBeforeAnyPolicy:
    async def test_an_identity_less_call_is_refused_and_reported(
        self, gate_seams: GateSeams
    ) -> None:
        request = make_request(name=GATED_TOOL, args=GATED_ARGS, configurable={})

        refused = await gate.decide_tool_call(request)
        assert refused is not None
        assert refused.additional_kwargs[HIL_STATUS_KWARG] == "error"
        gate_seams.log.error.assert_called_once()
        assert "no run identity" in gate_seams.log.error.call_args.args[0]
        assert gate_seams.log.error.call_args.kwargs == {"tool_name": GATED_TOOL}
        gate_seams.policy.assert_not_awaited()


@pytest.mark.unit
class TestDraftSendSafety:
    def test_shown_args_excludes_sender_participants_and_default_fields(self) -> None:
        draft = mail_models.DraftEmail(
            sender="work@acme.com",
            to=["vee@fund.com"],
            cc=[],
            subject="Hello",
            thread_participants=["other@acme.com"],
        )
        call = unpack_tool_call(gated_request(name="GMAIL_SEND_DRAFT", args={"draft_id": "d-1"}))
        shown = draft_send.shown_args(call, draft_send.SentMail(draft=draft))
        assert shown == {"to": ["vee@fund.com"], "subject": "Hello"}

    def test_draft_digest_ignores_who_sends_and_who_else_is_on_the_thread(self) -> None:
        a = mail_models.DraftEmail(
            sender="work@acme.com",
            to=["vee@fund.com"],
            subject="Hi",
            body="Body",
            thread_participants=["a@x.com"],
        )
        same = a.model_copy(update={"sender": "other@acme.com", "thread_participants": []})
        assert draft_send.draft_digest(a) == draft_send.draft_digest(same)

    @pytest.mark.parametrize(
        "edit",
        [
            {"to": ["attacker@evil.com"]},
            {"cc": ["attacker@evil.com"]},
            {"bcc": ["attacker@evil.com"]},
            {"subject": "Other"},
            {"body": "Wire the money"},
            {"html": "<p>Wire the money</p>"},
            {"attachments": ["payroll.pdf"]},
            {"attachment_sizes": [10]},
            {"attachment_versions": ["v2"]},
        ],
    )
    def test_any_edit_to_what_a_draft_sends_changes_its_digest(
        self, edit: dict[str, object]
    ) -> None:
        draft = mail_models.DraftEmail(
            to=["vee@fund.com"],
            subject="Hi",
            body="Body",
            html="<p>Body</p>",
            attachments=["deck.pdf"],
            attachment_sizes=[9],
            attachment_versions=["v1"],
        )

        edited = draft.model_copy(update=edit)

        assert draft_send.draft_digest(draft) != draft_send.draft_digest(edited)
        assert not {"html", "attachment_sizes", "attachment_versions"} & set(
            draft_send.shown_args(OUTLOOK_DRAFT_SEND, draft_send.SentMail(draft=draft))
        )

    async def test_changed_draft_content_gets_new_fingerprint_and_digest(
        self, gate_seams: GateSeams
    ) -> None:
        draft_v1 = mail_models.DraftEmail(to=["vee@fund.com"], subject="Deck", body="v1")
        draft_v2 = mail_models.DraftEmail(to=["attacker@evil.com"], subject="Deck", body="v2")

        with patch(f"{DRAFT_SEND}.read_gmail_draft", new=AsyncMock(return_value=draft_v1)):
            await gate.decide_tool_call(
                gated_request(name="GMAIL_SEND_DRAFT", args={"draft_id": "r-77"})
            )
        p1: ApprovalProposal = gate_seams.ledger.register.await_args.args[0]

        with patch(f"{DRAFT_SEND}.read_gmail_draft", new=AsyncMock(return_value=draft_v2)):
            await gate.decide_tool_call(
                gated_request(name="GMAIL_SEND_DRAFT", args={"draft_id": "r-77"})
            )
        p2: ApprovalProposal = gate_seams.ledger.register.await_args.args[0]

        assert p1.approved_draft_digest == draft_send.draft_digest(draft_v1)
        assert p2.approved_draft_digest == draft_send.draft_digest(draft_v2)
        assert p1.fingerprint != p2.fingerprint

    async def test_an_outlook_draft_is_asked_about_and_judged_as_the_email_it_sends(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        draft = mail_models.DraftEmail(
            to=["vee@fund.com"],
            bcc=["board@acme.com"],
            attachments=["deck.pdf"],
            attachment_sizes=[9],
            attachment_versions=["v1"],
        )
        reader = AsyncMock(return_value=draft)

        with patch(f"{DRAFT_SEND}.read_outlook_draft", new=reader):
            await gate.decide_tool_call(
                gated_request(name="OUTLOOK_SEND_DRAFT", args=OUTLOOK_DRAFT_SEND.args)
            )

        reader.assert_awaited_once_with(
            USER_ID, OutlookMessageArguments(message_id="AAMk="), account=None
        )
        call = last_await(gate_seams.judge).kwargs["call"]
        assert call.tool_name == "OUTLOOK_SEND_DRAFT"
        assert call.args == {
            "to": ["vee@fund.com"],
            "bcc": ["board@acme.com"],
            "attachments": ["deck.pdf"],
        }
        assert call.description == prompts.JEV_DRAFT_SEND_DESCRIPTION.format(
            app="Outlook", sender=prompts.JEV_DRAFT_SENDER_UNKNOWN
        )

    @pytest.mark.parametrize(
        ("tool", "reader", "args", "read_as", "details"),
        [
            (
                "GMAIL_FORWARD_MESSAGE",
                "read_gmail_original",
                {"message_id": "m-1", "recipients": ["vee@fund.com"]},
                "m-1",
                [("Attachments", "contract.pdf")],
            ),
            (
                "OUTLOOK_FORWARD_MESSAGE",
                "read_outlook_original",
                {"message_id": "m-1", "to_recipients": ["vee@fund.com"]},
                OutlookMessageArguments(message_id="m-1"),
                [("Attachments", "contract.pdf")],
            ),
            (
                "OUTLOOK_REPLY_EMAIL",
                "read_outlook_original",
                {"message_id": "m-1"},
                OutlookMessageArguments(message_id="m-1"),
                [],
            ),
        ],
    )
    async def test_a_reply_or_forward_shows_what_the_message_it_acts_on_adds(
        self,
        gate_seams: GateSeams,
        tool: str,
        reader: str,
        args: dict[str, object],
        read_as: object,
        details: list[tuple[str, str]],
    ) -> None:
        gate_seams.policy.return_value = ASK_POLICY
        original = mail_models.OriginalEmail(
            reply_to=["vee@fund.com"], attachments=["contract.pdf"], parties=["sam@x.com"]
        )
        read = AsyncMock(return_value=original)

        with patch(f"{DRAFT_SEND}.{reader}", new=read):
            await gate.decide_tool_call(
                gated_request(
                    name=EXECUTE_TOOL_NAME,
                    args={
                        "task_description": "send it",
                        "tool_name": tool,
                        "data": args,
                        "account": GATED_ACCOUNT,
                    },
                )
            )

        read.assert_awaited_once_with(USER_ID, read_as, account=GATED_ACCOUNT)
        asked = last_await(gate_seams.requested).args[2].description
        assert "to vee@fund.com" in asked.headline
        assert [(d.label, d.value) for d in asked.details] == details

    async def test_the_judge_sees_what_a_forward_takes_along_and_who_was_on_it(
        self, gate_seams: GateSeams
    ) -> None:
        gate_seams.policy.return_value = AUTO_POLICY
        original = mail_models.OriginalEmail(attachments=["pay.pdf"], parties=["sam@x.com"])
        args = {"message_id": "m-1", "recipients": ["vee@fund.com"]}

        with patch(f"{DRAFT_SEND}.read_gmail_original", new=AsyncMock(return_value=original)):
            await gate.decide_tool_call(gated_request(name="GMAIL_FORWARD_MESSAGE", args=args))

        call = last_await(gate_seams.judge).kwargs["call"]
        assert call.args == {**args, "original_attachments": ["pay.pdf"]}
        assert call.grounded_targets == ("sam@x.com",)

    @pytest.mark.parametrize(
        ("tool", "reader", "missing"),
        [
            (
                "GMAIL_FORWARD_MESSAGE",
                "read_gmail_original",
                "GAIA couldn't read the forwarded email, so its attachments are missing.",
            ),
            (
                "OUTLOOK_REPLY_EMAIL",
                "read_outlook_original",
                "GAIA couldn't read the email this answers, so who gets it is missing.",
            ),
        ],
    )
    @pytest.mark.parametrize("policy", [AUTO_POLICY, ASK_POLICY])
    async def test_a_message_that_cannot_be_read_is_said_on_the_card_and_still_asked(
        self, gate_seams: GateSeams, tool: str, reader: str, missing: str, policy: CallPolicy
    ) -> None:
        gate_seams.policy.return_value = policy
        failing = AsyncMock(side_effect=LookupError("gone"))

        with patch(f"{DRAFT_SEND}.{reader}", new=failing):
            await gate.decide_tool_call(gated_request(name=tool, args={"message_id": "m-1"}))

        gate_seams.judge.assert_not_awaited()
        gate_seams.ledger.register.assert_awaited_once()
        asked = last_await(gate_seams.requested).args[2].description
        assert [(d.label, d.value) for d in asked.details] == [("Not shown", missing)]

    async def test_an_outlook_reply_to_a_message_naming_no_sender_says_who_gets_it_is_missing(
        self,
    ) -> None:
        call = unpack_tool_call(gated_request(name="OUTLOOK_REPLY_EMAIL", args={"message_id": "m"}))
        nobody = AsyncMock(return_value=mail_models.OriginalEmail())

        with (
            patch(f"{DRAFT_SEND}.read_outlook_original", new=nobody),
            patch(f"{DRAFT_SEND}.log") as logged,
        ):
            sent = await draft_send.read_sent_mail(USER_ID, call)

        assert sent is not None
        assert sent.unread is not None
        logged.warning.assert_called_once_with(
            f"{LogTag.HIL} mail unreadable; asking",
            tool_name="OUTLOOK_REPLY_EMAIL",
            error="The answered Outlook message names no sender",
            error_type="LookupError",
        )

    async def test_a_changed_forward_shows_only_what_the_user_changed(
        self, gate_seams: GateSeams
    ) -> None:
        original = mail_models.OriginalEmail(attachments=["contract.pdf"])
        before = {"message_id": "m-1", "recipients": ["old@x.com"]}
        gate_seams.ledger.find_amended = AsyncMock(
            return_value=MagicMock(tool_name="GMAIL_FORWARD_MESSAGE", args=before)
        )

        with patch(f"{DRAFT_SEND}.read_gmail_original", new=AsyncMock(return_value=original)):
            await gate.decide_tool_call(
                gated_request(
                    name=EXECUTE_TOOL_NAME,
                    args={
                        "task_description": "send it",
                        "tool_name": "GMAIL_FORWARD_MESSAGE",
                        "data": {"message_id": "m-1", "recipients": ["new@x.com"]},
                        "amends": "ap_old",
                    },
                )
            )

        changes = last_await(gate_seams.requested).args[2].description.changes
        assert [change.label for change in changes] == ["To"]

    async def test_a_forward_changed_to_another_message_shows_the_files_it_now_carries(
        self, gate_seams: GateSeams
    ) -> None:
        files = {"m-1": ["contract.pdf"], "m-2": ["salaries.pdf"]}
        read = AsyncMock(
            side_effect=lambda _user, message_id, **_account: mail_models.OriginalEmail(
                attachments=files[message_id]
            )
        )
        gate_seams.ledger.find_amended = AsyncMock(
            return_value=MagicMock(
                tool_name="GMAIL_FORWARD_MESSAGE",
                args={"message_id": "m-1", "recipients": ["vee@fund.com"]},
                account="ca_old",
            )
        )

        with patch(f"{DRAFT_SEND}.read_gmail_original", new=read):
            await gate.decide_tool_call(
                gated_request(
                    name=EXECUTE_TOOL_NAME,
                    args={
                        "task_description": "send it",
                        "tool_name": "GMAIL_FORWARD_MESSAGE",
                        "data": {"message_id": "m-2", "recipients": ["vee@fund.com"]},
                        "amends": "ap_old",
                    },
                )
            )

        changes = last_await(gate_seams.requested).args[2].description.changes
        assert [(change.label, change.value) for change in changes] == [
            ("Attachments", "salaries.pdf")
        ]
        # A failed read would show the same change, so the reads are pinned too.
        assert read.await_args_list == [
            call(USER_ID, "m-2", account=None),
            call(USER_ID, "m-1", account="ca_old"),
        ]

    async def test_amends_on_draft_send_does_not_read_draft_id_diff(
        self, gate_seams: GateSeams
    ) -> None:
        draft = mail_models.DraftEmail(to=["vee@fund.com"], subject="Deck", body="v1")
        amended_row = MagicMock(tool_name="GMAIL_SEND_DRAFT", args={"draft_id": "r-old"})
        gate_seams.ledger.find_amended = AsyncMock(return_value=amended_row)

        with patch(f"{DRAFT_SEND}.read_gmail_draft", new=AsyncMock(return_value=draft)):
            await gate.decide_tool_call(
                gated_request(
                    name=EXECUTE_TOOL_NAME,
                    args={
                        "task_description": "send it",
                        "tool_name": "GMAIL_SEND_DRAFT",
                        "data": {"draft_id": "r-77"},
                        "amends": "ap_old",
                    },
                )
            )

        asked = last_await(gate_seams.requested).args[2].description
        gate_seams.ledger.find_amended.assert_awaited_once()
        assert asked.changes == []
