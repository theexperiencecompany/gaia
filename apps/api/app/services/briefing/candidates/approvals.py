"""Approvals waiting on the user as candidates, read from the approval ledger.

An approval a tracked todo parked on is that todo's, already a candidate. Several waiting on
the same action in one conversation are one candidate that says how many, never one item per copy.
"""

from collections.abc import Collection
from dataclasses import dataclass

from app.config.oauth_config import get_integration_by_id, get_integration_by_tool_slug
from app.config.settings import settings
from app.constants.briefing import GAIA_APP_NAME, GAIA_SOURCE, BriefAction
from app.constants.chat import CONVERSATION_PATH
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.models.brief_candidate_models import (
    BriefCandidate,
    CandidateOrigin,
    GaiaRef,
    GaiaRefKind,
)
from app.models.brief_item_models import ItemState
from app.models.hil_models import ApprovalLedgerDocument
from app.services.hil.describe import describe_action
from app.services.hil.tool_key import parse_hil_tool_key


def _ledger_app(row: ApprovalLedgerDocument) -> tuple[str, str]:
    """Name the app a ledger approval acts in, read off its tool; GAIA's own tools are GAIA's."""
    identity = parse_hil_tool_key(row.tool_key) if row.tool_key else None
    integration = (
        get_integration_by_id(identity.integration_id)
        if identity is not None
        else get_integration_by_tool_slug(row.tool_name)
    )
    if integration is None:
        return GAIA_SOURCE, GAIA_APP_NAME
    return integration.id, integration.name


@dataclass(frozen=True)
class _Pending:
    """One pending approval, as the ledger holds it."""

    approval_id: str
    conversation_id: str
    title: str


def _candidate(source: str, app: str, pending: _Pending) -> BriefCandidate:
    """Return the approval as a candidate that opens the conversation its card waits in."""
    return BriefCandidate(
        origin=CandidateOrigin.APPROVAL,
        source=source,
        app=app,
        seen_as=GaiaRef(kind=GaiaRefKind.APPROVAL, id=pending.approval_id),
        state=ItemState.YOU,
        title=pending.title,
        detail="waiting for your approval",
        action=BriefAction.APPROVE,
        url=settings.FRONTEND_URL
        + CONVERSATION_PATH.format(conversation_id=pending.conversation_id),
    )


def _grouped(source: str, app: str, rows: list[ApprovalLedgerDocument]) -> BriefCandidate:
    """Return copies of one action as one candidate named by the newest, so a new copy reads as new."""
    newest = max(rows, key=lambda row: row.created_at)
    pending = _Pending(
        newest.approval_id, newest.conversation_id, describe_action(newest.tool_name, app)
    )
    return _candidate(source, app, pending).model_copy(
        update={"detail": f"{len(rows)} of these wait for your approval"}
    )


async def approval_candidates(
    user_id: str, covered_todo_ids: Collection[str]
) -> list[BriefCandidate]:
    """Return the approvals still waiting on the user that no tracked todo already stands for."""
    by_action: dict[tuple[str, str, str, str], list[ApprovalLedgerDocument]] = {}
    for row in await approval_ledger_repository.list_pending_for_user(user_id):
        if row.owner_id and row.owner_id in covered_todo_ids:
            continue
        source, app = _ledger_app(row)
        key = (source, app, row.tool_name, row.conversation_id)
        by_action.setdefault(key, []).append(row)
    candidates: list[BriefCandidate] = []
    for (source, app, _, _), rows in by_action.items():
        if len(rows) > 1:
            candidates.append(_grouped(source, app, rows))
            continue
        [row] = rows
        title = row.summary.strip() or describe_action(row.tool_name, app)
        pending = _Pending(row.approval_id, row.conversation_id, title)
        candidates.append(_candidate(source, app, pending))
    return candidates
