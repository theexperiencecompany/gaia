"""Ground truth must come from the deployment whose PostHog project the run writes to."""

from __future__ import annotations

import pytest
from scripts.analytics_ops.ground_truth import require_postgres_for
from scripts.analytics_ops.posthog_api import TargetName

LOCAL = "postgresql://postgres:postgres@localhost:5432/langgraph"
REMOTE = "postgresql://ro:pw@db.example.com:5432/gaia?sslmode=require"


@pytest.mark.parametrize(
    "url",
    [LOCAL, "postgresql://127.0.0.1:5432/gaia", "postgresql://postgres:pw@postgres:5432/gaia"],
)
def test_prod_writes_refuse_a_local_postgres(url: str) -> None:
    with pytest.raises(SystemExit, match="prod"):
        require_postgres_for(TargetName.PROD, url)


@pytest.mark.parametrize(
    "url", [REMOTE, "postgresql://ro:pw@localhost:5432,db.example.com:5432/gaia"]
)
def test_test_project_writes_refuse_a_remote_postgres(url: str) -> None:
    with pytest.raises(SystemExit, match="e2e"):
        require_postgres_for(TargetName.E2E, url)


@pytest.mark.parametrize(("target", "url"), [(TargetName.PROD, REMOTE), (TargetName.E2E, LOCAL)])
def test_a_matching_pair_passes(target: TargetName, url: str) -> None:
    require_postgres_for(target, url)
