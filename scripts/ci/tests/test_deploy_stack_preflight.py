"""deploy.sh stack: a rendered image missing from the registry stops the rollout.

``docker`` is a fake on PATH: ``stack config`` renders a fixed stack,
``manifest inspect`` succeeds for the refs in a file, and ``stack deploy`` is
recorded. A missing ``gaia-fortress`` tag used to surface only as a
half-rolled stack, after the services that did pull had already been replaced.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

SCRIPT = Path(__file__).parent.parent / "deploy.sh"
NS = "ghcr.io/theexperiencecompany"

DOCKER_STUB = """\
#!/usr/bin/env bash
case "$*" in
  *"stack config"*) cat "$STATE/rendered.yml" ;;
  "manifest inspect "*) grep -qxF "$3" "$STATE/registry" ;;
  *"stack deploy"*) echo "$*" >> "$STATE/deploys"; echo "${GAIA_BROWSER_IMAGE_TAG:-}" > "$STATE/browser" ;;
  *"service inspect"*) [ -f "$STATE/running" ] && cat "$STATE/running" ;;
  *) echo "unexpected docker call: $*" >&2; exit 1 ;;
esac
"""

# Applies the caller's own --jq to the compare answer the test wrote.
GH_STUB = """\
#!/usr/bin/env bash
[ -f "$STATE/compare.json" ] || exit 1
echo "$2" > "$STATE/compared"
jq -r "$4" "$STATE/compare.json"
"""

RENDERED = f"""\
services:
  gaia-backend:
    image: {NS}/gaia:2612.02.abc
  voice-agent-worker:
    image: {NS}/gaia:2612.02.abc
  browser-host-fallback:
    image: {NS}/gaia-fortress:2612.02.abc
  redis:
    image: redis:8@sha256:ccc
"""


def _yq_dir() -> str:
    """Directory of a runnable yq: PATH's, else a mise install (its shim needs a repo config)."""
    candidates = [
        shutil.which("yq"),
        *map(str, (Path.home() / ".local/share/mise/installs/yq").glob("*/yq")),
    ]
    for candidate in candidates:
        if (
            candidate
            and subprocess.run(
                [candidate, "--version"], capture_output=True, check=False
            ).returncode
            == 0
        ):
            return str(Path(candidate).parent)
    pytest.skip("no runnable yq on this machine; the deploy runner has one")


def _deploy(
    tmp_path: Path, registry: list[str], *, new_tag: str = ""
) -> tuple[subprocess.CompletedProcess[str], Path]:
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    (state / "rendered.yml").write_text(RENDERED)
    (state / "registry").write_text("".join(f"{ref}\n" for ref in registry))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(DOCKER_STUB)
    docker.chmod(0o755)
    gh = bin_dir / "gh"
    gh.write_text(GH_STUB)
    gh.chmod(0o755)
    obs = tmp_path / ".infra/docker/observability"
    obs.mkdir(parents=True)
    for name in (
        "prometheus.yml",
        "loki-config.yaml",
        "promtail-config.yaml",
        "blackbox.yml",
        "rabbitmq-enabled-plugins",
    ):
        (obs / name).write_text("x\n")
    (tmp_path / ".infra/docker/docker-compose.prod.yml").write_text("services: {}\n")
    result = subprocess.run(
        ["bash", str(SCRIPT), "stack"],
        env={
            "PATH": f"{bin_dir}:{_yq_dir()}:{os.environ['PATH']}",
            "STATE": str(state),
            "GAIA_IMAGE_TAG": new_tag,
            "GITHUB_REPOSITORY": "org/gaia",
        },
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return result, state / "deploys"


def test_a_missing_image_stops_the_rollout_and_is_named(tmp_path: Path) -> None:
    result, deploys = _deploy(tmp_path, [f"{NS}/gaia:2612.02.abc"])
    assert result.returncode != 0
    assert f"{NS}/gaia-fortress:2612.02.abc" in result.stdout + result.stderr
    assert not deploys.exists()


def test_every_missing_image_is_named_in_one_failure(tmp_path: Path) -> None:
    result, deploys = _deploy(tmp_path, [])
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert f"{NS}/gaia:2612.02.abc" in output
    assert f"{NS}/gaia-fortress:2612.02.abc" in output
    assert "redis" not in output
    assert not deploys.exists()


def test_a_stack_whose_images_all_exist_is_deployed(tmp_path: Path) -> None:
    result, deploys = _deploy(
        tmp_path, [f"{NS}/gaia:2612.02.abc", f"{NS}/gaia-fortress:2612.02.abc"]
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(deploys.read_text().splitlines()) == 1


@pytest.mark.regression
def test_a_service_dropped_from_the_stack_file_is_pruned(tmp_path: Path) -> None:
    """Regression: arq_worker and embedding-sidecar kept running after the stack file dropped them."""
    result, deploys = _deploy(
        tmp_path, [f"{NS}/gaia:2612.02.abc", f"{NS}/gaia-fortress:2612.02.abc"]
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "--prune" in deploys.read_text().split()


RUNNING, NEW = "2612.27.aaaaaaa", "2612.28.bbbbbbb"


def _browser_tag(
    tmp_path: Path,
    changed: list[str],
    *,
    status: str = "ahead",
    running: tuple[str, str] = (RUNNING, RUNNING),
    kept_images: bool = True,
) -> str:
    """Deploy NEW over hosts on the running tags, with changed between the two; return the hosts' tag."""
    state = tmp_path / "state"
    state.mkdir()
    primary, fallback = running
    (state / "running").write_text(
        f"{NS}/gaia:{primary}@sha256:aa\n{NS}/gaia-fortress:{fallback}@sha256:bb\n"
    )
    files = [{"filename": name} for name in changed]
    (state / "compare.json").write_text(json.dumps({"status": status, "files": files}))
    registry = [f"{NS}/gaia:2612.02.abc", f"{NS}/gaia-fortress:2612.02.abc"]
    if kept_images:
        registry.append(f"{NS}/gaia-fortress:{RUNNING}")
    result, _ = _deploy(tmp_path, registry, new_tag=NEW)
    assert result.returncode == 0, result.stdout + result.stderr
    return (state / "browser").read_text().strip()


@pytest.mark.regression
def test_a_deploy_that_leaves_the_browser_alone_keeps_its_hosts_running(tmp_path: Path) -> None:
    """Every backend deploy replaced the hosts, closing the browser a user was in the middle of."""
    changed = ["apps/api/app/services/chat.py", "apps/api/app/browser_hosting.md", "x/uv.lock"]
    assert _browser_tag(tmp_path, changed) == RUNNING
    assert (tmp_path / "state/compared").read_text().strip() == (
        "repos/org/gaia/compare/aaaaaaa...bbbbbbb"
    )


@pytest.mark.parametrize(
    "changed", ["apps/api/app/browser_host/host.py", "uv.lock", "libs/shared/py/logging.py"]
)
def test_a_change_to_what_the_hosts_run_on_replaces_them(tmp_path: Path, changed: str) -> None:
    assert _browser_tag(tmp_path, ["README.md", changed]) == NEW


def test_a_deploy_of_an_older_build_takes_the_hosts_back_with_it(tmp_path: Path) -> None:
    """The comparison lists no files then, which must not read as nothing changed."""
    assert _browser_tag(tmp_path, [], status="behind") == NEW


def test_a_change_too_large_to_list_in_full_replaces_the_hosts(tmp_path: Path) -> None:
    assert _browser_tag(tmp_path, [f"docs/{n}.md" for n in range(300)]) == NEW


@pytest.mark.parametrize("running", [(RUNNING, "2612.26.ccccccc"), ("latest", "latest")])
def test_hosts_on_unlike_or_unreadable_tags_are_replaced(
    tmp_path: Path, running: tuple[str, str]
) -> None:
    assert _browser_tag(tmp_path, [], running=running) == NEW


def test_hosts_whose_image_is_gone_are_replaced(tmp_path: Path) -> None:
    """A host that restarted could not pull it."""
    assert _browser_tag(tmp_path, [], kept_images=False) == NEW


def test_a_comparison_that_fails_replaces_the_hosts(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    (state / "running").write_text(f"{NS}/gaia:{RUNNING}\n{NS}/gaia-fortress:{RUNNING}\n")
    registry = [f"{NS}/gaia:2612.02.abc", f"{NS}/gaia-fortress:2612.02.abc"]
    result, _ = _deploy(tmp_path, registry, new_tag=NEW)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (state / "browser").read_text().strip() == NEW
