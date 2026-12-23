"""The stand-in for a workflow fire's ledger writes, shared by the worker suites that run a fire."""

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from unittest.mock import AsyncMock, patch

from app.db.repositories.workflow_executions import workflow_executions_repository


@dataclass(frozen=True)
class RunLedger:
    """The writes a fire makes to its own execution row besides opening and closing it."""

    skipped: AsyncMock
    run_path: AsyncMock
    delivery: AsyncMock


@contextmanager
def stubbed_run_ledger() -> Generator[RunLedger]:
    """Stand in for a fire's skip, run-path and delivery writes, which need Postgres."""
    # create=True: the regression lane runs these suites against a base without the writers.
    with (
        patch.object(
            workflow_executions_repository, "record_skipped", AsyncMock(), create=True
        ) as skipped,
        patch.object(
            workflow_executions_repository, "record_run_path", AsyncMock(), create=True
        ) as run_path,
        patch.object(
            workflow_executions_repository, "record_delivery", AsyncMock(), create=True
        ) as delivery,
    ):
        yield RunLedger(skipped=skipped, run_path=run_path, delivery=delivery)
