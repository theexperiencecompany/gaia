"""The conversation log around the real approval ledger: it keeps what was asked and takes each first decision."""

from __future__ import annotations

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import datetime
from unittest.mock import AsyncMock, patch

from app.models.conversation_log_models import ApprovalDecided, ApprovalRequested
from app.services.conversation.work_log import DecisionTaken
from app.services.hil import gate, ledger_decide, second_try
from app.services.tasks import ask_files, asks, undelivered
from shared.py.approvals import ApprovalDecider, ApprovalOutcome, ApprovalStatus


@contextmanager
def pretend_decisions() -> Generator[dict[str, ApprovalDecided]]:
    """Take each approval's first decision and read it back for every later one."""
    taken: dict[str, ApprovalDecided] = {}

    async def record(
        _conversation: str,
        _user: str,
        approval_id: str,
        outcome: ApprovalOutcome,
        decider: ApprovalDecider | None,
        *,
        feedback: str | None = None,
    ) -> DecisionTaken:
        is_first = approval_id not in taken
        if is_first:
            taken[approval_id] = ApprovalDecided(
                id=f"approval:{approval_id}:decided",
                approval_id=approval_id,
                outcome=outcome,
                decider=decider,
                feedback=feedback,
            )
        return DecisionTaken(stands=taken[approval_id], taken=is_first)

    async def status(_conversation: str, _user: str, approval_id: str, _now: datetime) -> object:
        return ApprovalStatus.APPROVED if approval_id in taken else ApprovalStatus.WAITING

    async def decision(_conversation: str, _user: str, approval_id: str) -> ApprovalDecided | None:
        return taken.get(approval_id)

    with (
        patch.object(ledger_decide, "record_approval_decided", record),
        patch.object(ledger_decide, "logged_decision", decision),
        patch.object(ledger_decide, "logged_status", status),
        patch.object(ledger_decide, "stopped_since_decided", AsyncMock(return_value=False)),
    ):
        yield taken


@contextmanager
def pretend_requests() -> Generator[dict[str, ApprovalRequested]]:
    """Keep what each approval's card says when it is asked, and read it back wherever it is shown."""
    asked: dict[str, ApprovalRequested] = {}

    async def record(_conversation: str, _user: str, request: ApprovalRequested) -> None:
        asked[request.approval_id] = request

    async def read(
        _conversation: str, _user: str, approval_ids: Sequence[str]
    ) -> dict[str, ApprovalRequested]:
        return {id_: asked[id_] for id_ in approval_ids if id_ in asked}

    async def read_one(
        _conversation: str, _user: str, approval_id: str
    ) -> ApprovalRequested | None:
        return asked.get(approval_id)

    with (
        patch.object(gate, "record_approval_requested", record),
        patch.object(gate, "announce_approval", lambda *_args, **_kwargs: None),
        patch.object(ledger_decide, "record_approved_action_ended", AsyncMock()),
        patch.object(asks, "logged_requests", read),
        patch.object(undelivered, "logged_requests", read),
        patch.object(second_try, "logged_requests", read),
        patch.object(ask_files, "logged_request", read_one),
        patch.object(ledger_decide, "logged_request", read_one),
    ):
        yield asked
