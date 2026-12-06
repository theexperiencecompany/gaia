"""The gaia-postgres tag reaches the prod stack the same way gaia-grafana's does."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

WORKFLOWS = Path(__file__).parent.parent.parent.parent / ".github/workflows"


def _load(name: str) -> dict[object, Any]:
    document: dict[object, Any] = yaml.safe_load((WORKFLOWS / name).read_text())
    return document


def _triggers(document: dict[object, Any]) -> dict[object, Any]:
    # PyYAML reads the bare key `on` as the boolean True.
    triggers: dict[object, Any] = document.get("on") or document[True]
    return triggers


def _step(document: dict[object, Any], name: str) -> dict[object, Any]:
    steps: list[dict[object, Any]] = document["jobs"]["deploy"]["steps"]
    return next(step for step in steps if step.get("name") == name)


def test_deploy_accepts_the_tag_from_both_entry_points() -> None:
    triggers = _triggers(_load("deploy-swarm-prod.yml"))
    for entry in ("workflow_dispatch", "workflow_call"):
        assert "postgres_image_tag" in triggers[entry]["inputs"], entry


def test_stack_render_pins_the_tag_the_prod_stack_reads() -> None:
    stack = _step(
        _load("deploy-swarm-prod.yml"),
        "${{ inputs.action == 'verify' && 'Render the stack (verify only)' || 'Deploy stack' }}",
    )
    assert stack["env"]["GAIA_POSTGRES_TAG"] == "${{ inputs.postgres_image_tag }}"


def test_a_postgres_tag_extends_the_convergence_gate_to_the_postgres_service() -> None:
    converge = _step(_load("deploy-swarm-prod.yml"), "Wait for convergence")
    assert converge["env"]["POSTGRES_IMAGE_TAG"] == "${{ inputs.postgres_image_tag }}"
    assert 'SERVICES="${SERVICES} postgres"' in converge["run"]


def test_postgres_has_no_alert_rules_verification() -> None:
    deploy_steps = _load("deploy-swarm-prod.yml")["jobs"]["deploy"]["steps"]
    verifying = [
        s
        for s in deploy_steps
        if "postgres" in str(s.get("if", "")) and "verify" in str(s.get("run", ""))
    ]
    assert verifying == []


def test_build_passes_the_postgres_tag_from_the_plan_to_the_deploy() -> None:
    jobs = _load("build.yml")["jobs"]
    plan = jobs["deployment-plan"]
    assert "docker-postgres" in plan["needs"]
    assert "needs.docker-postgres.result == 'success'" in plan["outputs"]["postgres_image_tag"]
    assert (
        jobs["trigger-deploy"]["with"]["postgres_image_tag"]
        == "${{ needs.deployment-plan.outputs.postgres_image_tag }}"
    )
