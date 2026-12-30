"""Attacks on the approval bridge (app/services/hil/bridge.py)."""

from collections.abc import Iterator
from dataclasses import dataclass, replace
from unittest.mock import MagicMock, patch

import pytest

from app.models.hil_models import ApprovalDescription
from app.models.jev_models import JudgeScores
from app.services.hil.bridge import announce_approval
from app.services.hil.utils import GatedApproval, GatedCall, WhyAsked
from shared.py.analytics import UserId
from shared.py.analytics.catalog.hil import HilCardShown
from shared.py.approvals import HilAskReason, HilGuardSource, JevChoice

from .conftest import CONVERSATION_ID, USER_ID

MODULE = "app.services.hil.bridge"

APPROVAL = GatedApproval(
    approval_id="ap_1",
    stream_id="stream_1",
    user_id=USER_ID,
    conversation_id=CONVERSATION_ID,
    tool_call=GatedCall(name="send_email", id="call_1", args={"to": "ada@example.com"}),
    summary="Send an email to ada@example.com",
    description=ApprovalDescription(
        action="Send an email", headline="Email ada@example.com", details=[]
    ),
    integration_name="Gmail",
    why=WhyAsked(HilAskReason.MODE, HilGuardSource.REGISTRY),
    integration_id=None,
)


@dataclass
class _Seams:
    capture: MagicMock
    push: MagicMock
    spawn: MagicMock


@pytest.fixture
def seams() -> Iterator[_Seams]:
    with (
        patch(f"{MODULE}.capture") as capture,
        patch(f"{MODULE}.notify_approval_pending", MagicMock(return_value="push")) as push,
        patch(f"{MODULE}.spawn_logged_task") as spawn,
    ):
        yield _Seams(capture=capture, push=push, spawn=spawn)


class TestAnnounceApproval:
    async def test_the_push_names_this_approval_and_runs_detached(self, seams: _Seams) -> None:
        """Detached, so a push that fails can never hold the gate."""
        announce_approval(APPROVAL, background=False)

        seams.push.assert_called_once_with(APPROVAL)
        seams.spawn.assert_called_once_with(
            "approval_pending_notification",
            "push",
            user={"id": USER_ID},
            conversation_id=CONVERSATION_ID,
            approval_id="ap_1",
        )

    async def test_the_card_event_says_why_it_asked_and_what_the_judge_said(
        self, seams: _Seams
    ) -> None:
        judged = replace(
            APPROVAL,
            why=WhyAsked(
                HilAskReason.JUDGE_NOT_CONFIDENT,
                HilGuardSource.CLASSIFIED_NOW,
                JudgeScores(choice=JevChoice.AUTHORIZED, confidence=0.71, objection=0.93),
            ),
            integration_id="gmail",
        )
        announce_approval(judged, background=True)

        seams.capture.assert_called_once_with(
            UserId(USER_ID),
            HilCardShown(
                approval_id="ap_1",
                tool_name="send_email",
                ledger_version=0,
                background=True,
                asked_because=HilAskReason.JUDGE_NOT_CONFIDENT,
                guarded_by=HilGuardSource.CLASSIFIED_NOW,
                integration="gmail",
                judge_choice=JevChoice.AUTHORIZED,
                judge_confidence=0.71,
                judge_objection=0.93,
            ),
        )

    async def test_a_policy_ask_carries_no_judge_numbers(self, seams: _Seams) -> None:
        announce_approval(APPROVAL, background=False)

        [(_, event), _kwargs] = seams.capture.call_args
        assert isinstance(event, HilCardShown)
        assert (event.asked_because, event.guarded_by, event.integration) == (
            HilAskReason.MODE,
            HilGuardSource.REGISTRY,
            None,
        )
        assert (event.judge_choice, event.judge_confidence, event.judge_objection) == (
            None,
            None,
            None,
        )
