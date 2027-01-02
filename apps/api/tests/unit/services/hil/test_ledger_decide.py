"""Ledger decide: CAS commit, stale-v refresh, queued approvals, no execution yet."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from unittest.mock import AsyncMock, MagicMock, Mock, call, patch
from uuid import UUID

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError
import pytest
import time_machine

from app.agents.core.background.executor_channel import ExecutorInbox
from app.agents.core.background.executor_queue import hold_run_alive
from app.agents.core.outcome_review import finish_gate
from app.agents.tools.execute.dispatch import ToolExecutionResult, ToolSpace
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.agents import AgentTag, wrap_agent_payload
from app.constants.cache import (
    EXECUTOR_BUSY_PREFIX,
    EXECUTOR_BUSY_TTL,
    EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS,
)
from app.constants.connectors import RUN_CONNECTOR_TOOL
from app.constants.hil import (
    CONNECTED_APP_OWNER,
    DECISION_HANDOFF_LEASE,
    STAMPS_CHANGED,
    ApprovalDecision,
)
from app.constants.log_tags import LogTag
from app.models.conversation_log_models import ApprovalDecided, ApprovalRequested
from app.models.execute_models import (
    AllowedEffect,
    DispatchError,
    DispatchErrorKind,
    Exposure,
    ToolEffect,
)
from app.models.hil_models import ApprovalLedgerDocument
from app.models.user_models import AuthenticatedUser
from app.override.langgraph_bigtool.utils import State
from app.schemas.hil_schemas import (
    ApprovalDecisionRequest,
    BatchDecisionItem,
    BatchDecisionOutcome,
    DecisionRefusal,
)
from app.services.conversation.screen import decided_status
from app.services.conversation.work_log import DecisionTaken
from app.services.hil import errors as hil_errors, ledger_decide
from app.services.hil.errors import (
    ApprovalRequestForbiddenError,
    ApprovalRequestNotFoundError,
    LedgerDriftError,
    LedgerWakeUndeliveredError,
    NothingDoneError,
    ToolAlwaysAsksError,
)
from app.services.hil.ledger_decide import (
    STALLED_EXECUTING_MINUTES,
    LedgerDecision,
    RedeemResult,
    _wake_agent,
    cancel_ledger_approvals,
    decide_ledger,
    decide_ledger_batch,
    end_unledgered_approval,
    hand_off_stale_decision,
    reconcile_conversation_ledger,
    redeem_approved,
    revoke_ticket,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.hil import (
    ApprovalDecided as ApprovalDecidedEvent,
    HilDecisionSubmitted,
    HilRevoked,
)
from shared.py.approvals import ActionResult, ApprovalDecider, ApprovalOutcome, ApprovalStatus
from tests.connector_factories import make_connector_doc, make_connector_spec, stored_connectors
from tests.helpers import last_await, ledger_facts, value_error_match
from tests.unit.services.conversation.log_helpers import described

pytestmark = pytest.mark.usefixtures("no_stored_home_timezone")

MODULE = "app.services.hil.ledger_decide"
RUNNER = "app.agents.core.background.executor_runner"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
OTHER_USER_ID = "6812f0b3c9a14e2b7d5a91c2"
THIRD_USER_ID = "6812f0b3c9a14e2b7d5a91c9"
# The executor run a ticket is redeemed on.
RUN_CONFIG: RunnableConfig = {
    "configurable": {
        "thread_id": "executor_conv-1",
        "user_id": USER_ID,
        "conversation_id": "conv-1",
    }
}


# How a redeem whose action may or may not have run opens its answer.
UNKNOWN_FINISHED = (
    "This approval is finished: its call may or may not have run, and this id never runs again."
)


@pytest.fixture(autouse=True)
def logged_decisions() -> Iterator[dict[str, ApprovalDecided]]:
    """Serve the conversation log's approval decisions; the first one per approval stands.

    A row the test built already decided stands decided in the log too: the ledger only
    ever follows the log, so the two agree on every approval this path reads.
    """
    decided: dict[str, ApprovalDecided] = {}

    async def _row(approval_id: str) -> object:
        # The module's current binding: the repo mock the running test patched in.
        read = vars(ledger_decide)["approval_ledger_repository"].get_by_approval_id
        assert isinstance(read, Mock)
        if read.side_effect is None:
            return read.return_value
        if callable(read.side_effect):
            return await read.side_effect(approval_id)
        return None  # a sequence the code under test consumes; the test seeds the log itself

    async def _in_its_conversation(conversation_id: str, user_id: str, approval_id: str) -> bool:
        """Whether the log is addressed by the approval's own conversation and user."""
        row = await _row(approval_id)
        row_conversation = getattr(row, "conversation_id", None)
        if not isinstance(row_conversation, str):
            return True  # no row to check the address against
        return (conversation_id, user_id) == (row_conversation, getattr(row, "user_id", None))

    async def _from_row(approval_id: str) -> ApprovalDecided | None:
        row = await _row(approval_id)
        outcome = getattr(row, "outcome", None)
        if not isinstance(outcome, ApprovalOutcome):
            return None
        action = getattr(row, "action", None)
        return ApprovalDecided(
            id=f"approval:{approval_id}:decided",
            approval_id=approval_id,
            outcome=outcome,
            action=action if isinstance(action, ActionResult) else None,
        )

    async def _decide(
        conversation_id: str,
        user_id: str,
        approval_id: str,
        outcome: ApprovalOutcome,
        decider: ApprovalDecider | None,
        *,
        feedback: str | None = None,
    ) -> DecisionTaken:
        assert await _in_its_conversation(conversation_id, user_id, approval_id)
        stands = decided.get(approval_id) or await _from_row(approval_id)
        if stands is not None:
            decided[approval_id] = stands
            return DecisionTaken(stands=stands, taken=False)
        decided[approval_id] = ApprovalDecided(
            id=f"approval:{approval_id}:decided",
            approval_id=approval_id,
            outcome=outcome,
            decider=decider,
            feedback=feedback,
        )
        return DecisionTaken(stands=decided[approval_id], taken=True)

    async def _read(conversation_id: str, user_id: str, approval_id: str) -> ApprovalDecided | None:
        if not await _in_its_conversation(conversation_id, user_id, approval_id):
            return None
        return decided.get(approval_id) or await _from_row(approval_id)

    async def _acted(
        conversation_id: str, user_id: str, approval_id: str, action: ActionResult
    ) -> None:
        assert await _in_its_conversation(conversation_id, user_id, approval_id)
        decided[approval_id] = ApprovalDecided(
            id=f"approval:{approval_id}:acted",
            approval_id=approval_id,
            outcome=ApprovalOutcome.APPROVED,
            decider=ApprovalDecider.USER,
            action=action,
        )

    async def _status(
        conversation_id: str, user_id: str, approval_id: str, now: datetime
    ) -> ApprovalStatus:
        stands = await _read(conversation_id, user_id, approval_id)
        return ApprovalStatus.WAITING if stands is None else decided_status(stands)

    with (
        patch(f"{MODULE}.record_approval_decided", new=AsyncMock(side_effect=_decide)),
        patch(f"{MODULE}.logged_decision", new=AsyncMock(side_effect=_read)),
        patch(f"{MODULE}.record_approved_action_ended", new=AsyncMock(side_effect=_acted)),
        patch(f"{MODULE}.logged_status", new=AsyncMock(side_effect=_status)),
    ):
        yield decided


@pytest.fixture(autouse=True)
def stopped_after_deciding() -> Iterator[set[str]]:
    """Serve which approvals a Stop logged after their decision covers; a test adds the ones the user stopped."""
    stopped: set[str] = set()

    async def _stopped(conversation_id: str, user_id: str, approval_id: str) -> bool:
        return approval_id in stopped

    with patch(f"{MODULE}.stopped_since_decided", new=AsyncMock(side_effect=_stopped)):
        yield stopped


def _row(**overrides: Any) -> MagicMock:
    row = MagicMock()
    row.approval_id = "ap_abc"
    row.conversation_id = "conv-1"
    row.user_id = USER_ID
    row.tool_name = "GMAIL_SEND_EMAIL"
    row.tool_key = "GMAIL_SEND_EMAIL"
    row.args = {"to": "b@x"}
    row.summary = "Send it"
    row.outcome = None
    row.action = None
    row.v = 3
    row.decided_at = None
    row.feedback = None
    row.owner_run_type = ""
    row.owner_id = ""
    row.task_id = None
    # Real datetime: the decision path computes card age from it, and a
    # MagicMock would TypeError on the subtraction, hiding real type errors.
    row.created_at = datetime.now(UTC)
    for key, value in overrides.items():
        setattr(row, key, value)
    # The row's derived reads, from its own outcome and action (a MagicMock has its own class).
    type(row).standing = ApprovalLedgerDocument.standing
    type(row).live = ApprovalLedgerDocument.live
    return row


def _decision_events(capture: MagicMock) -> list[tuple[UserId, HilDecisionSubmitted]]:
    """Return the decision funnel events among everything captured, in order."""
    return [
        (call.args[0], call.args[1])
        for call in capture.call_args_list
        if isinstance(call.args[1], HilDecisionSubmitted)
    ]


def _leasing(repo: MagicMock) -> AsyncMock:
    """Serve claim_delivery as the repo does for a pending row: the row, its hand-off begun now."""

    async def _claim(approval_id: str, now: datetime, lease: timedelta) -> object:
        read = repo.get_by_approval_id
        row = await read.side_effect(approval_id) if read.side_effect else read.return_value
        if row is None or row.outcome is not None:
            return None
        if isinstance(row, ApprovalLedgerDocument):
            return row.model_copy(update={"delivering_since": now})
        row.delivering_since = now
        return row

    return AsyncMock(side_effect=_claim)


def _repo(row: Any = None) -> MagicMock:
    repo = MagicMock()
    repo.get_by_approval_id = AsyncMock(return_value=row)
    repo.claim_delivery = _leasing(repo)
    repo.finish_delivery = AsyncMock()
    repo.settle = AsyncMock(return_value=True)
    repo.finish_action = AsyncMock(return_value=True)
    repo.list_stalled_executing = AsyncMock(return_value=[])
    return repo


@pytest.mark.unit
class TestDecideLedger:
    async def test_a_yes_on_an_approval_its_ended_run_withdrew_is_not_applied(
        self, logged_decisions: dict[str, ApprovalDecided]
    ) -> None:
        """A run that ended while its approval waited withdrew it: a later tap ends it as withdrawn, never runs it."""
        from app.services.hil.ledger_decide import decide_ledger

        repo = _repo(_row())
        with (
            patch(f"{MODULE}.approval_ledger_repository", new=repo),
            patch(f"{MODULE}.logged_status", new=AsyncMock(return_value=ApprovalStatus.WITHDRAWN)),
            patch(f"{MODULE}._deliver_ticket", new=AsyncMock()) as deliver,
        ):
            decision = await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

        assert (decision.committed, decision.outcome) == (False, ApprovalOutcome.WITHDRAWN)
        stands = logged_decisions["ap_abc"]
        assert (stands.outcome, stands.decider) == (ApprovalOutcome.WITHDRAWN, None)
        deliver.assert_not_awaited()

    async def test_approve_delivery_failure_reaches_the_tap(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger

        repo = _repo(_row())
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(
                ledger_decide,
                "_deliver_ticket",
                new=AsyncMock(side_effect=RuntimeError("redis down")),
            ),
            pytest.raises(RuntimeError, match="redis down"),
        ):
            await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

    async def test_unknown_id_raises_not_found(self) -> None:
        from app.services.hil.errors import ApprovalRequestNotFoundError
        from app.services.hil.ledger_decide import decide_ledger

        with (
            patch(f"{MODULE}.approval_ledger_repository", new=_repo(None)),
            pytest.raises(ApprovalRequestNotFoundError),
        ):
            await decide_ledger("ap_nope", user_id=USER_ID, kind="approve", via="card")


@pytest.mark.unit
async def test_a_decision_is_taken_in_the_conversation_log_with_the_users_words(
    logged_decisions: dict[str, ApprovalDecided],
) -> None:
    with (
        patch.object(ledger_decide, "approval_ledger_repository", new=_repo(_row())),
        patch.object(ledger_decide, "_deliver_verdict", new=AsyncMock()),
    ):
        await ledger_decide.decide_ledger(
            "ap_abc", user_id=USER_ID, kind="deny", feedback="not now", via="card"
        )
    stands = logged_decisions["ap_abc"]
    assert (stands.outcome, stands.decider, stands.feedback) == (
        ApprovalOutcome.DENIED,
        ApprovalDecider.USER,
        "not now",
    )


@pytest.mark.unit
class TestDecisionSubmittedEvent:
    async def test_approve_emits_event_with_user_id(self) -> None:
        """Same attribution rule as revoke: the decide path resolves its user from the row, so the event must carry that id explicitly."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger

        repo = _repo(_row())
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()),
            patch.object(ledger_decide, "capture") as capture,
        ):
            outcome = await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

        assert outcome.committed is True
        [(user_id, event)] = _decision_events(capture)
        assert user_id == UserId(USER_ID)
        assert isinstance(event, HilDecisionSubmitted)
        assert event.approval_id == "ap_abc"
        assert event.decision == "approved"
        assert event.ledger_version == 4
        assert event.card_age_seconds is not None
        assert event.card_age_seconds < 60

    @pytest.mark.regression
    async def test_the_decision_names_its_tool_and_where_it_was_made(self) -> None:
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=_repo(_row())),
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()),
            patch.object(ledger_decide, "capture") as capture,
        ):
            await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="chat")

        event = _decision_events(capture)[-1][1]
        assert (event.tool_name, event.via) == ("GMAIL_SEND_EMAIL", "chat")

    @pytest.mark.regression
    async def test_a_batch_review_decision_is_marked_as_the_batch(self) -> None:
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=_repo(_row())),
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()),
            patch.object(ledger_decide, "capture") as capture,
        ):
            await decide_ledger_batch(
                USER_ID,
                [BatchDecisionItem(approval_id="ap_abc", decision="approve", feedback=None)],
            )

        assert _decision_events(capture)[-1][1].via == "batch"

    async def test_deny_emits_deny_decision(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger

        repo = _repo(_row())
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "_wake_agent", new=AsyncMock()),
            patch.object(ledger_decide, "capture") as capture,
        ):
            await decide_ledger("ap_abc", user_id=USER_ID, kind="deny", via="card")

        assert isinstance(_decision_events(capture)[-1][1], HilDecisionSubmitted)
        assert _decision_events(capture)[-1][1].decision == "denied"

    async def test_a_committed_decision_is_counted_once_as_the_users_approval_decision(
        self, seams: "LedgerSeams"
    ) -> None:
        seams.rows["ap_1"] = _doc()

        await decide_ledger("ap_1", user_id=USER_ID, kind="deny", feedback="no", via="card")
        await decide_ledger("ap_1", user_id=USER_ID, kind="approve", via="card")

        decided = [
            call.args
            for call in seams.capture.call_args_list
            if isinstance(call.args[1], ApprovalDecidedEvent)
        ]
        assert decided == [(UserId(USER_ID), ApprovalDecidedEvent(outcome=ApprovalOutcome.DENIED))]

    async def test_a_batch_is_counted_once_with_how_many_it_resolved(
        self, seams: "LedgerSeams"
    ) -> None:
        seams.rows["ap_1"] = _doc(approval_id="ap_1")
        seams.decisions["ap_2"] = ApprovalDecided(
            id="approval:ap_2:decided", approval_id="ap_2", outcome=ApprovalOutcome.EXPIRED
        )
        seams.rows["ap_2"] = _doc(approval_id="ap_2")
        items = [
            BatchDecisionItem(approval_id="ap_1", decision="approve"),
            BatchDecisionItem(approval_id="ap_2", decision="approve"),
        ]

        await decide_ledger_batch(USER_ID, items)

        events = [call.args for call in seams.capture.call_args_list]
        assert (
            UserId(USER_ID),
            ApprovalDecidedEvent(batch=True, decisions=2, resolved=1),
        ) in events
        events = [call.args[1] for call in seams.capture.call_args_list]
        assert ApprovalDecidedEvent(outcome=ApprovalOutcome.APPROVED) in events

    async def test_uncommitted_decisions_emit_nothing(self) -> None:
        """A decision the log already took decides nothing — an event would count attempts as successes."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger

        decided_repo = _repo(_row(outcome=ApprovalOutcome.DENIED))
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=decided_repo),
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()),
            patch.object(ledger_decide, "capture") as capture,
        ):
            outcome = await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

        assert outcome.committed is False
        capture.assert_not_called()


@pytest.mark.unit
class TestConversationFlagSync:
    async def test_empty_owner_never_matches_any_user(self) -> None:
        from app.services.hil.errors import ApprovalRequestForbiddenError
        from app.services.hil.ledger_decide import decide_ledger

        repo = _repo(_row(user_id=""))
        with (
            patch(f"{MODULE}.approval_ledger_repository", new=repo),
            pytest.raises(ApprovalRequestForbiddenError),
        ):
            await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

        repo.settle.assert_not_awaited()

    async def test_a_plain_no_starts_no_run_and_reaches_only_a_live_one(self) -> None:
        """Regression for run 6 bug 25: a started run re-reported the no and invited a yes."""
        from app.services.hil.ledger_decide import decide_ledger

        row = _row()
        with (
            patch(f"{MODULE}.approval_ledger_repository", new=_repo(row)),
            patch(f"{MODULE}._deliver_ticket", new=AsyncMock()),
            patch(f"{MODULE}._deliver_verdict", new=AsyncMock()) as deliver,
            patch(f"{MODULE}._wake_agent", new=AsyncMock()) as wake,
        ):
            outcome = await decide_ledger("ap_abc", user_id=USER_ID, kind="deny", via="chat")

        assert outcome.committed is True
        deliver.assert_not_awaited()
        wake.assert_awaited_once_with(row, ApprovalOutcome.DENIED, None)

    async def test_deny_delivers_verdict_to_start_idle_run(self) -> None:
        """A no that asks for something else must reach the agent even when idle: there is work to do."""
        from app.services.hil.ledger_decide import decide_ledger

        row = _row()
        with (
            patch(f"{MODULE}.approval_ledger_repository", new=_repo(row)),
            patch(f"{MODULE}._deliver_ticket", new=AsyncMock()),
            patch(f"{MODULE}._deliver_verdict", new=AsyncMock()) as deliver,
            patch(f"{MODULE}._wake_agent", new=AsyncMock()) as wake,
        ):
            outcome = await decide_ledger(
                "ap_abc", user_id=USER_ID, kind="deny", feedback="nope", via="card"
            )

        assert outcome.committed is True
        deliver.assert_awaited_once()
        assert last_await(deliver).args[1] is ApprovalOutcome.DENIED
        assert "nope" in str(last_await(deliver).args[2])
        wake.assert_not_awaited()

    async def test_deny_delivery_failure_raises(self) -> None:
        from app.services.hil.ledger_decide import _deliver_verdict

        with (
            patch(
                "app.agents.core.background.executor_runner.deliver_to_executor",
                new=AsyncMock(side_effect=RuntimeError("redis down")),
            ),
            pytest.raises(RuntimeError, match="redis down"),
        ):
            await _deliver_verdict(_row(), ApprovalOutcome.DENIED, "nope")

    async def test_reconcile_heals_stalled_only(self) -> None:
        """Orphaned APPROVED rows are left alone: the ticket lives in model context and only a redeem runs the envelope — never re-nudge."""
        from app.services.hil.ledger_decide import reconcile_conversation_ledger

        stalled = _row(approval_id="ap_old")
        stalled.outcome = ApprovalOutcome.APPROVED
        stalled.action = ActionResult.EXECUTING
        orphan = _row(approval_id="ap_orphan")
        orphan.outcome = ApprovalOutcome.APPROVED
        orphan.action = None
        repo = _repo()
        repo.list_stalled_executing = AsyncMock(return_value=[stalled])
        repo.settle = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        with (
            patch(f"{MODULE}.approval_ledger_repository", new=repo),
            patch(f"{MODULE}._deliver_ticket", new=AsyncMock()) as deliver,
            patch(f"{MODULE}._wake_agent", new=AsyncMock()) as wake,
        ):
            await reconcile_conversation_ledger("conv-1")

        repo.finish_action.assert_awaited_once_with("ap_old", ActionResult.UNKNOWN)
        deliver.assert_not_awaited()
        assert wake.await_count == 1

    async def test_reconcile_scopes_stalled_scan_to_conversation(self) -> None:
        # The stalled scan must not read every conversation's stalls on each
        # tap: scope rides in the query, not a Python-side discard.
        from app.services.hil.ledger_decide import reconcile_conversation_ledger

        repo = _repo()
        repo.list_stalled_executing = AsyncMock(return_value=[])
        repo.settle = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        with (
            patch(f"{MODULE}.approval_ledger_repository", new=repo),
            patch(f"{MODULE}._deliver_ticket", new=AsyncMock()) as deliver,
        ):
            await reconcile_conversation_ledger("conv-1")

        repo.list_stalled_executing.assert_awaited_once()
        assert last_await(repo.list_stalled_executing).args[1] == "conv-1"
        repo.settle.assert_not_awaited()
        deliver.assert_not_awaited()


@pytest.mark.unit
class TestRedeemExecution:
    def _redeem_repo(self) -> MagicMock:
        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=None))
        repo.claim_executing = AsyncMock(return_value=True)
        repo.settle = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        return repo

    def _redeem_kwargs(self) -> dict[str, Any]:
        return {
            "user_id": USER_ID,
            "conversation_id": "conv-1",
            "caller": "executor_conv-1",
            "run_config": RUN_CONFIG,
        }

    async def test_provider_timeout_lands_unknown_never_failed(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        timeout_result = MagicMock(
            ok=False,
            output=None,
            error=DispatchError(kind=DispatchErrorKind.TIMEOUT, detail="slow", hint="x"),
        )
        repo = self._redeem_repo()
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(
                ledger_decide, "dispatch_tool", new=AsyncMock(return_value=timeout_result)
            ),
        ):
            result = await redeem_approved("ap_abc", **self._redeem_kwargs())

        repo.finish_action.assert_awaited_once_with("ap_abc", ActionResult.UNKNOWN)
        assert result.ok is False
        assert result.action == ActionResult.UNKNOWN
        assert "never auto-retried" in result.detail

    async def test_an_unreadable_profile_stops_the_redeem_before_the_approval_is_claimed(
        self,
    ) -> None:
        """Regression: the profile read ran after the claim, so a read failure consumed the approval as UNKNOWN with nothing dispatched."""
        repo = self._redeem_repo()
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
            patch(
                "app.memory.user_time.user_repository.get",
                new=AsyncMock(side_effect=ConnectionError("profile store down")),
            ),
            pytest.raises(ConnectionError, match="profile store down"),
        ):
            await redeem_approved("ap_abc", **self._redeem_kwargs())

        dispatch.assert_not_awaited()
        repo.claim_executing.assert_not_awaited()
        repo.finish_action.assert_not_awaited()

    async def test_an_approval_with_a_change_never_runs_its_stored_call(
        self, logged_decisions: dict[str, ApprovalDecided]
    ) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        logged_decisions["ap_abc"] = ApprovalDecided(
            id="approval:ap_abc:decided",
            approval_id="ap_abc",
            outcome=ApprovalOutcome.APPROVED,
            feedback="cc finance",
        )
        repo = self._redeem_repo()
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
        ):
            result = await redeem_approved("ap_abc", **self._redeem_kwargs())

        assert result.ok is False
        assert "'cc finance'" in result.detail
        dispatch.assert_not_awaited()
        repo.claim_executing.assert_not_awaited()

    async def test_a_click_that_commits_more_than_the_user_approved_never_runs(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        approved = {"index": 4, "label": "Continue", "site": "shop.test", "kind": "submit"}
        repo = _repo(
            _row(
                outcome=ApprovalOutcome.APPROVED,
                action=None,
                tool_name="browser_submit",
                args=approved,
            )
        )
        repo.claim_executing = AsyncMock(return_value=True)

        async def page_now(
            tool_name: str, args: dict[str, object], user_id: str, conversation_id: str
        ) -> dict[str, object]:
            return {**args, "kind": "pay"}

        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "stamped", new=page_now),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
        ):
            result = await redeem_approved("ap_abc", **self._redeem_kwargs())

        assert result.ok is False
        assert "kind 'submit' is now 'pay'" in result.detail
        dispatch.assert_not_awaited()
        repo.claim_executing.assert_not_awaited()

    async def test_redeem_failed_transition_still_returns_state(
        self, logged_decisions: dict[str, ApprovalDecided]
    ) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        logged_decisions["ap_abc"] = ApprovalDecided(
            id="approval:ap_abc:decided", approval_id="ap_abc", outcome=ApprovalOutcome.APPROVED
        )
        ok_result = MagicMock(ok=True, output="sent", error=None)
        repo = self._redeem_repo()
        repo.settle = AsyncMock(return_value=False)
        repo.finish_action = AsyncMock(return_value=False)
        reconciled = _row()
        reconciled.outcome = ApprovalOutcome.APPROVED
        reconciled.action = ActionResult.UNKNOWN
        approved = _row()
        approved.outcome = ApprovalOutcome.APPROVED
        approved.action = None
        repo.get_by_approval_id = AsyncMock(side_effect=[approved, reconciled])
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock(return_value=ok_result)),
        ):
            result = await redeem_approved("ap_abc", **self._redeem_kwargs())

        assert result.ok is False
        assert result.detail.startswith(UNKNOWN_FINISHED)

    @pytest.mark.regression
    @pytest.mark.parametrize(
        "action", [ActionResult.UNKNOWN, ActionResult.FAILED, ActionResult.EXECUTED]
    )
    async def test_a_ticket_whose_action_ended_reads_finished_so_a_retry_asks_afresh(
        self, action: ActionResult
    ) -> None:
        """Regression: a retry read an unknown row as unconfirmed and never proposed the gated call again."""
        repo = self._redeem_repo()
        repo.get_by_approval_id = AsyncMock(
            return_value=_row(outcome=ApprovalOutcome.APPROVED, action=action)
        )
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
        ):
            result = await redeem_approved("ap_abc", **self._redeem_kwargs())

        dispatch.assert_not_awaited()
        assert result.ok is False
        assert result.action is action
        assert "This approval is finished" in result.detail
        assert "Nothing is pending on it" in result.detail
        assert "make the call again" in result.detail
        assert "instead of retrying" not in result.detail
        # Only a call that may or may not have run warns that doing it twice could harm.
        assert result.detail.endswith(
            "check whether it landed before making it again."
            if action is ActionResult.UNKNOWN
            else "that is a new request, gated like any other call."
        )

    async def test_a_redeem_that_raised_says_the_approval_is_finished(self) -> None:
        repo = self._redeem_repo()
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(
                ledger_decide, "dispatch_tool", new=AsyncMock(side_effect=RuntimeError("boom"))
            ),
        ):
            result = await redeem_approved("ap_abc", **self._redeem_kwargs())

        repo.finish_action.assert_awaited_once_with("ap_abc", ActionResult.UNKNOWN)
        assert result.action is ActionResult.UNKNOWN
        assert "RuntimeError: boom" in result.detail
        assert "This approval is finished" in result.detail

    async def test_a_lost_claim_on_an_ended_action_reads_finished(
        self, logged_decisions: dict[str, ApprovalDecided]
    ) -> None:
        logged_decisions["ap_abc"] = ApprovalDecided(
            id="approval:ap_abc:decided", approval_id="ap_abc", outcome=ApprovalOutcome.APPROVED
        )
        repo = self._redeem_repo()
        repo.claim_executing = AsyncMock(return_value=False)
        ended = _row(outcome=ApprovalOutcome.APPROVED, action=ActionResult.EXECUTED)
        repo.get_by_approval_id = AsyncMock(
            side_effect=[_row(outcome=ApprovalOutcome.APPROVED, action=None), ended]
        )
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
        ):
            result = await redeem_approved("ap_abc", **self._redeem_kwargs())

        dispatch.assert_not_awaited()
        assert result.detail.startswith("This approval is finished: ")
        assert result.detail.endswith("that is a new request, gated like any other call.")

    async def test_a_lost_receipt_on_a_row_still_open_says_where_it_stands(
        self, logged_decisions: dict[str, ApprovalDecided]
    ) -> None:
        logged_decisions["ap_abc"] = ApprovalDecided(
            id="approval:ap_abc:decided", approval_id="ap_abc", outcome=ApprovalOutcome.APPROVED
        )
        repo = self._redeem_repo()
        repo.finish_action = AsyncMock(return_value=False)
        live = _row(outcome=ApprovalOutcome.EXPIRED, action=None)
        repo.get_by_approval_id = AsyncMock(
            side_effect=[_row(outcome=ApprovalOutcome.APPROVED, action=None), live]
        )
        ok_result = MagicMock(ok=True, output="sent", error=None)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock(return_value=ok_result)),
        ):
            result = await redeem_approved("ap_abc", **self._redeem_kwargs())

        assert result.detail == "Already expired; report that instead of retrying."


@pytest.mark.unit
class TestRedeemIdentity:
    async def test_redeem_dispatches_with_user_identity_in_config(self) -> None:
        """The approved envelope must run AS the row's user."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=None))
        repo.claim_executing = AsyncMock(return_value=True)
        repo.settle = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        ok_result = MagicMock(ok=True, output="sent", error=None)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(
                ledger_decide, "dispatch_tool", new=AsyncMock(return_value=ok_result)
            ) as dispatch,
        ):
            await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        config = last_await(dispatch).kwargs["config"]
        assert config["configurable"]["user_id"] == USER_ID
        assert config["metadata"]["user_id"] == USER_ID

    @pytest.mark.regression
    async def test_redeem_runs_the_envelope_on_the_redeeming_run(self) -> None:
        """Regression: a rebuilt bare config dropped the run's stream writer, stream and surface."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=None))
        repo.claim_executing = AsyncMock(return_value=True)
        ok_result = MagicMock(ok=True, output="sent", error=None)
        run_config: RunnableConfig = {
            "configurable": {
                "thread_id": "executor_conv-1",
                "user_id": USER_ID,
                "conversation_id": "conv-1",
                "stream_id": "stream-1",
                "source_category": "ui",
                "user_timezone": "Asia/Kolkata",
            },
            "metadata": {"source": "chat"},
            "tags": ["executor"],
        }
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(
                ledger_decide, "dispatch_tool", new=AsyncMock(return_value=ok_result)
            ) as dispatch,
        ):
            await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=run_config,
            )

        assert last_await(dispatch).kwargs["config"] == {
            "configurable": run_config["configurable"],
            "metadata": {"source": "chat", "user_id": USER_ID},
            "tags": ["executor"],
        }
        assert run_config["metadata"] == {"source": "chat"}


@pytest.mark.unit
class TestRedeemTerminalStates:
    async def test_executed_returns_output(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=None))
        repo.claim_executing = AsyncMock(return_value=True)
        repo.settle = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(
                ledger_decide,
                "dispatch_tool",
                new=AsyncMock(return_value=MagicMock(ok=True, output="deleted xyz", error=None)),
            ),
        ):
            result = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        repo.finish_action.assert_awaited_once_with("ap_abc", ActionResult.EXECUTED)
        assert result.ok is True
        assert result.action == ActionResult.EXECUTED
        assert "deleted xyz" in result.detail

    async def test_failed_returns_error_detail(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        failed = MagicMock(
            ok=False,
            output=None,
            error=DispatchError(kind=DispatchErrorKind.INVALID_ARGS, detail="bad date", hint="x"),
        )
        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=None))
        repo.claim_executing = AsyncMock(return_value=True)
        repo.settle = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock(return_value=failed)),
        ):
            result = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        repo.finish_action.assert_awaited_once_with("ap_abc", ActionResult.FAILED)
        assert result.ok is False
        assert result.action == ActionResult.FAILED
        assert "bad date" in result.detail

    async def test_raised_execution_returns_unknown_with_cause(self) -> None:
        """An infra raise must still tell the caller what happened: UNKNOWN with the cause, never a silent row flip."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=None))
        repo.claim_executing = AsyncMock(return_value=True)
        repo.settle = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(
                ledger_decide,
                "dispatch_tool",
                new=AsyncMock(side_effect=ValueError("No connected accounts")),
            ),
        ):
            result = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        repo.finish_action.assert_awaited_once_with("ap_abc", ActionResult.UNKNOWN)
        assert result.ok is False
        assert result.action == ActionResult.UNKNOWN
        assert "No connected accounts" in result.detail

    async def test_an_approved_call_that_did_nothing_is_recorded_failed_not_unknown(self) -> None:
        """A browser step the page no longer offers was not taken: nobody has to go and check."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=None))
        repo.claim_executing = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        nothing = AsyncMock(side_effect=NothingDoneError("NOT DONE, nothing was sent"))
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "dispatch_tool", new=nothing),
        ):
            result = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        repo.finish_action.assert_awaited_once_with("ap_abc", ActionResult.FAILED)
        assert (result.ok, result.action, result.approval_id, result.detail) == (
            False,
            ActionResult.FAILED,
            "ap_abc",
            "NOT DONE, nothing was sent",
        )


@pytest.mark.unit
class TestRevokeTicket:
    def _revoke_kwargs(self) -> dict[str, Any]:
        return {
            "user_id": USER_ID,
            "conversation_id": "conv-1",
            "caller": "executor_conv-1",
        }

    async def test_revoke_tombstones_pending_row(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import revoke_ticket

        repo = _repo(_row())
        repo.settle = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        ):
            text = await revoke_ticket("ap_abc", **self._revoke_kwargs())

        repo.settle.assert_awaited_once_with(
            "ap_abc", ApprovalOutcome.WITHDRAWN, decided_by=None, feedback=None
        )
        repo.settle.assert_awaited_once()
        assert "Revoked 'ap_abc'" in text

    async def test_revoke_emits_event_with_user_id(self) -> None:
        """The revoke event must attribute to the row's user — an anonymous capture would strand it outside the user's funnel, silently."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import revoke_ticket

        repo = _repo(_row())
        repo.settle = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "capture") as capture,
        ):
            await revoke_ticket("ap_abc", **self._revoke_kwargs())

        capture.assert_called_once_with(
            UserId(USER_ID),
            HilRevoked(
                approval_id="ap_abc",
                ledger_version=4,
                revoker="executor_conv-1",
                outcome=ApprovalOutcome.WITHDRAWN,
            ),
        )

    async def test_revoke_wrong_conversation_looks_absent(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import revoke_ticket

        repo = _repo(_row())
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
        ):
            text = await revoke_ticket(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="other-conv",
                caller="executor_other-conv",
            )

        assert text.startswith("Error: no pending approval")
        dispatch.assert_not_awaited()

    async def test_revoke_cross_user_forbidden(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.errors import ApprovalRequestForbiddenError
        from app.services.hil.ledger_decide import revoke_ticket

        repo = _repo(_row())
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            pytest.raises(ApprovalRequestForbiddenError),
        ):
            await revoke_ticket(
                "ap_abc",
                user_id="attacker",
                conversation_id="conv-1",
                caller="executor_conv-1",
            )
        repo.settle.assert_not_awaited()
        repo.settle.assert_not_awaited()

    async def test_revoke_decided_row_refused(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import revoke_ticket

        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=None))
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        ):
            text = await revoke_ticket("ap_abc", **self._revoke_kwargs())

        assert "already approved" in text
        repo.settle.assert_not_awaited()

    async def test_revoke_foreign_worker_refused(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import revoke_ticket

        row = _row()
        row.owner_agent = "worker-other"
        repo = _repo(row)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        ):
            text = await revoke_ticket(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="worker-unrelated",
            )

        assert "another worker" in text
        repo.settle.assert_not_awaited()


@pytest.mark.unit
class TestApproveResumesBackgroundOwner:
    @pytest.mark.parametrize("owner_run_type", ["todo", "workflow"])
    async def test_approving_a_background_owners_approval_starts_exactly_one_continuation(
        self, owner_run_type: str, logged_decisions: dict[str, ApprovalDecided]
    ) -> None:
        """The owner's resume carries the ticket; no second, ownerless ticket run starts beside it."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger

        row = _row(owner_run_type=owner_run_type, owner_id="owner-9")
        repo = _repo(row)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()) as deliver,
            patch.object(ledger_decide, "resume_owner_after_approval", new=AsyncMock()) as resume,
        ):
            outcome = await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

        assert outcome.committed is True
        resume.assert_awaited_once_with(row, logged_decisions["ap_abc"])
        deliver.assert_not_awaited()

    async def test_approving_a_live_runs_approval_delivers_only_the_ticket(
        self, logged_decisions: dict[str, ApprovalDecided]
    ) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger

        row = _row()
        repo = _repo(row)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()) as deliver,
            patch.object(ledger_decide, "resume_owner_after_approval", new=AsyncMock()) as resume,
        ):
            await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

        deliver.assert_awaited_once_with(row, logged_decisions["ap_abc"])
        resume.assert_not_awaited()

    async def test_a_yes_the_user_stopped_before_its_hand_off_wakes_nothing(
        self, stopped_after_deciding: set[str]
    ) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger

        stopped_after_deciding.add("ap_abc")
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=_repo(_row())),
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()) as deliver,
            patch.object(ledger_decide, "resume_owner_after_approval", new=AsyncMock()) as resume,
        ):
            outcome = await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

        assert outcome.committed is True
        deliver.assert_not_awaited()
        resume.assert_not_awaited()

    async def test_a_ticket_whose_work_was_stopped_after_the_yes_runs_nothing(
        self, stopped_after_deciding: set[str]
    ) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        stopped_after_deciding.add("ap_abc")
        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=None))
        repo.claim_executing = AsyncMock(return_value=True)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
        ):
            result = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        assert (result.ok, result.action) == (False, None)
        assert "stopped" in result.detail
        dispatch.assert_not_awaited()
        repo.claim_executing.assert_not_awaited()

    async def test_a_stopped_ticket_is_refused_with_its_id_and_the_stop_wording(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=None))
        stopped = AsyncMock(return_value=True)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "stopped_since_decided", new=stopped),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()),
        ):
            result = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        stopped.assert_awaited_once_with("conv-1", USER_ID, "ap_abc")
        assert result.approval_id == "ap_abc"
        assert result.detail == (
            "The user stopped this work after approving it; it was not done. "
            "Report that and do not redo it."
        )

    async def test_the_page_read_again_at_redeem_is_asked_about_the_stored_call(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        stored = {"index": 4, "kind": "submit", "label": "Continue"}
        repo = _repo(
            _row(
                outcome=ApprovalOutcome.APPROVED,
                action=None,
                tool_name="browser_submit",
                args=stored,
            )
        )
        repo.claim_executing = AsyncMock(return_value=True)
        now = AsyncMock(return_value={"kind": "pay", "label": "Pay now"})
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "stamped", new=now),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()),
        ):
            result = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        now.assert_awaited_once_with("browser_submit", stored, USER_ID, "conv-1")
        assert result.approval_id == "ap_abc"
        assert result.detail == STAMPS_CHANGED.format(
            changed="kind 'submit' is now 'pay', label 'Continue' is now 'Pay now'"
        )

    async def test_a_decision_no_stop_follows_is_handed_off_after_asking_the_log_about_its_row(
        self,
    ) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger

        stopped = AsyncMock(return_value=False)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=_repo(_row())),
            patch.object(ledger_decide, "stopped_since_decided", new=stopped),
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()) as deliver,
        ):
            await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

        stopped.assert_awaited_with("conv-1", USER_ID, "ap_abc")
        deliver.assert_awaited_once()

    async def test_deny_records_todo_skip_and_resumes_nothing(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger

        repo = _repo(_row(owner_run_type="todo", owner_id="todo-9"))
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "_deliver_verdict", new=AsyncMock()),
            patch.object(ledger_decide, "resume_owner_after_approval", new=AsyncMock()) as resume,
            patch.object(ledger_decide, "record_owner_deny", new=AsyncMock()) as record,
        ):
            outcome = await decide_ledger(
                "ap_abc", user_id=USER_ID, kind="deny", feedback="nope", via="card"
            )

        assert outcome.committed is True
        assert outcome.outcome == ApprovalOutcome.DENIED
        resume.assert_not_called()
        record.assert_awaited_once()

    async def test_redeem_runs_stored_envelope_and_returns_output(self) -> None:
        """The model supplies no args: the ticket IS the approval_id and the envelope runs verbatim."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=None))
        repo.claim_executing = AsyncMock(return_value=True)
        repo.settle = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        ok_result = MagicMock(ok=True, output="deleted xyz", error=None)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(
                ledger_decide, "dispatch_tool", new=AsyncMock(return_value=ok_result)
            ) as dispatch,
        ):
            result = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        dispatch.assert_awaited_once()
        assert last_await(dispatch).kwargs["data"] == {"to": "b@x"}
        assert result.ok is True
        assert "deleted xyz" in result.detail

    async def test_double_redeem_runs_envelope_once(self) -> None:
        """The claim is the single-use CAS: loser is refused, never re-run."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=None))
        repo.claim_executing = AsyncMock(side_effect=[True, False])
        repo.settle = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        ok_result = MagicMock(ok=True, output="sent", error=None)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(
                ledger_decide, "dispatch_tool", new=AsyncMock(return_value=ok_result)
            ) as dispatch,
        ):
            first = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )
            second = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        assert first.ok is True
        assert first.action == ActionResult.EXECUTED
        assert second.ok is False
        dispatch.assert_awaited_once()

    async def test_redeem_wrong_conversation_looks_absent(self) -> None:
        """No existence leak across conversations — mirrors revoke_tool."""
        from app.services.hil import ledger_decide
        from app.services.hil.errors import ApprovalRequestNotFoundError
        from app.services.hil.ledger_decide import redeem_approved

        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=None))
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
            pytest.raises(ApprovalRequestNotFoundError),
        ):
            await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="other-conv",
                caller="executor_other-conv",
                run_config=RUN_CONFIG,
            )
        dispatch.assert_not_awaited()

    async def test_redeem_non_approved_row_refused(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import redeem_approved

        repo = _repo(_row(outcome=ApprovalOutcome.APPROVED, action=ActionResult.EXECUTED))
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
        ):
            result = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        assert result.ok is False
        dispatch.assert_not_awaited()


@pytest.mark.unit
class TestApproveWithAChange:
    async def test_approve_with_a_change_hands_the_change_to_the_work(self) -> None:
        """Regression for conversation a0a0b079: "go ahead but make it high priority" was denied."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger
        from app.services.hil.ticket import approval_ticket

        repo = _repo(_row())
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()) as deliver,
            patch.object(ledger_decide, "_deliver_verdict", new=AsyncMock()) as verdict,
        ):
            outcome = await decide_ledger(
                "ap_abc", user_id=USER_ID, kind="approve", feedback="cc finance", via="chat"
            )

        assert outcome.outcome == ApprovalOutcome.APPROVED
        repo.settle.assert_awaited_once_with(
            "ap_abc", ApprovalOutcome.APPROVED, decided_by=USER_ID, feedback="cc finance"
        )
        verdict.assert_not_awaited()
        ticket = approval_ticket(*last_await(deliver).args)
        assert "'cc finance'" in ticket
        assert "Do not run the stored call" in ticket

    async def test_plain_approve_unaffected(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger

        repo = _repo(_row())
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()) as deliver,
        ):
            outcome = await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

        assert outcome.committed is True
        assert outcome.outcome == ApprovalOutcome.APPROVED
        deliver.assert_awaited_once()


def _app_ask(**overrides: Any) -> MagicMock:
    """Build an outside app's ask: owned by its grant, in the user's Connected apps chat."""
    return _row(
        owner_run_type=CONNECTED_APP_OWNER,
        owner_id="grant-claude",
        owner_agent="grant-claude",
        **overrides,
    )


@pytest.mark.unit
class TestAnAppsAskAfterItsAccessEnded:
    """An app whose grant was revoked can never redeem its ask, so the ask reads withdrawn."""

    @pytest.mark.parametrize("kind", ["approve", "deny"])
    async def test_deciding_an_ask_of_a_revoked_app_withdraws_it(
        self, logged_decisions: dict[str, ApprovalDecided], kind: ApprovalDecision
    ) -> None:
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=_repo(_app_ask())),
            patch.object(ledger_decide, "get_active_grant", new=AsyncMock(return_value=None)),
        ):
            decision = await decide_ledger("ap_abc", user_id=USER_ID, kind=kind, via="card")

        assert decision == LedgerDecision(
            committed=False, approval_id="ap_abc", outcome=ApprovalOutcome.WITHDRAWN, action=None
        )
        stands = logged_decisions["ap_abc"]
        assert (stands.outcome, stands.decider) == (ApprovalOutcome.WITHDRAWN, None)

    async def test_deciding_an_ask_of_a_revoked_app_that_already_ran_reports_its_run(
        self,
    ) -> None:
        ran = _app_ask(outcome=ApprovalOutcome.APPROVED, action=ActionResult.EXECUTED)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=_repo(ran)),
            patch.object(ledger_decide, "get_active_grant", new=AsyncMock(return_value=None)),
        ):
            decision = await decide_ledger("ap_abc", user_id=USER_ID, kind="deny", via="card")

        assert decision == LedgerDecision(
            committed=False,
            approval_id="ap_abc",
            outcome=ApprovalOutcome.APPROVED,
            action=ActionResult.EXECUTED,
        )

    async def test_approving_an_ask_of_a_live_app_commits(
        self, logged_decisions: dict[str, ApprovalDecided]
    ) -> None:
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=_repo(_app_ask())),
            patch.object(
                ledger_decide, "get_active_grant", new=AsyncMock(return_value=MagicMock())
            ) as grant,
        ):
            decision = await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

        grant.assert_awaited_once_with("grant-claude")
        assert (decision.committed, decision.outcome) == (True, ApprovalOutcome.APPROVED)

    async def test_an_approved_ask_of_a_revoked_app_never_runs(self) -> None:
        repo = _repo(_app_ask(outcome=ApprovalOutcome.APPROVED))
        repo.claim_executing = AsyncMock(return_value=True)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "get_active_grant", new=AsyncMock(return_value=None)),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
        ):
            redeemed = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="grant-claude",
                run_config=RUN_CONFIG,
            )

        dispatch.assert_not_awaited()
        repo.claim_executing.assert_not_awaited()
        assert redeemed == RedeemResult(
            ok=False,
            approval_id="ap_abc",
            action=None,
            detail=(
                "The app's access to GAIA was revoked after this was asked, so it was not run. "
                "Report that and do not retry."
            ),
        )

    async def test_gaias_own_asks_never_read_a_grant(
        self, logged_decisions: dict[str, ApprovalDecided]
    ) -> None:
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=_repo(_row())),
            patch.object(ledger_decide, "get_active_grant", new=AsyncMock()) as grant,
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()),
        ):
            decision = await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

        grant.assert_not_awaited()
        assert decision.committed is True


@pytest.mark.unit
class TestTicketCarriesAge:
    async def test_old_approve_commits_and_task_names_age(self) -> None:
        """No server refuse: a 3-day-old approve commits like any other, and the ticket wake carries the age so the model judges freshness."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger
        from app.services.hil.ticket import approval_ticket

        old = _row()
        old.created_at = datetime.now(UTC) - timedelta(days=3)
        repo = _repo(old)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()) as deliver,
        ):
            outcome = await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

        assert outcome.committed is True
        deliver.assert_awaited_once()
        claimed_row = last_await(deliver).args[0]
        assert claimed_row.approval_id == "ap_abc"
        task = approval_ticket(*last_await(deliver).args)
        assert task.startswith("APPROVAL_READY ap_abc")
        assert "72h" in task
        assert 'execute(tool_name="approve"' in task

    async def test_fresh_approve_still_commits(self) -> None:
        """Guard against over-blocking: a fresh card is unaffected."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger

        fresh = _row()
        fresh.created_at = datetime.now(UTC)
        repo = _repo(fresh)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()),
        ):
            outcome = await decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

        assert outcome.committed is True

    async def test_stale_deny_still_passes(self) -> None:
        """Deny is a refusal — age never gates it."""
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import decide_ledger

        old = _row()
        old.created_at = datetime.now(UTC) - timedelta(days=3)
        repo = _repo(old)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()),
            patch.object(ledger_decide, "_deliver_verdict", new=AsyncMock()),
        ):
            outcome = await decide_ledger(
                "ap_abc", user_id=USER_ID, kind="deny", feedback="nope", via="card"
            )

        assert outcome.committed is True
        assert outcome.outcome == ApprovalOutcome.DENIED


@pytest.mark.unit
class TestCancelLedgerApprovals:
    async def test_cancel_withdraws_user_pending_rows_only(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import cancel_ledger_approvals

        mine = _row(approval_id="ap_mine")
        approved = _row(approval_id="ap_ticket", outcome=ApprovalOutcome.APPROVED, action=None)
        foreign = _row(approval_id="ap_theirs", user_id=OTHER_USER_ID)
        repo = _repo()
        repo.list_open = AsyncMock(return_value=[mine, approved, foreign])
        repo.settle = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        repo.get_by_approval_id = AsyncMock(return_value=mine)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        ):
            cancelled = await cancel_ledger_approvals(
                "conv-1", USER_ID, ["ap_mine", "ap_ticket", "ap_theirs"]
            )

        assert cancelled == ["ap_mine"]
        repo.settle.assert_awaited_once_with(
            "ap_mine", ApprovalOutcome.CANCELLED, decided_by=None, feedback=None
        )
        repo.settle.assert_awaited_once()

    async def test_a_pending_row_the_cancel_does_not_name_stays_pending(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import cancel_ledger_approvals

        repo = _repo()
        repo.list_open = AsyncMock(return_value=[_row(approval_id="ap_later")])
        repo.settle = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        ):
            cancelled = await cancel_ledger_approvals("conv-1", USER_ID, ["ap_mine"])

        assert cancelled == []
        repo.settle.assert_not_awaited()

    async def test_cancel_lost_race_skips_quietly(self) -> None:
        from app.services.hil import ledger_decide
        from app.services.hil.ledger_decide import cancel_ledger_approvals

        repo = _repo()
        repo.list_open = AsyncMock(return_value=[_row()])
        repo.settle = AsyncMock(return_value=False)
        repo.finish_action = AsyncMock(return_value=False)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        ):
            cancelled = await cancel_ledger_approvals("conv-1", USER_ID, ["ap_abc"])

        assert cancelled == []
        repo.settle.assert_not_awaited()


def _doc(**overrides: Any) -> ApprovalLedgerDocument:
    fields: dict[str, Any] = {
        "approval_id": "ap_1",
        "conversation_id": "conv-1",
        "user_id": USER_ID,
        "fingerprint": "fp",
        "tool_name": "GMAIL_SEND_EMAIL",
        "args": {"to": "b@x"},
        "summary": "Send it",
        "owner_agent": "gmail_conv-1",
        "proposing_run_id": "stream-1",
        "v": 3,
    }
    return ApprovalLedgerDocument(**{**fields, **overrides})


@dataclass
class LedgerSeams:
    """Every seam the ledger decide path reaches; rows live in a dict the repo serves."""

    rows: dict[str, ApprovalLedgerDocument]
    repo: MagicMock
    capture: MagicMock
    log: MagicMock
    inbox: MagicMock
    redis: MagicMock
    resume_owner: AsyncMock
    record_deny: AsyncMock
    deliver: AsyncMock
    dispatch: AsyncMock
    decisions: dict[str, ApprovalDecided]


@pytest.fixture
def seams(logged_decisions: dict[str, ApprovalDecided]) -> Iterator[LedgerSeams]:
    rows: dict[str, ApprovalLedgerDocument] = {}

    async def _get(approval_id: str) -> ApprovalLedgerDocument | None:
        return rows.get(approval_id)

    repo = MagicMock()
    repo.get_by_approval_id = AsyncMock(side_effect=_get)
    repo.claim_delivery = _leasing(repo)
    repo.finish_delivery = AsyncMock()
    repo.settle = AsyncMock(return_value=True)
    repo.finish_action = AsyncMock(return_value=True)
    repo.claim_executing = AsyncMock(return_value=True)
    repo.list_stalled_executing = AsyncMock(return_value=[])
    inbox = MagicMock()
    inbox.return_value.append = AsyncMock()
    redis = MagicMock()
    with (
        patch(f"{MODULE}.approval_ledger_repository", new=repo),
        patch(f"{MODULE}.capture") as capture,
        patch(f"{MODULE}.log") as log,
        patch(f"{MODULE}.ExecutorInbox", new=inbox),
        patch(f"{MODULE}.redis_cache", new=redis),
        patch(f"{MODULE}.resume_owner_after_approval", new=AsyncMock()) as resume_owner,
        patch(f"{MODULE}.record_owner_deny", new=AsyncMock()) as record_deny,
        patch(f"{RUNNER}.deliver_to_executor", new=AsyncMock()) as deliver,
        patch(f"{MODULE}.dispatch_tool", new=AsyncMock()) as dispatch,
        patch(
            f"{MODULE}.dispatch_config_for",
            new=AsyncMock(side_effect=lambda uid, _run_config: {"user": uid}),
        ),
    ):
        yield LedgerSeams(
            rows=rows,
            repo=repo,
            capture=capture,
            log=log,
            inbox=inbox,
            redis=redis,
            resume_owner=resume_owner,
            record_deny=record_deny,
            deliver=deliver,
            dispatch=dispatch,
            decisions=logged_decisions,
        )


def _inbox_lines(seams: LedgerSeams) -> list[tuple[str, str, str]]:
    """Each wake as (conversation, text, tag), after checking its id is a fresh uuid."""
    lines = []
    for ctor, append in zip(
        seams.inbox.call_args_list, seams.inbox.return_value.append.await_args_list, strict=True
    ):
        message_id, text, tag = append.args
        UUID(message_id)
        lines.append((ctor.args[0], text, tag))
    return lines


def _warned(log_level: MagicMock) -> dict[str, Mapping[str, object]]:
    return {c.args[0]: c.kwargs for c in log_level.call_args_list}


_DENY_TAIL = (
    " The user said no in those words. When they ask for something else instead, do that now; "
    "otherwise report what you skipped and continue without it. "
    "Do not re-request the call they refused."
)


@pytest.mark.unit
class TestDecideLedgerOutcomes:
    async def test_a_decision_the_log_already_took_stands_and_this_one_commits_nothing(
        self, seams: LedgerSeams
    ) -> None:
        seams.rows["ap_1"] = _doc()
        seams.decisions["ap_1"] = ApprovalDecided(
            id="approval:ap_1:decided",
            approval_id="ap_1",
            outcome=ApprovalOutcome.DENIED,
            decider=ApprovalDecider.USER,
        )

        outcome = await decide_ledger("ap_1", user_id=USER_ID, kind="approve", via="card")

        assert outcome == LedgerDecision(
            committed=False, approval_id="ap_1", outcome=ApprovalOutcome.DENIED, action=None
        )
        # The row the log's decision never reached follows it now, with the decision that stands.
        seams.repo.settle.assert_awaited_once_with(
            "ap_1", ApprovalOutcome.DENIED, decided_by=USER_ID, feedback=None
        )
        seams.capture.assert_not_called()

    async def test_a_ledger_row_that_drifted_from_the_log_is_raised_loudly(
        self, seams: LedgerSeams
    ) -> None:
        seams.rows["ap_1"] = _doc()
        seams.repo.settle.side_effect = None
        seams.repo.settle.return_value = False

        with pytest.raises(LedgerDriftError) as raised:
            await decide_ledger("ap_1", user_id=USER_ID, kind="deny", via="card")

        assert str(raised.value) == (
            f"ledger row ap_1 was not pending when the log decided it {ApprovalOutcome.DENIED}"
        )

    async def test_whitespace_feedback_is_no_condition(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc()

        outcome = await decide_ledger(
            "ap_1", user_id=USER_ID, kind="approve", feedback="   ", via="card"
        )

        assert outcome.outcome is ApprovalOutcome.APPROVED

    async def test_an_approve_with_a_change_is_recorded_as_an_approve(
        self, seams: LedgerSeams
    ) -> None:
        seams.rows["ap_1"] = _doc()

        await decide_ledger(
            "ap_1", user_id=USER_ID, kind="approve", feedback="cc finance", via="card"
        )

        seams.log.set.assert_any_call(
            hil={"approval_id": "ap_1", "decision": "approve", "tool": "GMAIL_SEND_EMAIL"}
        )
        stands = seams.decisions["ap_1"]
        assert (stands.outcome, stands.feedback) == (ApprovalOutcome.APPROVED, "cc finance")

    async def test_a_committed_approve_is_one_exact_decision(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc(created_at=datetime.now(UTC) - timedelta(seconds=90))

        outcome = await decide_ledger("ap_1", user_id=USER_ID, kind="approve", via="card")

        assert outcome == LedgerDecision(
            committed=True,
            approval_id="ap_1",
            outcome=ApprovalOutcome.APPROVED,
            action=None,
        )
        seams.repo.get_by_approval_id.assert_any_await("ap_1")
        seams.log.set.assert_any_call(
            hil={"approval_id": "ap_1", "decision": "approve", "tool": "GMAIL_SEND_EMAIL"}
        )
        card_age = _decision_events(seams.capture)[-1][1].card_age_seconds
        assert card_age is not None and 90 <= card_age < 150
        stands = seams.decisions["ap_1"]
        assert stands.outcome is ApprovalOutcome.APPROVED
        assert stands.feedback is None
        stalled_cutoff, conversation = seams.repo.list_stalled_executing.await_args.args
        assert conversation == "conv-1"
        expected = datetime.now(UTC) - timedelta(minutes=STALLED_EXECUTING_MINUTES)
        assert abs(stalled_cutoff - expected) < timedelta(seconds=5)

    async def test_the_ticket_names_its_age_and_the_redeem_call(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc(
            created_at=datetime.now(UTC) - timedelta(hours=2, minutes=5), task_id="t-asked"
        )

        await decide_ledger("ap_1", user_id=USER_ID, kind="approve", via="card")

        seams.deliver.assert_awaited_once_with(
            "conv-1",
            AuthenticatedUser(user_id=USER_ID),
            "APPROVAL_READY ap_1: the user approved Send it (2h5m old). Run it now with "
            'execute(tool_name="approve", data={"id": "ap_1"}) and continue with its result. '
            "If it is no longer needed, say so instead of running it.",
            continues="t-asked",
        )

    @pytest.mark.parametrize(("kind", "feedback"), [("approve", None), ("deny", "use Bcc")])
    async def test_a_failed_delivery_raises_to_the_tap_and_wakes_nothing(
        self, seams: LedgerSeams, kind: ApprovalDecision, feedback: str | None
    ) -> None:
        seams.rows["ap_1"] = _doc()
        seams.deliver.side_effect = RuntimeError("redis down")

        with pytest.raises(RuntimeError, match="redis down"):
            await decide_ledger("ap_1", user_id=USER_ID, kind=kind, feedback=feedback, via="card")

        assert _inbox_lines(seams) == []

    async def test_a_denied_calls_report_is_taken_without_sending_the_run_back_to_work(
        self, seams: LedgerSeams
    ) -> None:
        """Regression: the verdict read as a fresh request with no work done, so the completion gate goaded a re-ask."""
        seams.rows["ap_1"] = _doc()

        await decide_ledger("ap_1", user_id=USER_ID, kind="deny", feedback="nope", via="card")

        delivered = last_await(seams.deliver)
        verdict = wrap_agent_payload(delivered.kwargs["tag"], delivered.args[2])
        asked = AIMessage(
            content="", tool_calls=[{"name": "send_email", "args": {}, "id": "call_1"}]
        )
        thread = [
            HumanMessage(content="send the email"),
            asked,
            ToolMessage(content="PENDING ap_1: Send it", tool_call_id="call_1", name="send_email"),
            HumanMessage(content=verdict),
            AIMessage(content="Skipped sending it, as you declined."),
        ]
        assert finish_gate(State(messages=[*thread])) is None

    async def test_a_deny_settles_the_card_and_tells_the_agent_why(
        self, seams: LedgerSeams
    ) -> None:
        row = _doc(task_id="t-asked")
        seams.rows["ap_1"] = row

        await decide_ledger("ap_1", user_id=USER_ID, kind="deny", feedback="nope", via="card")

        seams.deliver.assert_awaited_once_with(
            "conv-1",
            AuthenticatedUser(user_id=USER_ID),
            f"DECISION ap_1=DENIED Send it :: nope{_DENY_TAIL}",
            tag=AgentTag.HIL_DECISION,
            continues="t-asked",
        )
        [(denied, note)] = [call.args for call in seams.record_deny.await_args_list]
        assert (denied.approval_id, denied.outcome, note) == (
            "ap_1",
            ApprovalOutcome.DENIED,
            "nope",
        )
        stands = seams.decisions["ap_1"]
        assert stands.outcome is ApprovalOutcome.DENIED
        assert stands.feedback == "nope"

    async def test_a_bare_deny_only_tells_a_live_run_with_no_preview(
        self, seams: LedgerSeams
    ) -> None:
        seams.rows["ap_1"] = _doc(task_id="t-asked")

        await decide_ledger("ap_1", user_id=USER_ID, kind="deny", via="card")

        seams.deliver.assert_not_awaited()
        # Named, so a run that ends asking before it reads this leaves the telling to the next one.
        assert last_await(seams.inbox.return_value.append).kwargs == {"continues": "t-asked"}
        assert _inbox_lines(seams) == [
            ("conv-1", "DECISIONS: ap_1=denied Send it", AgentTag.HIL_DECISION)
        ]

    async def test_a_long_deny_reason_is_clipped_for_the_agent(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc()

        await decide_ledger("ap_1", user_id=USER_ID, kind="deny", feedback="n" * 600, via="card")

        assert last_await(seams.deliver).args[2] == (
            f"DECISION ap_1=DENIED Send it :: {'n' * 500}{_DENY_TAIL}"
        )


@pytest.mark.unit
class TestTheInboxWake:
    async def test_no_redis_raises_instead_of_dropping_the_wake(self, seams: LedgerSeams) -> None:
        seams.redis.client = None

        with pytest.raises(
            LedgerWakeUndeliveredError,
            match=r"^no Redis client: the UNKNOWN wake for ap_1 cannot be sent$",
        ):
            await _wake_agent(_doc(), "UNKNOWN", None)

        seams.inbox.assert_not_called()

    async def test_a_failed_append_raises(self, seams: LedgerSeams) -> None:
        seams.inbox.return_value.append.side_effect = RuntimeError("redis down")

        with pytest.raises(RuntimeError, match="redis down"):
            await _wake_agent(_doc(), "UNKNOWN", None)

    async def test_a_wake_with_no_result_is_the_decision_alone(self, seams: LedgerSeams) -> None:
        await _wake_agent(_doc(), "UNKNOWN", None)

        assert _inbox_lines(seams)[0][1] == "DECISIONS: ap_1=UNKNOWN Send it"

    async def test_a_long_result_is_clipped_in_the_wake(self, seams: LedgerSeams) -> None:
        await _wake_agent(_doc(), "UNKNOWN", "x" * 600)

        assert _inbox_lines(seams)[0][1] == f"DECISIONS: ap_1=UNKNOWN Send it :: {'x' * 500}"


@pytest.mark.unit
class TestDecideLedgerBatchOutcomes:
    async def test_every_item_is_decided_and_reported_on_its_own(self, seams: LedgerSeams) -> None:
        results: list[LedgerDecision | Exception] = [
            ApprovalRequestNotFoundError(),
            ApprovalRequestForbiddenError(),
            RuntimeError("db down"),
            LedgerDecision(True, "ap_4", ApprovalOutcome.APPROVED, None),
            LedgerDecision(False, "ap_5", None, None),
            LedgerDecision(False, "ap_6", ApprovalOutcome.DENIED, None),
        ]
        items = [
            BatchDecisionItem(
                approval_id=f"ap_{i}",
                decision="approve" if i % 2 else "deny",
                feedback=f"f{i}",
            )
            for i in range(1, 7)
        ]
        with patch(f"{MODULE}.decide_ledger", new=AsyncMock(side_effect=results)) as decide:
            outcomes = await decide_ledger_batch(USER_ID, items)

        assert [c.args for c in decide.await_args_list] == [(f"ap_{i}",) for i in range(1, 7)]
        assert [c.kwargs for c in decide.await_args_list] == [
            {
                "user_id": USER_ID,
                "kind": item.decision,
                "feedback": item.feedback,
                "via": "batch",
            }
            for item in items
        ]
        assert outcomes == [
            BatchDecisionOutcome(
                approval_id="ap_1", resolved=False, reason=DecisionRefusal.NOT_FOUND
            ),
            BatchDecisionOutcome(
                approval_id="ap_2", resolved=False, reason=DecisionRefusal.FORBIDDEN
            ),
            BatchDecisionOutcome(approval_id="ap_3", resolved=False, reason=DecisionRefusal.ERROR),
            BatchDecisionOutcome(approval_id="ap_4", resolved=True),
            BatchDecisionOutcome(
                approval_id="ap_5",
                resolved=False,
                reason=DecisionRefusal.ALREADY_DECIDED,
                outcome=None,
            ),
            BatchDecisionOutcome(
                approval_id="ap_6",
                resolved=False,
                reason=DecisionRefusal.ALREADY_DECIDED,
                outcome=ApprovalOutcome.DENIED,
            ),
        ]
        assert _warned(seams.log.error) == {
            f"{LogTag.HIL} Ledger batch decision failed; that item stays pending": {
                "approval_id": "ap_3",
                "error": "db down",
                "error_type": "RuntimeError",
                "user_id": USER_ID,
            }
        }


@pytest.mark.unit
class TestRedeemOutcomes:
    async def _redeem(self, caller: str = "executor_conv-1") -> RedeemResult:
        return await redeem_approved(
            "ap_1", user_id=USER_ID, conversation_id="conv-1", caller=caller, run_config=RUN_CONFIG
        )

    async def test_an_already_settled_ticket_is_refused_with_its_state(
        self, seams: LedgerSeams
    ) -> None:
        seams.rows["ap_1"] = _doc(outcome=ApprovalOutcome.APPROVED, action=ActionResult.EXECUTED)

        refused = await self._redeem()

        assert (refused.ok, refused.action) == (False, ActionResult.EXECUTED)
        assert refused.detail.startswith(
            "This approval is finished: its call ran, and this id never runs again."
        )
        seams.repo.get_by_approval_id.assert_awaited_once_with("ap_1")

    @pytest.mark.parametrize(
        ("outcome", "standing"),
        [(ApprovalOutcome.DENIED, "denied"), (None, "pending")],
        ids=["denied", "undecided"],
    )
    async def test_a_ticket_that_was_never_approved_is_refused(
        self, seams: LedgerSeams, outcome: ApprovalOutcome | None, standing: str
    ) -> None:
        seams.rows["ap_1"] = _doc(outcome=outcome, action=None)

        assert await self._redeem() == RedeemResult(
            ok=False,
            approval_id="ap_1",
            action=None,
            detail=f"Already {standing}; report that instead of retrying.",
        )
        seams.dispatch.assert_not_awaited()

    async def test_the_proposing_worker_may_redeem_its_own_ticket(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc(outcome=ApprovalOutcome.APPROVED, action=None)
        ran = ToolExecutionResult(ok=True, resolved_name="GMAIL_SEND_EMAIL", output="sent")
        seams.dispatch.return_value = ran

        result = await self._redeem(caller="gmail_conv-1")

        assert result == RedeemResult(
            ok=True,
            approval_id="ap_1",
            action=ActionResult.EXECUTED,
            detail="sent",
            result=ran,
        )
        seams.repo.claim_executing.assert_awaited_once_with("ap_1")
        seams.dispatch.assert_awaited_once_with(
            user_id=USER_ID,
            tool_name="GMAIL_SEND_EMAIL",
            data={"to": "b@x"},
            account=None,
            config={"user": USER_ID},
            space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
        )
        stands = seams.decisions["ap_1"]
        assert stands.outcome is ApprovalOutcome.APPROVED
        assert stands.action is ActionResult.EXECUTED

    async def test_a_redeemed_call_hands_back_the_terminal_view_it_ran_with(
        self, seams: LedgerSeams
    ) -> None:
        terminal = {"command": "gh pr create", "stdout": "ok", "stderr": "", "exit_code": 0}
        seams.rows["ap_1"] = _doc(outcome=ApprovalOutcome.APPROVED, action=None)
        seams.dispatch.return_value = MagicMock(
            ok=True, output="sent", error=None, artifact=terminal
        )

        result = await self._redeem(caller="gmail_conv-1")

        assert result.result is not None and result.result.artifact == terminal

    async def test_another_worker_cannot_redeem(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc(outcome=ApprovalOutcome.APPROVED, action=None)

        assert await self._redeem(caller="slack_conv-1") == RedeemResult(
            ok=False,
            approval_id="ap_1",
            action=None,
            detail="This ticket belongs to another worker; only its proposer or the executor may redeem it.",
        )
        seams.repo.claim_executing.assert_not_awaited()

    async def test_another_worker_redeeming_mid_run_is_told_the_call_is_executing(
        self, seams: LedgerSeams
    ) -> None:
        seams.rows["ap_1"] = _doc(outcome=ApprovalOutcome.APPROVED, action=ActionResult.EXECUTING)
        # The log records the action only when it ends; the claim is on the ledger alone.
        seams.decisions["ap_1"] = ApprovalDecided(
            id="approval:ap_1:decided",
            approval_id="ap_1",
            outcome=ApprovalOutcome.APPROVED,
            decider=ApprovalDecider.USER,
        )

        refused = await self._redeem(caller="slack_conv-1")

        assert (refused.ok, refused.action) == (False, ActionResult.EXECUTING)
        seams.repo.claim_executing.assert_not_awaited()

    @pytest.mark.parametrize(
        ("current", "state"),
        [(ActionResult.EXECUTING, ActionResult.EXECUTING), (None, ApprovalOutcome.APPROVED)],
        ids=["another-redeemer", "row-vanished"],
    )
    async def test_a_lost_claim_reports_the_rows_state(
        self,
        seams: LedgerSeams,
        current: ApprovalOutcome | ActionResult | None,
        state: ApprovalOutcome | ActionResult | None,
    ) -> None:
        seams.rows["ap_1"] = _doc(outcome=ApprovalOutcome.APPROVED, action=None)

        async def _lose(_: str) -> bool:
            if current is None:
                seams.rows.pop("ap_1")
            else:
                seams.rows["ap_1"] = _doc(**ledger_facts(current))
            return False

        seams.repo.claim_executing.side_effect = _lose

        assert await self._redeem() == RedeemResult(
            ok=False,
            approval_id="ap_1",
            action=ledger_facts(state)["action"],
            detail=f"Already {state}; report that instead of retrying.",
        )
        seams.dispatch.assert_not_awaited()

    async def test_an_ownerless_row_dispatches_with_no_user(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc(outcome=ApprovalOutcome.APPROVED, action=None, user_id="")
        seams.dispatch.return_value = MagicMock(ok=True, output="ok", error=None)

        await redeem_approved(
            "ap_1", user_id="", conversation_id="conv-1", caller="executor_c", run_config=RUN_CONFIG
        )

        assert last_await(seams.dispatch).kwargs["user_id"] is None

    async def test_a_raised_dispatch_lands_unknown_and_says_why(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc(outcome=ApprovalOutcome.APPROVED, action=None)
        seams.dispatch.side_effect = RuntimeError("socket closed")

        result = await self._redeem()

        assert (result.ok, result.action) == (False, ActionResult.UNKNOWN)
        assert result.detail.startswith(f"RuntimeError: socket closed. {UNKNOWN_FINISHED}")
        assert seams.decisions["ap_1"].action is ActionResult.UNKNOWN
        assert _warned(seams.log.error)[
            f"{LogTag.HIL} Ticket redeem raised; reconciled as UNKNOWN, never retried"
        ] == {"approval_id": "ap_1", "error_type": "RuntimeError"}

    async def test_a_provider_timeout_is_unknown_never_retried(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc(outcome=ApprovalOutcome.APPROVED, action=None)
        error = MagicMock(kind=DispatchErrorKind.TIMEOUT, detail="slow")
        seams.dispatch.return_value = MagicMock(ok=False, output=None, error=error)

        result = await self._redeem()

        assert result.detail.startswith(
            f"provider timed out; never auto-retried. {UNKNOWN_FINISHED}"
        )
        assert result.action is ActionResult.UNKNOWN

    async def test_a_failure_without_detail_still_has_words(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc(outcome=ApprovalOutcome.APPROVED, action=None)
        seams.dispatch.return_value = MagicMock(ok=False, output=None, error=None)

        result = await self._redeem()

        assert (result.action, result.detail) == (ActionResult.FAILED, "unknown error")

    async def test_a_lost_receipt_reports_the_reconcilers_verdict(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc(outcome=ApprovalOutcome.APPROVED, action=None)
        seams.dispatch.return_value = MagicMock(ok=True, output="sent", error=None)

        async def _reconciled(approval_id: str, *_: object, **__: object) -> bool:
            seams.rows[approval_id] = _doc(
                outcome=ApprovalOutcome.APPROVED, action=ActionResult.UNKNOWN
            )
            return False

        seams.repo.finish_action.side_effect = _reconciled

        result = await self._redeem()

        assert (result.ok, result.action) == (False, ActionResult.UNKNOWN)
        assert result.detail.startswith(UNKNOWN_FINISHED)
        assert _warned(seams.log.error)[
            f"{LogTag.HIL} Ticket receipt lost its CAS; reporting actual state"
        ] == {"approval_id": "ap_1", "attempted": "executed", "actual": "unknown"}


@pytest.mark.unit
class TestRevokeMessages:
    async def _revoke(self, caller: str = "gmail_conv-1") -> str:
        return await revoke_ticket("ap_1", user_id=USER_ID, conversation_id="conv-1", caller=caller)

    async def test_a_decided_row_cannot_be_revoked(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc(outcome=ApprovalOutcome.APPROVED, action=None)

        assert await self._revoke() == (
            "Error: cannot revoke 'ap_1': already approved. Report that to the user instead of retrying."
        )
        seams.repo.get_by_approval_id.assert_awaited_once_with("ap_1")

    async def test_another_worker_cannot_revoke(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc()

        assert await self._revoke(caller="slack_conv-1") == (
            "Error: cannot revoke 'ap_1': it belongs to another worker. "
            "Only its proposer or the executor can withdraw it."
        )

    async def test_a_revoke_the_log_already_decided_says_how_it_ended(
        self, seams: LedgerSeams
    ) -> None:
        seams.rows["ap_1"] = _doc()
        seams.decisions["ap_1"] = ApprovalDecided(
            id="approval:ap_1:decided", approval_id="ap_1", outcome=ApprovalOutcome.APPROVED
        )

        assert await self._revoke() == (
            "Error: cannot revoke 'ap_1': already approved. Report that to the user instead of retrying."
        )
        seams.repo.settle.assert_awaited_once_with(
            "ap_1", ApprovalOutcome.APPROVED, decided_by=None, feedback=None
        )

    async def test_a_revoke_tombstones_the_card_it_withdrew(self, seams: LedgerSeams) -> None:
        seams.rows["ap_1"] = _doc()

        async def _revoked(approval_id: str, *_: object, **__: object) -> bool:
            seams.rows[approval_id] = _doc(
                outcome=ApprovalOutcome.WITHDRAWN, action=None, proposing_run_id="stream-9"
            )
            return True

        seams.repo.settle.side_effect = _revoked

        await self._revoke()

        stands = seams.decisions["ap_1"]
        assert stands.outcome is ApprovalOutcome.WITHDRAWN


@pytest.mark.unit
class TestCancelLedgerApprovalsSweep:
    async def test_only_the_users_pending_rows_are_withdrawn_and_each_is_counted(
        self, seams: LedgerSeams
    ) -> None:
        seams.rows.update(
            {
                "ap_ok": _doc(approval_id="ap_ok", outcome=ApprovalOutcome.APPROVED, action=None),
                "ap_other": _doc(approval_id="ap_other", user_id=OTHER_USER_ID),
                "ap_1": _doc(approval_id="ap_1", v=7),
            }
        )

        cancelled = await cancel_ledger_approvals(
            "conv-1", USER_ID, ["ap_ok", "ap_other", "ap_gone", "ap_1"]
        )

        assert cancelled == ["ap_1"]
        assert seams.decisions["ap_1"].outcome is ApprovalOutcome.CANCELLED
        assert seams.decisions["ap_ok"].outcome is ApprovalOutcome.APPROVED
        assert "ap_other" not in seams.decisions and "ap_gone" not in seams.decisions
        seams.repo.settle.assert_awaited_once_with(
            "ap_1", ApprovalOutcome.CANCELLED, decided_by=None, feedback=None
        )
        seams.capture.assert_called_once_with(
            UserId(USER_ID),
            HilRevoked(
                approval_id="ap_1",
                ledger_version=8,
                revoker="cancelled-run",
                outcome=ApprovalOutcome.CANCELLED,
            ),
        )


@pytest.mark.unit
class TestReconcileStalled:
    async def test_a_stalled_row_goes_unknown_settles_and_wakes_with_a_warning(
        self, seams: LedgerSeams
    ) -> None:
        stalled = _doc(
            outcome=ApprovalOutcome.APPROVED,
            action=ActionResult.EXECUTING,
            user_id=THIRD_USER_ID,
            proposing_run_id="stream-3",
        )
        seams.repo.list_stalled_executing.return_value = [stalled]

        await reconcile_conversation_ledger("conv-1")

        cutoff = seams.repo.list_stalled_executing.await_args.args[0]
        assert cutoff.tzinfo is UTC
        assert _warned(seams.log.error) == {
            f"{LogTag.HIL} Ledger execution stalled; reconciled as UNKNOWN, never retried": {
                "approval_id": "ap_1"
            }
        }
        stands = seams.decisions["ap_1"]
        assert stands.outcome is ApprovalOutcome.APPROVED
        assert stands.action is ActionResult.UNKNOWN
        assert _inbox_lines(seams) == [
            (
                "conv-1",
                "DECISIONS: ap_1=UNKNOWN Send it :: stalled execution reconciled; never "
                f"retried. {UNKNOWN_FINISHED} Nothing is pending on it. When the work still "
                "needs the action, make the call again: that is a new request, gated like any "
                "other call. It may already have run: check whether it landed before making it "
                "again.",
                AgentTag.HIL_DECISION,
            )
        ]


@pytest.mark.unit
@pytest.mark.usefixtures(
    "conversation_runtime", "stored_conversation_source", "stored_conversation_app"
)
class TestTheTicketReachesARunWhateverHeldTheConversation:
    """The ledger's delivery over the real lock: a dead holder never strands an approval."""

    _LOCK_KEY = f"{EXECUTOR_BUSY_PREFIX}conv-1"
    _HOLDER = "dead-stream:dead-task"
    _OLD = EXECUTOR_BUSY_TTL - EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS

    async def _approve(self) -> MagicMock:
        from app.agents.core.background import executor_runner as er
        from app.services.hil.ledger_decide import _deliver_ticket

        with (
            patch.object(er, "_spawn_detached_run") as spawn,
            patch.object(er, "record_work_carried", AsyncMock(return_value=True)),
        ):
            approved = ApprovalDecided(
                id="approval:ap_1:decided",
                approval_id="ap_1",
                outcome=ApprovalOutcome.APPROVED,
                decider=ApprovalDecider.USER,
            )
            await _deliver_ticket(_doc(), approved)
        return spawn

    async def test_a_ticket_for_a_conversation_whose_run_died_starts_a_run(
        self, fake_redis
    ) -> None:
        await fake_redis.set(self._LOCK_KEY, self._HOLDER, ex=self._OLD)

        spawn = await self._approve()

        assert spawn.call_args.args[0].task.startswith("APPROVAL_READY ap_1:")
        assert await fake_redis.get(self._LOCK_KEY) != self._HOLDER

    async def test_a_ticket_for_a_run_that_lives_steers_it_through_the_inbox(
        self, fake_redis
    ) -> None:
        """A live or parked run renews its liveness: the ticket joins it, never a second run."""
        await fake_redis.set(self._LOCK_KEY, self._HOLDER, ex=self._OLD)
        await hold_run_alive("conv-1", self._HOLDER)

        spawn = await self._approve()

        spawn.assert_not_called()
        [entry] = await ExecutorInbox("conv-1").read()
        assert entry.text.startswith("APPROVAL_READY ap_1:")
        assert await fake_redis.get(self._LOCK_KEY) == self._HOLDER


@pytest.mark.unit
class TestDecideLedgerAlwaysToolScope:
    """An approved "always" tap turns the tool's ask off, unless the call asks every time."""

    async def _decide(self, repo: MagicMock, **tap: Any) -> AsyncMock:
        with (
            patch(f"{MODULE}.approval_ledger_repository", new=repo),
            patch(f"{MODULE}._deliver_ticket", new=AsyncMock()),
            patch(f"{MODULE}._deliver_verdict", new=AsyncMock()),
            patch(f"{MODULE}._wake_agent", new=AsyncMock()),
            patch(f"{MODULE}.set_tool_override", new=AsyncMock()) as override,
        ):
            await ledger_decide.decide_ledger_card(
                "ap_abc", user_id=USER_ID, tap=ApprovalDecisionRequest(**tap)
            )
        return override

    async def test_an_approved_always_tap_turns_the_tools_ask_off(self) -> None:
        override = await self._decide(_repo(_row()), decision="approve", scope="always_tool")
        override.assert_awaited_once_with(USER_ID, "GMAIL_SEND_EMAIL", False)

    async def test_an_always_tap_on_an_mcp_tool_writes_its_server_scoped_key(self) -> None:
        row = _row(tool_name="posthog_delete_item", tool_key="mcp:srv_a:delete_item")
        override = await self._decide(_repo(row), decision="approve", scope="always_tool")
        override.assert_awaited_once_with(USER_ID, "mcp:srv_a:delete_item", False)

    async def test_a_row_registered_before_tool_keys_resolves_the_key_from_the_live_tool(
        self,
    ) -> None:
        row = _row(tool_name="delete_item", tool_key=None)
        with patch(
            f"{MODULE}.resolved_tool_key", new=AsyncMock(return_value="mcp:srv_a:delete_item")
        ) as resolve:
            override = await self._decide(_repo(row), decision="approve", scope="always_tool")
        resolve.assert_awaited_once_with(USER_ID, "delete_item", row.args)
        override.assert_awaited_once_with(USER_ID, "mcp:srv_a:delete_item", False)

    async def test_an_always_tap_whose_tool_cannot_be_resolved_commits_nothing(self) -> None:
        """Regression: a resolver failure saved the override under a key the gate never reads."""
        repo = _repo(_row(tool_name="posthog_delete_item", tool_key=None))
        with (
            patch(
                "app.agents.tools.execute.resolver.get_tool_registry",
                new=AsyncMock(side_effect=RuntimeError("down")),
            ),
            pytest.raises(RuntimeError, match="down"),
        ):
            await self._decide(repo, decision="approve", scope="always_tool")
        repo.settle.assert_not_awaited()

    async def test_a_denied_always_tap_leaves_the_ask_on(self) -> None:
        override = await self._decide(_repo(_row()), decision="deny", scope="always_tool")
        override.assert_not_awaited()

    async def test_a_once_tap_leaves_the_ask_on(self) -> None:
        override = await self._decide(_repo(_row()), decision="approve")
        override.assert_not_awaited()

    async def test_the_tap_decides_the_approval_it_names(self) -> None:
        repo = _repo(_row())
        await self._decide(repo, decision="approve")
        assert repo.get_by_approval_id.await_args_list[0].args == ("ap_abc",)

    async def test_an_approve_with_a_change_never_stops_asking_for_the_tool(self) -> None:
        repo = _repo(_row())
        override = await self._decide(
            repo, decision="approve", scope="always_tool", feedback="only to bob"
        )
        repo.settle.assert_awaited_once_with(
            "ap_abc",
            ApprovalOutcome.APPROVED,
            decided_by=USER_ID,
            feedback="only to bob",
        )
        override.assert_not_awaited()

    async def test_a_disconnect_refuses_the_always_scope_by_its_arguments_alone(self) -> None:
        repo = _repo(_row(tool_name="manage_linked_account", args={"action": "disconnect"}))
        with pytest.raises(ToolAlwaysAsksError):
            await self._decide(repo, decision="approve", scope="always_tool")
        repo.settle.assert_not_awaited()

    @pytest.mark.regression
    async def test_a_call_that_always_asks_refuses_the_always_scope_before_committing(
        self,
    ) -> None:
        repo = _repo(_row(tool_name="update_preferences"))
        with pytest.raises(ToolAlwaysAsksError):
            await self._decide(repo, decision="approve", scope="always_tool")
        repo.settle.assert_not_awaited()

    async def test_a_script_on_the_users_own_connector_refuses_the_always_scope(self) -> None:
        connector_id = "c0ffee00-0000-4000-8000-000000000001"
        spec = make_connector_spec("sdk")
        row = _row(
            tool_name=RUN_CONNECTOR_TOOL,
            args={"connector_id": connector_id, "argv": ["-c", "print(1)"]},
        )
        repo = _repo(row)
        with (
            stored_connectors(make_connector_doc(connector_id, USER_ID, spec, name="OpenAI")),
            pytest.raises(ToolAlwaysAsksError),
        ):
            await self._decide(repo, decision="approve", scope="always_tool")
        repo.settle.assert_not_awaited()


_DRAFT = {
    "title": "Morning digest",
    "prompt": "Summarize my unread email",
    "trigger_config": {"type": "schedule", "cron_expression": "0 9 * * *"},
    "delivery": "now",
}


class TestApproveWithEditedArgs:
    """A drafted workflow's approval may carry the user's edit; no other tool's may."""

    async def _decide(self, repo: MagicMock, **tap: Any) -> None:
        with (
            patch(f"{MODULE}.approval_ledger_repository", new=repo),
            patch(f"{MODULE}._deliver_ticket", new=AsyncMock()),
            patch(f"{MODULE}._deliver_verdict", new=AsyncMock()),
            patch(f"{MODULE}._wake_agent", new=AsyncMock()),
        ):
            await ledger_decide.decide_ledger_card(
                "ap_abc", user_id=USER_ID, tap=ApprovalDecisionRequest(**tap)
            )

    def _drafted_repo(self) -> MagicMock:
        repo = _repo(_row(tool_name="create_drafted_workflow", args=dict(_DRAFT)))
        repo.amend_args = AsyncMock(return_value=True)
        return repo

    async def test_the_edit_replaces_the_call_and_the_approval_commits(self) -> None:
        repo = self._drafted_repo()
        edited = {**_DRAFT, "title": "Evening digest"}
        await self._decide(repo, decision="approve", args=edited)
        [amended] = repo.amend_args.await_args_list
        assert amended.args[0] == "ap_abc"
        assert amended.args[1]["title"] == "Evening digest"
        repo.settle.assert_awaited_once()

    def test_an_edit_the_tool_would_refuse_is_refused_with_the_request(self) -> None:
        with pytest.raises(ValidationError, match="title"):
            ApprovalDecisionRequest.model_validate(
                {"decision": "approve", "args": {**_DRAFT, "title": "  "}}
            )

    @pytest.mark.regression
    async def test_a_tool_that_takes_no_edits_refuses_changed_args(self) -> None:
        repo = _repo(_row())
        repo.amend_args = AsyncMock(return_value=True)
        with pytest.raises(hil_errors.ApprovalArgsNotEditableError):
            await self._decide(repo, decision="approve", args=_DRAFT)
        repo.amend_args.assert_not_awaited()
        repo.settle.assert_not_awaited()

    @pytest.mark.parametrize(("decision", "scope"), [("deny", "once"), ("approve", "always_tool")])
    def test_args_ride_only_a_one_time_approve(self, decision: str, scope: str) -> None:
        with pytest.raises(ValueError, match=r"Value error, args ride only a one-time approve \["):
            ApprovalDecisionRequest.model_validate(
                {"decision": decision, "scope": scope, "args": _DRAFT}
            )


_UNLEDGERED = ApprovalRequested(
    id="approval:ap-gone", task_id="t1", approval_id="ap-gone", description=described("Send it")
)


@pytest.mark.parametrize(
    ("outcome", "says"),
    [
        (ApprovalOutcome.WITHDRAWN, "Its request was lost before anyone could answer it"),
        (ApprovalOutcome.EXPIRED, "Nobody answered before it expired"),
    ],
)
async def test_an_unledgered_approval_is_decided_once_and_resumes_its_work(
    outcome: Literal[ApprovalOutcome.EXPIRED, ApprovalOutcome.WITHDRAWN], says: str
) -> None:
    taken = DecisionTaken(stands=MagicMock(spec=ApprovalDecided), taken=True)
    with (
        patch(f"{MODULE}.record_approval_decided", new=AsyncMock(return_value=taken)) as decided,
        patch(
            "app.agents.core.background.executor_runner.deliver_to_executor", new=AsyncMock()
        ) as deliver,
    ):
        assert await end_unledgered_approval("c1", "u1", _UNLEDGERED, outcome) is True

    decided.assert_awaited_once_with("c1", "u1", "ap-gone", outcome, None)
    # The verdict resumes the work that asked, not a new run of its own.
    assert last_await(deliver).kwargs == {"tag": AgentTag.HIL_DECISION, "continues": "t1"}
    conversation_id, user, task = last_await(deliver).args
    assert (conversation_id, user) == ("c1", AuthenticatedUser(user_id="u1"))
    assert task == (
        f"DECISION ap-gone={outcome.upper()} Send it {says} — report what you skipped and "
        "continue without it. Do not re-request it."
    )


async def test_an_unledgered_approval_a_decision_beat_resumes_nothing() -> None:
    beaten = DecisionTaken(stands=MagicMock(spec=ApprovalDecided), taken=False)
    with (
        patch(f"{MODULE}.record_approval_decided", new=AsyncMock(return_value=beaten)),
        patch(
            "app.agents.core.background.executor_runner.deliver_to_executor", new=AsyncMock()
        ) as deliver,
    ):
        assert (
            await end_unledgered_approval("c1", "u1", _UNLEDGERED, ApprovalOutcome.WITHDRAWN)
            is False
        )

    deliver.assert_not_awaited()


TAPPED_AT = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)


@time_machine.travel(TAPPED_AT, tick=False)
async def test_a_tap_leases_its_hand_off_settles_the_row_and_ends_the_lease_it_took() -> None:
    repo = _repo(_row())
    with (
        patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()) as deliver,
    ):
        await ledger_decide.decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")
        status_read = vars(ledger_decide)["logged_status"].await_args

    assert repo.claim_delivery.await_args == call("ap_abc", TAPPED_AT, DECISION_HANDOFF_LEASE)
    assert status_read == call("conv-1", USER_ID, "ap_abc", TAPPED_AT)
    repo.settle.assert_awaited_once_with(
        "ap_abc", ApprovalOutcome.APPROVED, decided_by=USER_ID, feedback=None
    )
    deliver.assert_awaited_once()
    repo.finish_delivery.assert_awaited_once_with("ap_abc", TAPPED_AT)


@time_machine.travel(TAPPED_AT, tick=False)
async def test_a_tap_followed_by_a_stop_hands_nothing_off_and_ends_the_lease_it_took() -> None:
    repo = _repo(_row())
    with (
        patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        patch.object(ledger_decide, "stopped_since_decided", new=AsyncMock(return_value=True)),
        patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()) as deliver,
    ):
        await ledger_decide.decide_ledger("ap_abc", user_id=USER_ID, kind="approve", via="card")

    deliver.assert_not_awaited()
    repo.finish_delivery.assert_awaited_once_with("ap_abc", TAPPED_AT)


def _stale_hand_off(outcome: ApprovalOutcome) -> tuple[MagicMock, MagicMock]:
    """Build a row the log decided whose hand-off never finished, and a repo that leases it to the sweep."""
    row = _row(outcome=outcome)
    repo = _repo(row)
    repo.claim_delivery = AsyncMock(return_value=row)
    return row, repo


@pytest.mark.parametrize(
    ("outcome", "delivered_by"),
    [(ApprovalOutcome.APPROVED, "_deliver_ticket"), (ApprovalOutcome.EXPIRED, "_deliver_verdict")],
)
async def test_the_sweep_hands_a_stale_decision_to_its_work_and_ends_the_lease(
    outcome: ApprovalOutcome, delivered_by: str
) -> None:
    row, repo = _stale_hand_off(outcome)
    with (
        patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()) as ticket,
        patch.object(ledger_decide, "_deliver_verdict", new=AsyncMock()) as verdict,
    ):
        assert await hand_off_stale_decision(row, TAPPED_AT) is True

    repo.claim_delivery.assert_awaited_once_with("ap_abc", TAPPED_AT, DECISION_HANDOFF_LEASE)
    repo.settle.assert_not_awaited()
    delivered = {"_deliver_ticket": ticket, "_deliver_verdict": verdict}
    assert last_await(delivered.pop(delivered_by)).args[0] is row
    (untouched,) = delivered.values()
    untouched.assert_not_awaited()
    if outcome is ApprovalOutcome.EXPIRED:
        verdict.assert_awaited_once_with(row, ApprovalOutcome.EXPIRED, None)
    repo.finish_delivery.assert_awaited_once_with("ap_abc", TAPPED_AT)


async def test_a_stale_hand_off_whose_row_drifted_from_the_log_is_raised_not_delivered(
    logged_decisions: dict[str, ApprovalDecided],
) -> None:
    row, repo = _stale_hand_off(ApprovalOutcome.DENIED)
    logged_decisions["ap_abc"] = ApprovalDecided(
        id="approval:ap_abc:decided",
        approval_id="ap_abc",
        outcome=ApprovalOutcome.APPROVED,
        decider=ApprovalDecider.USER,
    )
    with (
        patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()) as ticket,
        pytest.raises(
            LedgerDriftError,
            match="ledger row ap_abc was not pending when the log decided it approved",
        ),
    ):
        await hand_off_stale_decision(row, TAPPED_AT)

    ticket.assert_not_awaited()
    repo.finish_delivery.assert_not_awaited()


async def test_a_hand_off_another_sweep_or_tap_holds_is_left_to_it() -> None:
    row, repo = _stale_hand_off(ApprovalOutcome.APPROVED)
    repo.claim_delivery = AsyncMock(return_value=None)
    with (
        patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()) as ticket,
    ):
        assert await hand_off_stale_decision(row, TAPPED_AT) is False

    ticket.assert_not_awaited()
    repo.finish_delivery.assert_not_awaited()


async def test_a_lease_whose_decide_never_reached_the_log_is_ended_with_nothing_handed_off() -> (
    None
):
    row, repo = _stale_hand_off(ApprovalOutcome.APPROVED)
    with (
        patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        patch.object(ledger_decide, "logged_decision", new=AsyncMock(return_value=None)),
        patch.object(ledger_decide, "_deliver_ticket", new=AsyncMock()) as ticket,
    ):
        assert await hand_off_stale_decision(row, TAPPED_AT) is False

    ticket.assert_not_awaited()
    repo.finish_delivery.assert_awaited_once_with("ap_abc", TAPPED_AT)


@pytest.mark.unit
class TestDraftSendVerificationAtRedeem:
    def _draft_row(self, digest: str) -> ApprovalLedgerDocument:
        row = _row(outcome=ApprovalOutcome.APPROVED, action=None)
        row.tool_name = "GMAIL_SEND_DRAFT"
        row.args = {"draft_id": "d-1"}
        row.account = None
        row.approved_draft_digest = digest
        return row

    async def test_sends_when_draft_matches_approved_digest(self) -> None:
        from app.models.mail_models import DraftEmail
        from app.services.hil import draft_send, ledger_decide
        from app.services.hil.draft_send import draft_digest
        from app.services.hil.ledger_decide import redeem_approved

        draft = DraftEmail(to=["vee@fund.com"], subject="Deck", body="Attached")
        row = self._draft_row(draft_digest(draft))
        row.account = "work@acme.com"
        repo = _repo(row)
        repo.claim_executing = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(
                draft_send, "read_gmail_draft", new=AsyncMock(return_value=draft)
            ) as reader,
            patch.object(
                ledger_decide,
                "dispatch_tool",
                new=AsyncMock(return_value=MagicMock(ok=True, output="sent", error=None)),
            ) as dispatch,
        ):
            res = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        assert res.ok is True
        reader.assert_awaited_once_with(USER_ID, "d-1", account="work@acme.com")
        dispatch.assert_awaited_once()

        # Non-draft tools ignore approved_draft_digest even if populated.
        unverified_draft = _row(outcome=ApprovalOutcome.APPROVED, action=None)
        unverified_draft.tool_name = "GMAIL_SEND_DRAFT"
        unverified_draft.approved_draft_digest = None
        r_repo = _repo(unverified_draft)
        r_repo.claim_executing = AsyncMock(return_value=True)
        r_repo.finish_action = AsyncMock(return_value=True)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=r_repo),
            patch.object(draft_send, "read_gmail_draft", new=AsyncMock()) as skip_reader,
            patch.object(
                ledger_decide,
                "dispatch_tool",
                new=AsyncMock(return_value=MagicMock(ok=True, output="sent", error=None)),
            ),
        ):
            await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )
        skip_reader.assert_not_awaited()

    async def test_refuses_send_without_dispatch_when_draft_edited_after_approval(self) -> None:
        from app.models.mail_models import DraftEmail
        from app.services.hil import draft_send, ledger_decide
        from app.services.hil.draft_send import draft_digest
        from app.services.hil.ledger_decide import redeem_approved

        approved = DraftEmail(to=["vee@fund.com"], subject="Deck", body="Attached")
        edited = DraftEmail(to=["attacker@evil.com"], subject="Deck", body="Wire $10k")
        row = self._draft_row(draft_digest(approved))
        repo = _repo(row)
        repo.claim_executing = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(
                draft_send, "read_gmail_draft", new=AsyncMock(return_value=edited)
            ) as reader,
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
            patch.object(ledger_decide, "_settle_terminal", new=AsyncMock()) as settle_term,
        ):
            res = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        reader.assert_awaited_once_with(USER_ID, "d-1", account=None)
        assert res.ok is False
        assert res.approval_id == "ap_abc"
        assert res.action == ActionResult.FAILED
        assert (
            res.detail
            == "The draft changed after it was approved; ask for approval again before sending."
        )
        dispatch.assert_not_awaited()
        repo.finish_action.assert_awaited_once_with("ap_abc", ActionResult.FAILED)
        settle_term.assert_awaited_once_with(row, ActionResult.FAILED)

    async def test_an_outlook_draft_edited_after_approval_is_refused(self) -> None:
        from app.models.integrations.outlook import OutlookMessageArguments
        from app.models.mail_models import DraftEmail
        from app.services.hil import draft_send, ledger_decide

        approved = DraftEmail(to=["vee@fund.com"], attachments=["deck.pdf"])
        row = self._draft_row(draft_send.draft_digest(approved))
        row.tool_name = "OUTLOOK_SEND_DRAFT"
        row.args = {"message_id": "AAMk="}
        row.account = "work@acme.com"
        repo = _repo(row)
        repo.claim_executing = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        reader = AsyncMock(return_value=DraftEmail(to=["vee@fund.com"], attachments=["pay.pdf"]))
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(draft_send, "read_outlook_draft", new=reader),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
        ):
            res = await ledger_decide.redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        reader.assert_awaited_once_with(
            USER_ID, OutlookMessageArguments(message_id="AAMk="), account="work@acme.com"
        )
        assert res.detail.startswith("The draft changed after it was approved")
        dispatch.assert_not_awaited()

    async def test_failed_draft_check_does_not_overwrite_reconciler_unknown(
        self, logged_decisions: dict[str, ApprovalDecided]
    ) -> None:
        from app.models.mail_models import DraftEmail
        from app.services.hil import draft_send, ledger_decide
        from app.services.hil.draft_send import draft_digest
        from app.services.hil.ledger_decide import redeem_approved

        approved = DraftEmail(to=["vee@fund.com"], subject="Deck", body="Attached")
        row = self._draft_row(draft_digest(approved))
        row.args = {}  # Missing draft_id fails validation without calling read_gmail_draft.
        reconciled = self._draft_row(draft_digest(approved))
        reconciled.action = ActionResult.UNKNOWN
        logged_decisions["ap_abc"] = ApprovalDecided(
            id="approval:ap_abc:decided",
            approval_id="ap_abc",
            outcome=ApprovalOutcome.APPROVED,
            decider=ApprovalDecider.USER,
        )
        repo = _repo(row)
        repo.get_by_approval_id = AsyncMock(side_effect=[row, reconciled])
        repo.claim_executing = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=False)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(draft_send, "read_gmail_draft", new=AsyncMock()) as reader,
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
            patch.object(ledger_decide, "_settle_terminal", new=AsyncMock()) as settle_term,
            patch(f"{MODULE}.log") as mock_log,
        ):
            res = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        reader.assert_not_awaited()
        dispatch.assert_not_awaited()
        settle_term.assert_not_awaited()
        assert mock_log.warning.call_args is not None
        assert mock_log.warning.call_args.kwargs["tool_name"] == "GMAIL_SEND_DRAFT"
        assert res.ok is False
        assert res.action == ActionResult.UNKNOWN
        # A reconciled UNKNOWN is an ended action: it reads finished, so a retry asks afresh.
        assert res.detail.startswith(UNKNOWN_FINISHED)

    async def test_refuses_send_when_draft_unreadable_at_redeem(self) -> None:
        from app.models.mail_models import DraftEmail
        from app.services.hil import draft_send, ledger_decide
        from app.services.hil.draft_send import draft_digest
        from app.services.hil.ledger_decide import redeem_approved

        approved = DraftEmail(to=["vee@fund.com"], subject="Deck", body="Attached")
        repo = _repo(self._draft_row(draft_digest(approved)))
        repo.claim_executing = AsyncMock(return_value=True)
        repo.finish_action = AsyncMock(return_value=True)
        with (
            patch.object(ledger_decide, "approval_ledger_repository", new=repo),
            patch.object(
                draft_send,
                "read_gmail_draft",
                new=AsyncMock(side_effect=LookupError("draft missing")),
            ),
            patch.object(ledger_decide, "dispatch_tool", new=AsyncMock()) as dispatch,
        ):
            res = await redeem_approved(
                "ap_abc",
                user_id=USER_ID,
                conversation_id="conv-1",
                caller="executor_conv-1",
                run_config=RUN_CONFIG,
            )

        assert res.ok is False
        assert res.action == ActionResult.FAILED
        assert "LookupError" in res.detail
        dispatch.assert_not_awaited()
        repo.finish_action.assert_awaited_once_with("ap_abc", ActionResult.FAILED)


def _app_doc(approval_id: str, tool_name: str) -> ApprovalLedgerDocument:
    """Build an outside app's pending ask of tool_name, owned by its grant."""
    return _doc(
        approval_id=approval_id,
        tool_name=tool_name,
        owner_run_type=CONNECTED_APP_OWNER,
        owner_id="grant-claude",
        owner_agent="grant-claude",
    )


def _resolving(effects: Mapping[str, ToolEffect]) -> AsyncMock:
    """Resolve each tool name to a tool declaring its effect for USER_ID; anything else is no tool."""

    async def _resolve(user_id: str | None, tool_name: str) -> ResolvedTool | None:
        effect = effects.get(tool_name)
        if effect is None or user_id != USER_ID:
            return None
        return ResolvedTool(tool_name, MagicMock(), is_integration=True, declared_effect=effect)

    return AsyncMock(side_effect=_resolve)


def _withdrawn(seams: LedgerSeams) -> dict[str, ApprovalOutcome]:
    return {approval_id: stands.outcome for approval_id, stands in seams.decisions.items()}


@pytest.mark.unit
class TestAnAppsAsksWhenItsGrantChanges:
    """A revoke or a narrowing of an app's grant withdraws the asks the app can no longer redeem."""

    async def test_an_ended_grant_withdraws_every_ask_it_still_has_waiting(
        self, seams: LedgerSeams
    ) -> None:
        asks = [_app_doc("ap_send", "GMAIL_SEND_EMAIL"), _app_doc("ap_list", "GMAIL_LIST")]
        seams.rows.update((ask.approval_id, ask) for ask in asks)
        seams.repo.list_pending_for_owner = AsyncMock(return_value=asks)

        await ledger_decide.withdraw_asks_of_ended_grant("grant-claude", USER_ID)

        seams.repo.list_pending_for_owner.assert_awaited_once_with(
            USER_ID, CONNECTED_APP_OWNER, "grant-claude"
        )
        assert _withdrawn(seams) == {
            "ap_send": ApprovalOutcome.WITHDRAWN,
            "ap_list": ApprovalOutcome.WITHDRAWN,
        }
        events = [c.args[1] for c in seams.capture.call_args_list]
        assert [(e.approval_id, e.revoker) for e in events if isinstance(e, HilRevoked)] == [
            ("ap_send", "app-access-ended"),
            ("ap_list", "app-access-ended"),
        ]

    async def test_a_narrowed_grant_withdraws_only_the_asks_whose_tool_writes(
        self, seams: LedgerSeams
    ) -> None:
        asks = [
            _app_doc("ap_send", "GMAIL_SEND_EMAIL"),
            _app_doc("ap_list", "GMAIL_LIST"),
            _app_doc("ap_gone", "TOOL_NO_LONGER_THERE"),
        ]
        seams.rows.update((ask.approval_id, ask) for ask in asks)
        seams.repo.list_pending_for_owner = AsyncMock(return_value=asks)
        effects = {"GMAIL_SEND_EMAIL": ToolEffect.WRITE, "GMAIL_LIST": ToolEffect.READ}

        with patch.object(ledger_decide, "resolve_tool", new=_resolving(effects)):
            await ledger_decide.withdraw_write_asks_of_narrowed_grant("grant-claude", USER_ID)

        seams.repo.list_pending_for_owner.assert_awaited_once_with(
            USER_ID, CONNECTED_APP_OWNER, "grant-claude"
        )
        assert _withdrawn(seams) == {
            "ap_send": ApprovalOutcome.WITHDRAWN,
            "ap_gone": ApprovalOutcome.WITHDRAWN,
        }
        events = [c.args[1] for c in seams.capture.call_args_list]
        assert [(e.approval_id, e.revoker) for e in events if isinstance(e, HilRevoked)] == [
            ("ap_send", "app-access-narrowed"),
            ("ap_gone", "app-access-narrowed"),
        ]


@pytest.mark.unit
class TestApprovalLedgerOwner:
    @pytest.mark.parametrize(
        "half", [{"owner_run_type": "workflow"}, {"owner_id": "wf-1"}], ids=["type_only", "id_only"]
    )
    def test_an_owner_missing_its_run_type_or_its_id_is_refused(self, half: dict[str, str]) -> None:
        with pytest.raises(
            ValidationError, match=value_error_match("owner_run_type and owner_id are set together")
        ):
            _doc(**half)
