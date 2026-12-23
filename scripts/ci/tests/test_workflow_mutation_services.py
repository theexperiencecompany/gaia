"""A mutation shard must run where its mapped tests can actually connect.

The contract tier is in the mutation test set, and its fixtures skip without
USE_REAL_SERVICES=1 and live Postgres/Redis — or, worse, error on connect if the
variable is set and the services are not there, and an erroring test kills
every mutant it touches. So `mutation.py plan` marks each shard `services` or
`unit`, and every services-only step is conditioned on that marker. These tests
pin each part, because any one of them alone either leaves a shard without the
services its tests need or starts services a shard has no use for.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from doc_shape import mapping, sequence
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"

SERVICES_POOL = "env.SHARD_POOL == 'services'"
UNIT_POOL = "env.SHARD_POOL != 'services'"


@pytest.fixture(scope="module")
def workflow() -> dict[str, Any]:
    return mapping(yaml.safe_load(CI_YML.read_text()))


@pytest.fixture(scope="module")
def shard(workflow: dict[str, Any]) -> dict[str, Any]:
    return mapping(workflow["jobs"]["test-mutation"])


@pytest.fixture(scope="module")
def shard_steps(shard: dict[str, Any]) -> list[dict[str, Any]]:
    return sequence(shard["steps"])


def _step(steps: list[dict[str, Any]], key: str, value: str) -> dict[str, Any]:
    for step in steps:
        if value in str(step.get(key, "")):
            return step
    raise AssertionError(f"no step whose {key} contains {value!r}")


def test_only_a_services_shard_starts_the_services(shard_steps: list[dict[str, Any]]) -> None:
    composite = _step(shard_steps, "uses", "./.github/actions/setup-python-test-env")

    assert composite.get("if") == SERVICES_POOL, (
        "unconditional, every unit shard would bring up Postgres and Redis it "
        "never connects to and hold a test-services lane for the whole run"
    )


def test_a_services_shard_skips_node_and_the_embedding_models(
    shard_steps: list[dict[str, Any]],
) -> None:
    # A shard runs only the unit and contract tiers (mutation_matrix.with_unit_mirror
    # drops the rest when either is present), and neither tier reads node_modules or
    # loads the local models: the composite's defaults cost ~60 s per shard for nothing.
    composite = _step(shard_steps, "uses", "./.github/actions/setup-python-test-env")

    assert not [step for step in shard_steps if "setup-node-pnpm" in str(step.get("uses"))]
    assert composite.get("with", {}).get("models", "false") == "false"


def test_a_unit_shard_still_gets_a_python_environment(
    shard_steps: list[dict[str, Any]],
) -> None:
    # It skips the services composite, so it installs the way the lint lanes
    # do — and it must still install SOMETHING: mutmut and pytest come from
    # the project venv.
    setup_uv = _step(shard_steps, "uses", "./.github/actions/setup-uv")
    sync = _step(shard_steps, "run", "uv sync")

    assert setup_uv.get("if") == UNIT_POOL
    assert sync.get("if") == UNIT_POOL


def test_only_a_services_shard_hands_the_namespace_back(
    shard_steps: list[dict[str, Any]],
) -> None:
    # A unit shard that releases services it never started has nothing to hand back.
    step = _step(shard_steps, "run", "test-services.sh down")
    assert step.get("if") == f"always() && {SERVICES_POOL}", (
        f"test-services.sh down runs on {step.get('if')!r}; it belongs to the services pool only"
    )
