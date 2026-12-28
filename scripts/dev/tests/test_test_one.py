"""`mise test:one` resolves each path from the directory it was run in, then runs pytest from apps/api."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "dev" / "test-one.sh"
API_DIR = REPO_ROOT / "apps" / "api"
PYTEST_PREFIX = [
    "run",
    "--frozen",
    "--group",
    "backend",
    "--group",
    "dev",
    "pytest",
    "-c",
    "pytest.ini",
    "-p",
    "no:xdist",
    "-q",
]


def run_test_one(
    caller_dir: Path, args: list[str], tmp_path_factory: pytest.TempPathFactory
) -> tuple[Path, list[str]]:
    """Run the script with a uv that records its cwd and argv; return both."""
    bin_dir = tmp_path_factory.mktemp("bin")
    log = bin_dir / "uv.log"
    uv = bin_dir / "uv"
    uv.write_text(f'#!/bin/sh\npwd > {log}\nfor a in "$@"; do echo "$a" >> {log}; done\n')
    uv.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "MISE_ORIGINAL_CWD": str(caller_dir),
    }
    subprocess.run(["bash", str(SCRIPT), *args], cwd=REPO_ROOT, env=env, check=True)
    cwd, *argv = log.read_text().splitlines()
    return Path(cwd), argv


@pytest.mark.parametrize(
    ("caller_dir", "arg", "resolved"),
    [
        (
            REPO_ROOT,
            "scripts/dev/tests/test_test_one.py",
            REPO_ROOT / "scripts/dev/tests/test_test_one.py",
        ),
        (REPO_ROOT, "apps/api/tests/conftest.py", API_DIR / "tests/conftest.py"),
        (API_DIR, "tests/conftest.py", API_DIR / "tests/conftest.py"),
        (API_DIR, "../../scripts/dev/tests", API_DIR / "../../scripts/dev/tests"),
    ],
    ids=["root-scripts", "root-api", "api-tests", "api-dotdot"],
)
def test_a_path_is_resolved_from_the_callers_directory(
    caller_dir: Path, arg: str, resolved: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    cwd, argv = run_test_one(caller_dir, [arg], tmp_path_factory)
    assert cwd == API_DIR
    assert argv == [*PYTEST_PREFIX, str(resolved)]


def test_a_node_id_keeps_its_test_name(tmp_path_factory: pytest.TempPathFactory) -> None:
    _, argv = run_test_one(REPO_ROOT, ["apps/api/tests/conftest.py::test_x"], tmp_path_factory)
    assert argv[-1] == f"{API_DIR / 'tests/conftest.py'}::test_x"


def test_flags_and_unresolvable_args_pass_through_unchanged(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    args = ["tests/conftest.py", "-k", "not slow", "/abs/missing.py"]
    _, argv = run_test_one(REPO_ROOT, args, tmp_path_factory)
    assert argv == [*PYTEST_PREFIX, *args]


def test_a_path_outside_apps_api_still_runs_under_its_pytest_config() -> None:
    """Regression: a scripts/ path moved pytest's rootdir off apps/api, so asyncio_mode=auto was lost."""
    # pytest scans every parent of a path outside its rootdir: under a shared /tmp that
    # hit another runner's unreadable lock file, so the probe lives in the checkout.
    probe_dir = Path(tempfile.mkdtemp(dir=SCRIPT.parent / "tests"))
    try:
        probe = probe_dir / "test_probe.py"
        # An unmarked async test is only run in apps/api/pytest.ini's asyncio_mode=auto.
        probe.write_text("async def test_runs_under_auto_mode() -> None:\n    assert True\n")
        env = {**os.environ, "MISE_ORIGINAL_CWD": str(REPO_ROOT)}
        done = subprocess.run(
            ["bash", str(SCRIPT), str(probe), "-p", "no:cacheprovider"],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        shutil.rmtree(probe_dir)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "1 passed" in done.stdout


def test_a_mise_shim_is_bypassed_for_the_real_uv(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Regression: the uv shim re-applied .env.worktree over test-services' endpoints (2026-12-03)."""
    root = tmp_path_factory.mktemp("tools")
    shims = root / "relocated-shims"
    shims.mkdir()
    real = root / "real-uv"
    log = root / "uv.log"
    real.write_text(f"#!/bin/sh\necho real > {log}\n")
    (root / "bin").mkdir()
    mise = root / "bin" / "mise"
    mise.write_text(f'#!/bin/sh\n[ "$1 $2" = "which uv" ] && echo {real} || echo shim > {log}\n')
    (shims / "uv").symlink_to(mise)
    for script in (real, mise):
        script.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{shims}{os.pathsep}{root / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "MISE_ORIGINAL_CWD": str(REPO_ROOT),
    }

    subprocess.run(["bash", str(SCRIPT), "-q"], cwd=REPO_ROOT, env=env, check=True)

    assert log.read_text().strip() == "real"


def test_a_db_migration_test_runs_with_its_conftest_and_extras() -> None:
    """Regression: tools/db-migration's conftest imports tests.offline_env and faker, which test:one could not see."""
    env = {
        name: value
        for name, value in os.environ.items()
        if name not in {"PYTHONPATH", "VIRTUAL_ENV"}
    }
    env["MISE_ORIGINAL_CWD"] = str(REPO_ROOT)
    done = subprocess.run(
        [
            "bash",
            str(SCRIPT),
            "tools/db-migration/tests/test_deploy_steps.py",
            "-k",
            "test_an_applied_step",
            "-p",
            "no:cacheprovider",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, (done.stdout + done.stderr)[-1500:]
    assert " passed" in done.stdout


def _uv_calls(args: list[str], tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    """Run the script with a uv that logs each call's argv on one line; return the lines."""
    bin_dir = tmp_path_factory.mktemp("bin")
    log = bin_dir / "uv.log"
    uv = bin_dir / "uv"
    uv.write_text(f'#!/bin/sh\necho "$*" >> {log}\n')
    uv.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "MISE_ORIGINAL_CWD": str(REPO_ROOT),
    }
    subprocess.run(["bash", str(SCRIPT), *args], cwd=REPO_ROOT, env=env, check=True)
    return log.read_text().splitlines()


def test_a_render_test_gets_the_chromium_shell_ci_installs_first(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """Regression: on a fresh Mac every render test failed with "Executable doesn't exist"."""
    calls = _uv_calls(["apps/api/tests/integration/render"], tmp_path_factory)
    browser = REPO_ROOT / "scripts/ci/browser.sh"
    assert (
        calls[0]
        == f"run --frozen --group backend --group dev bash {browser} install-playwright-chromium python"
    )
    assert calls[1].startswith("run --frozen --group backend --group dev pytest")
    assert len(calls) == 2


def test_other_tests_install_no_browser(tmp_path_factory: pytest.TempPathFactory) -> None:
    calls = _uv_calls(["apps/api/tests/conftest.py"], tmp_path_factory)
    assert len(calls) == 1
    assert calls[0].startswith("run --frozen --group backend --group dev pytest")


CONTRACT = "tests/contracts/postgres/test_x.py"
BROKER = "tests/integration/real/test_y.py"
EVERY_SERVICE = "all"


@pytest.mark.parametrize(
    ("caller", "args", "started"),
    [
        (".", [f"apps/api/{CONTRACT}", "-k", "a b"], "postgres,redis"),
        ("apps/api", [f"{CONTRACT}::test_a"], "postgres,redis"),
        ("apps/api", ["tests/contracts"], "postgres,redis"),
        # Not under the caller: pytest resolves it from apps/api.
        (".", [CONTRACT], "postgres,redis"),
        ("apps/api", [CONTRACT, BROKER], EVERY_SERVICE),
        ("apps/api/tests/integration", ["real"], EVERY_SERVICE),
        (".", [f"apps/api/tests/contracts/../integration/real/{Path(BROKER).name}"], EVERY_SERVICE),
        (".", ["-k", "outbound_queue"], EVERY_SERVICE),
        ("apps/api", ["--ignore", "tests/contracts"], EVERY_SERVICE),
        ("apps/api", ["--tb=short", CONTRACT], "postgres,redis"),
        ("apps/api", ["tests/contracts/test_link.py"], EVERY_SERVICE),
        (".", ["apps/api/tests/contracts/test_gone.py"], EVERY_SERVICE),
        (".", [], EVERY_SERVICE),
    ],
)
def test_rabbitmq_is_left_out_only_when_every_path_is_a_contract_test(
    tmp_path: Path, caller: str, args: list[str], started: str
) -> None:
    for name in ("scripts/ci", "scripts/dev"):
        (tmp_path / name).mkdir(parents=True)
    for test in (CONTRACT, BROKER):
        path = tmp_path / "apps/api" / test
        path.parent.mkdir(parents=True)
        path.write_text("")
    (tmp_path / "apps/api/tests/contracts/test_link.py").symlink_to(tmp_path / "apps/api" / BROKER)
    shutil.copy(SCRIPT.with_name("test-one-services.sh"), tmp_path / "scripts/dev")
    (tmp_path / "scripts/ci/test-services.sh").write_text(
        'echo "${GAIA_TEST_SERVICES_ONLY:-all}"; printf "%s\\n" "$@"\n'
    )
    kept = {k: v for k, v in os.environ.items() if k != "GAIA_TEST_SERVICES_ONLY"}
    done = subprocess.run(
        ["bash", str(tmp_path / "scripts/dev/test-one-services.sh"), *args],
        cwd=tmp_path,
        env={**kept, "MISE_ORIGINAL_CWD": str(tmp_path / caller)},
        capture_output=True,
        text=True,
        check=True,
    )
    services, *command = done.stdout.splitlines()
    assert services == started
    assert command[2:] == ["bash", str(tmp_path / "scripts/dev/test-one.sh"), *args]
