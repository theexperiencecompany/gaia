"""Approvals waiting on the user as candidates, read from the approval ledger.

An approval a tracked todo parked on is that todo's, already a candidate. Several waiting on
the same action in one conversation are one candidate that says how many, never one item per copy.
"""

import asyncio
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from app.config.oauth_config import get_integration_by_tool_slug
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
from app.services.hil.tool_key import ConnectorCommand, parse_hil_tool_key
from app.services.integrations.integration_resolver import (
    IntegrationResolver,
    ResolvedIntegration,
)


def _scoped_integration_id(row: ApprovalLedgerDocument) -> str | None:
    """Return the integration a ledger approval's scoped tool key names; None for a bare tool."""
    identity = parse_hil_tool_key(row.tool_key) if row.tool_key else None
    if identity is None:
        return None
    return (
        identity.connector_id if isinstance(identity, ConnectorCommand) else identity.integration_id
    )


def _ledger_app(
    row: ApprovalLedgerDocument, resolved: Mapping[str, ResolvedIntegration | None]
) -> tuple[str, str]:
    """Name the app a ledger approval acts in, read off its tool; GAIA's own tools are GAIA's."""
    integration_id = _scoped_integration_id(row)
    if integration_id is None:
        platform = get_integration_by_tool_slug(row.tool_name)
        return (platform.id, platform.name) if platform else (GAIA_SOURCE, GAIA_APP_NAME)
    integration = resolved[integration_id]
    if integration is None:
        return GAIA_SOURCE, GAIA_APP_NAME
    return integration.integration_id, integration.name


async def _resolve_apps(
    rows: Sequence[ApprovalLedgerDocument],
) -> dict[str, ResolvedIntegration | None]:
    """Resolve each distinct integration the rows name once, however many approvals name it."""
    ids = sorted({i for row in rows if (i := _scoped_integration_id(row)) is not None})
    resolved = await asyncio.gather(*(IntegrationResolver.resolve(i) for i in ids))
    return dict(zip(ids, resolved, strict=True))  # pragma: no mutate — gather returns one per id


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
    rows = [
        row
        for row in await approval_ledger_repository.list_pending_for_user(user_id)
        if not (row.owner_id and row.owner_id in covered_todo_ids)
    ]
    resolved = await _resolve_apps(rows)
    by_action: dict[tuple[str, str, str, str], list[ApprovalLedgerDocument]] = {}
    for row in rows:
        source, app = _ledger_app(row, resolved)
        key = (source, app, row.tool_name, row.conversation_id)
        by_action.setdefault(key, []).append(row)
    candidates: list[BriefCandidate] = []
    for (source, app, _, _), grouped in by_action.items():
        if len(grouped) > 1:
            candidates.append(_grouped(source, app, grouped))
            continue
        [row] = grouped
        title = row.summary.strip() or describe_action(row.tool_name, app)
        pending = _Pending(row.approval_id, row.conversation_id, title)
        candidates.append(_candidate(source, app, pending))
    return candidates
