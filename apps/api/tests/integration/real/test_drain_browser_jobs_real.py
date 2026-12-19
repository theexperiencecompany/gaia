"""The browser job drain closes every pending browser_task approval on the real ledger and log."""

from collections.abc import AsyncIterator

import pytest
from scripts.drain_browser_jobs import BROWSER_TASK_TOOL, migrate
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.repositories.approval_ledger import approval_ledger_repository, new_approval_id
from app.models.hil_models import ApprovalProposal
from shared.py.approvals import ApprovalOutcome
from tests.helpers import drop_postgres_user, ensure_postgres_conversation, ensure_postgres_user

pytestmark = [pytest.mark.integration, pytest.mark.service, pytest.mark.usefixtures("arq_pool")]

USER_ID = "65f1a2b3c4d5e6f708192a3c"
CONVERSATION_ID = "conv-drain-browser"


@pytest.fixture
async def owner(pg_engine: AsyncEngine) -> AsyncIterator[str]:
    """Yield the approvals' owner; dropping its users row takes its ledger rows with it."""
    await drop_postgres_user(pg_engine, USER_ID)
    await ensure_postgres_user(pg_engine, USER_ID)
    await ensure_postgres_conversation(pg_engine, CONVERSATION_ID, USER_ID)
    yield USER_ID
    await drop_postgres_user(pg_engine, USER_ID)


async def _register(tool_name: str, fingerprint: str) -> str:
    return await approval_ledger_repository.register(
        ApprovalProposal(
            conversation_id=CONVERSATION_ID,
            user_id=USER_ID,
            fingerprint=fingerprint,
            tool_name=tool_name,
            summary="Start a browser task",
            owner_agent="executor",
            task_id="t1",
        ),
        new_approval_id(),
    )


@pytest.mark.regression
async def test_a_browser_task_approval_the_log_never_asked_is_withdrawn_on_the_ledger(
    owner: str,
) -> None:
    # Prod held two from todo runs of 2026-11, before approvals were logged; the 2026-12-06 deploy failed on them.
    approval_id = await _register(BROWSER_TASK_TOOL, "fp-browser")

    report = await migrate(apply=True)

    row = await approval_ledger_repository.get_by_approval_id(approval_id)
    assert row is not None
    assert row.outcome is ApprovalOutcome.WITHDRAWN
    assert report.withdrawn_approvals == 1


async def test_only_undecided_browser_task_approvals_are_touched(owner: str) -> None:
    decided = await _register(BROWSER_TASK_TOOL, "fp-decided")
    assert await approval_ledger_repository.settle(decided, ApprovalOutcome.APPROVED)
    other_tool = await _register("GMAIL_SEND_EMAIL", "fp-email")

    report = await migrate(apply=True)

    assert report.approvals == {}
    decided_row = await approval_ledger_repository.get_by_approval_id(decided)
    other_row = await approval_ledger_repository.get_by_approval_id(other_tool)
    assert decided_row is not None and decided_row.outcome is ApprovalOutcome.APPROVED
    assert other_row is not None and other_row.outcome is None
