"""Tests for the one-click deploy template generator (scripts/ci/lib/deploy_templates.py)."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
_SPEC = importlib.util.spec_from_file_location(
    "deploy_templates", REPO_ROOT / "scripts" / "ci" / "lib" / "deploy_templates.py"
)
assert _SPEC is not None and _SPEC.loader is not None
dt = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dt)


def _load(text: str) -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(text)
    return loaded


@pytest.fixture
def compose() -> dict[str, Any]:
    return _load((REPO_ROOT / "packages/cli/selfhost/docker-compose.selfhost.yml").read_text())


@pytest.fixture
def secrets() -> list[str]:
    names: list[str] = dt._machine_secrets()
    return names


def _coolify(compose: dict[str, Any], secrets: list[str]) -> dict[str, Any]:
    return _load(dt.render_yaml(*dt.build_coolify(compose, secrets)))


def _render(compose: dict[str, Any], secrets: list[str]) -> dict[str, Any]:
    return _load(dt.render_yaml(*dt.build_render(compose, secrets)))


def _render_groups_of(render: dict[str, Any], service: str) -> list[list[dict[str, Any]]]:
    """Return the env vars of every Render env group a service links."""
    groups = {group["name"]: group["envVars"] for group in render["envVarGroups"]}
    entry = next(s for s in render["services"] if s["name"] == service)
    return [groups[var["fromGroup"]] for var in entry["envVars"] if "fromGroup" in var]


def test_every_cli_machine_secret_reaches_both_templates(
    compose: dict[str, Any], secrets: list[str]
) -> None:
    coolify_env = _coolify(compose, secrets)["services"]["gaia-backend"]["environment"]
    render_backend = [
        var
        for group in _render_groups_of(_render(compose, secrets), "gaia-backend")
        for var in group
    ]

    # Render's generated value is base64 of 256 random bits, so it serves a Fernet key as it is.
    fernet_keys = set(json.loads(dt.MACHINE_SECRETS.read_text())["fernetKeys"])
    assert {"GAIA_BOT_API_KEY", "INTERNAL_API_TOKEN", "CREDENTIAL_ENCRYPTION_KEY"} <= set(secrets)
    for name in secrets:
        generator = "SERVICE_REALBASE64_32_" if name in fernet_keys else "SERVICE_PASSWORD_64_"
        assert coolify_env[name].startswith("${" + generator)
        assert {"key": name, "generateValue": True} in render_backend


def test_the_web_server_holds_the_backends_own_rate_limit_token(
    compose: dict[str, Any], secrets: list[str]
) -> None:
    coolify = _coolify(compose, secrets)["services"]
    render = _render(compose, secrets)
    token = {"key": "INTERNAL_API_TOKEN", "generateValue": True}

    backend_token = coolify["gaia-backend"]["environment"]["INTERNAL_API_TOKEN"]
    assert f"INTERNAL_API_TOKEN={backend_token}" in coolify["gaia-web"]["environment"]
    web_groups = _render_groups_of(render, "gaia-web")
    assert web_groups == [[token]]
    assert web_groups[0] in _render_groups_of(render, "gaia-backend")


def test_a_secret_coolify_cannot_map_fails_the_generator(
    compose: dict[str, Any], secrets: list[str]
) -> None:
    with pytest.raises(SystemExit, match="NEW_SIGNING_SECRET"):
        dt.build_coolify(compose, [*secrets, "NEW_SIGNING_SECRET"])


def test_a_compose_service_no_platform_maps_fails_the_generator(
    compose: dict[str, Any], secrets: list[str]
) -> None:
    grown = copy.deepcopy(compose)
    grown["services"]["meilisearch"] = {
        "image": "getmeili/meilisearch:v1",
        "healthcheck": {"test": ["CMD", "true"]},
    }

    with pytest.raises(SystemExit, match="meilisearch"):
        dt.build_coolify(grown, secrets)
    with pytest.raises(SystemExit, match="meilisearch"):
        dt.build_render(grown, secrets)


def test_a_compose_key_coolify_does_not_carry_fails_the_generator(
    compose: dict[str, Any], secrets: list[str]
) -> None:
    grown = copy.deepcopy(compose)
    grown["services"]["redis"]["cap_add"] = ["SYS_RESOURCE"]

    with pytest.raises(SystemExit, match="cap_add"):
        dt.build_coolify(grown, secrets)


def test_a_compose_change_reaches_both_templates(
    compose: dict[str, Any], secrets: list[str]
) -> None:
    changed = copy.deepcopy(compose)
    changed["services"]["mongo"]["image"] = "mongo:9"
    changed["services"]["mongo"]["environment"]["MONGO_NEW_FLAG"] = "1"

    coolify_mongo = _coolify(changed, secrets)["services"]["mongo"]
    render_mongo = next(
        s for s in _render(changed, secrets)["services"] if s["name"] == "gaia-mongo"
    )

    assert coolify_mongo["image"] == "mongo:9"
    assert "MONGO_NEW_FLAG=1" in coolify_mongo["environment"]
    assert render_mongo["image"]["url"] == "docker.io/library/mongo:9"
    assert {"key": "MONGO_NEW_FLAG", "value": "1"} in render_mongo["envVars"]


def test_both_templates_run_the_migrations_before_the_api_and_worker(
    compose: dict[str, Any], secrets: list[str]
) -> None:
    coolify = _coolify(compose, secrets)["services"]
    render = {s["name"]: s for s in _render(compose, secrets)["services"]}
    migrate = " && ".join(
        " ".join(compose["services"][name]["command"]) for name in ("migrate", "gaia-migrate")
    )

    for app in ("gaia-backend", "arq-worker"):
        assert coolify[app]["depends_on"]["migrate"] == {
            "condition": "service_completed_successfully"
        }
    assert coolify["migrate"]["exclude_from_hc"] is True
    assert coolify["migrate"]["restart"] == "no"
    assert render["gaia-backend"]["preDeployCommand"] == migrate
    assert render["gaia-worker"]["preDeployCommand"] == migrate


def test_the_inline_caddyfile_holds_no_compose_interpolation(
    compose: dict[str, Any], secrets: list[str]
) -> None:
    content = _coolify(compose, secrets)["services"]["proxy"]["volumes"][0]["content"]

    assert "$" not in content
    assert ":80 {" in content
    assert "reverse_proxy gaia-backend:8000" in content


def test_the_inline_caddyfile_drops_the_share_domain_blocks(
    compose: dict[str, Any], secrets: list[str]
) -> None:
    """Coolify has no `gaia up --link-domain`: the blocks only ever bound *.gaia.invalid there."""
    content = _coolify(compose, secrets)["services"]["proxy"]["volumes"][0]["content"]

    assert ".invalid" not in content
    assert "--link-domain" not in content
    assert "/api/v1/usercontent/" not in content
    assert content.count("{") == content.count("}")
    assert "http://localhost, http://host.docker.internal {" in content


def test_a_share_domain_block_split_across_paragraphs_fails_loud() -> None:
    split = "{$GAIA_X_SITE_ADDRESS:http://x.gaia.invalid} {\n\trespond 404\n\n}\n"

    with pytest.raises(SystemExit, match="share-domain"):
        dt._without_share_domains(split)


@pytest.mark.parametrize(
    ("image", "full"),
    [
        ("mongo:8", "docker.io/library/mongo:8"),
        ("chromadb/chroma:1.5.1", "docker.io/chromadb/chroma:1.5.1"),
        ("ghcr.io/theexperiencecompany/gaia:latest", "ghcr.io/theexperiencecompany/gaia:latest"),
    ],
)
def test_render_images_name_their_registry(image: str, full: str) -> None:
    assert dt._docker_hub(image) == full


def test_coolify_runs_the_migration_once_before_the_api_and_the_worker(
    compose: dict[str, Any], secrets: list[str]
) -> None:
    services = _coolify(compose, secrets)["services"]

    migrate = services["gaia-migrate"]
    assert migrate["command"] == ["python", "-m", "scripts.migrate_conversations"]
    assert migrate["restart"] == "no" and migrate["exclude_from_hc"] is True
    assert "AGENT_SECRET" in migrate["environment"]
    for app in ("gaia-backend", "arq-worker"):
        assert services[app]["depends_on"]["gaia-migrate"] == {
            "condition": "service_completed_successfully"
        }


def test_render_runs_the_migration_before_each_backend_deploy(
    compose: dict[str, Any], secrets: list[str]
) -> None:
    services = {s["name"]: s for s in _render(compose, secrets)["services"]}

    assert services["gaia-backend"]["preDeployCommand"] == (
        "python -m scripts.post_deploy --apply && python -m scripts.migrate_conversations"
    )
    assert "gaia-migrate" not in services
