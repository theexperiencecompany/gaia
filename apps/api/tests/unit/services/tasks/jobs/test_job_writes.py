"""What a fixed job says of a write an app refused."""

from __future__ import annotations

import pytest

from app.agents.tools.execute.dispatch import DispatchErrorKind
from app.services.tasks.jobs.shape import JobWriteFailedError

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("kind", "said"),
    [
        (DispatchErrorKind.INVALID_ARGS, f"SEND failed: {DispatchErrorKind.INVALID_ARGS.value}"),
        (None, "SEND failed: unknown"),
    ],
)
def test_a_refused_write_names_its_tool_and_why(kind: DispatchErrorKind | None, said: str) -> None:
    refused = JobWriteFailedError("SEND", kind)
    assert (str(refused), refused.kind) == (said, kind)
