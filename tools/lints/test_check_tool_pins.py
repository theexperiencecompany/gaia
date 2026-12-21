"""The pin-skew guard must pass on the real tree and fail on drift.

The fixture-based tests point the module's path constants at tmp files via
monkeypatch (``PRE_COMMIT`` / ``CI_WORKFLOW``), then drive
``main()`` end to end: consistent pins return rc 0, and a pin deleted from
its invocation but still mentioned in a comment returns rc 1 naming the
tool. A mention in a comment is prose, not a pin — it can never satisfy the
guard.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_tool_pins
import pytest


def _git_repo(path: Path) -> Path:
    """Make a fixture tree a git repository, since the pin scan lists files through git."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    return path


def _run(capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    rc = check_tool_pins.main([])
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


def test_real_tree_is_consistent() -> None:
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        ["python3", "tools/lints/check_tool_pins.py"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


LINT_PYPROJECT = """\
[dependency-groups]
lint = ["ruff==0.14.13", "import-linter==2.6", "bandit==1.9.4"]
"""


@pytest.mark.parametrize(
    ("line", "flagged"),
    [
        ("          uvx --no-build ruff@0.14.13 check .", True),
        ("          uvx --no-build --from import-linter==2.6 lint-imports --no-cache", True),
        ('        entry: bash -c "uvx --no-build bandit@1.9.4 -r app"', True),
        ("          uv run --frozen --no-build --isolated --only-group lint ruff check .", False),
        ("          # uvx --no-build ruff@0.14.13 check .", False),
        ("          uvx --no-build some-other-tool@1.0.0", False),
    ],
)
def test_a_locked_tool_run_through_uvx_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, line: str, flagged: bool
) -> None:
    """Uvx names its own version, a second pin beside the lint group's: the drift #1063 was."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(LINT_PYPROJECT, encoding="utf-8")
    surface = tmp_path / "ci.yml"
    surface.write_text(f"jobs:\n  j:\n    steps:\n      - run: |\n{line}\n", encoding="utf-8")
    monkeypatch.setattr(check_tool_pins, "ROOT_PYPROJECT", pyproject)
    monkeypatch.setattr(check_tool_pins, "UVX_SURFACES", (surface,))
    assert bool(check_tool_pins._uvx_violations()) is flagged


@pytest.mark.parametrize(
    ("dependencies", "flagged"),
    [
        (['"fastapi>=0.115"', '"uvicorn==0.40.0"'], True),
        (['"fastapi~=0.139.0"'], True),
        (['"fastapi"'], True),
        (['"fastapi==0.139.0"', '"uvicorn[standard]==0.40.0"'], False),
        ([], False),
    ],
)
def test_an_inline_script_dependency_given_as_a_range_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dependencies: list[str], flagged: bool
) -> None:
    """A range resolves afresh per script env: the llm stub's fastapi>=0.115 got a 500-ing fastapi."""
    script = tmp_path / "server.py"
    block = ["# /// script", '# requires-python = ">=3.12"', "# dependencies = ["]
    block += [f"#     {dep}," for dep in dependencies]
    block += ["# ]", "# ///", "import fastapi", ""]
    script.write_text("\n".join(block), encoding="utf-8")
    monkeypatch.setattr(check_tool_pins, "INLINE_SCRIPTS", (script,))
    assert bool(check_tool_pins._inline_script_violations()) is flagged


def test_an_unclosed_inline_script_block_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "server.py"
    script.write_text('# /// script\n# dependencies = ["x==1"]\n', encoding="utf-8")
    monkeypatch.setattr(check_tool_pins, "INLINE_SCRIPTS", (script,))
    assert check_tool_pins._inline_script_violations()


HOOK_CONFIG = """\
repos:
  - repo: https://github.com/pre-commit/pre-commit-hooks
    rev: v5.0.0
    hooks:
      - id: check-yaml
  - repo: {repo}
    hooks:
      - id: the-hook
        entry: {entry}
        language: system
"""


@pytest.mark.parametrize("repo", ["local", '"local"', "'local'"])
@pytest.mark.parametrize(
    ("entry", "flagged"),
    [
        ("uv run --frozen --only-group lint ruff check", True),
        ('"uv run --frozen --only-group lint ruff check"', True),
        ('"mise exec -- uv run --frozen --only-group lint ruff check"', False),
        ("'mise run analytics:types'", False),
        ("bash -c 'cd apps/api && uv run lint-imports'", True),
        (">-\n          bash -c 'set -e; mise run api:types'", True),
        ("mise exec -- uv run --frozen --only-group lint ruff check", False),
        (">-\n          mise exec -- bash -c 'set -e; mise run api:types'", False),
        ("mise run analytics:types", False),
        ("../../.venv/bin/python scripts/check.py", False),
    ],
)
def test_a_local_hook_that_skips_mise_runs_the_callers_toolchain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: str, entry: str, flagged: bool
) -> None:
    """A hook inherits the committing shell's PATH; outside mise, uv 0.10.6 broke lint-imports."""
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text(HOOK_CONFIG.format(repo=repo, entry=entry), encoding="utf-8")
    monkeypatch.setattr(check_tool_pins, "HOOK_CONFIGS", (config,))
    violations = check_tool_pins._hook_toolchain_violations()
    assert [v.line for v in violations] == ([9] if flagged else [])


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("  '@biomejs/biome@2.6.2':\n    resolution: {}", True),
        (
            "  '@biomejs/biome@2.5.7':\n    resolution: {}",
            False,
        ),  # the lockfile resolved another release
        ('{"$schema": "https://biomejs.dev/schemas/2.6.2/schema.json"}', True),
        ('{"$schema": "https://biomejs.dev/schemas/2.5.7/schema.json"}', False),
    ],
)
def test_biome_pin_forms(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    text: str,
    ok: bool,
) -> None:
    """A lockfile resolving another release and a stale $schema both drift."""
    surface = tmp_path / "biome-surface.json"
    surface.write_text(text, encoding="utf-8")
    monkeypatch.setattr(check_tool_pins, "PNPM_LOCK", surface)
    monkeypatch.setattr(check_tool_pins, "BIOME_CONFIGS", ())
    rc, _out, err = _run(capsys)
    assert (rc == 0) is ok, err
    assert ("biome is not pinned to 2.6.2" in err) is not ok


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ('[tools]\nuv = "0.12.23"\n', True),
        ('[tools]\nuv = "latest"\n', False),
        ("COPY --from=ghcr.io/astral-sh/uv:0.12.23 /uv /uvx /bin/\n", True),
        ("COPY --from=ghcr.io/astral-sh/uv:0.11.0 /uv /uvx /bin/\n", False),
        ('inputs:\n  version:\n    default: "0.12.23"\n', True),
    ],
)
def test_uv_pin_forms(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    text: str,
    ok: bool,
) -> None:
    """A local uv on "latest" or another release drifts from the uv CI locks with."""
    surface = tmp_path / "uv-surface"
    surface.write_text(text, encoding="utf-8")
    monkeypatch.setattr(check_tool_pins, "ROOT_MISE", surface)
    monkeypatch.setattr(check_tool_pins, "SETUP_UV", surface)
    monkeypatch.setattr(check_tool_pins, "UV_DOCKERFILES", ())
    # mise.toml also carries ruff's pin, so only uv's verdict is this test's to judge.
    _rc, _out, err = _run(capsys)
    assert ("uv is not pinned to 0.12.23" in err) is not ok


@pytest.mark.parametrize(
    ("content", "ok"),
    [
        ("24.22.1\n", True),
        # A bare major is the shape that drifted: it resolves to whatever the
        # registry serves, so local and CI disagree with no commit to blame.
        ("24\n", False),
        ("v24.22.1\n", False),
        ("", False),
    ],
)
def test_node_version_file_must_be_exact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    content: str,
    ok: bool,
) -> None:
    """.node-version is the one declaration, so it must hold one exact version."""
    version_file = tmp_path / ".node-version"
    version_file.write_text(content, encoding="utf-8")
    monkeypatch.setattr(check_tool_pins, "NODE_VERSION_FILE", version_file)
    monkeypatch.setattr(check_tool_pins, "NODE_FILE_REFERENCE_SURFACES", ())
    monkeypatch.setattr(check_tool_pins, "NODE_MIRRORS", ())
    monkeypatch.setattr(check_tool_pins, "NODE_DOCKERFILES", ())
    monkeypatch.setattr(check_tool_pins, "NODE_LITERAL_SCAN", ())
    _rc, _out, err = _run(capsys)
    assert (".node-version is missing or is not a bare x.y.z version" in err) is not ok


def test_node_hardcoded_literal_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A second declaration anywhere in the scanned set is a failure."""
    version_file = tmp_path / ".node-version"
    version_file.write_text("24.22.1\n", encoding="utf-8")
    stray = tmp_path / "mise.toml"
    stray.write_text('[tools]\nnode = "22"\n', encoding="utf-8")
    monkeypatch.setattr(check_tool_pins, "NODE_VERSION_FILE", version_file)
    monkeypatch.setattr(check_tool_pins, "NODE_FILE_REFERENCE_SURFACES", ())
    monkeypatch.setattr(check_tool_pins, "NODE_MIRRORS", ())
    monkeypatch.setattr(check_tool_pins, "NODE_DOCKERFILES", ())
    monkeypatch.setattr(check_tool_pins, "NODE_LITERAL_SCAN", ("**/mise.toml",))
    monkeypatch.setattr(check_tool_pins, "REPO_ROOT", _git_repo(tmp_path))
    _rc, _out, err = _run(capsys)
    assert "hardcodes a node version" in err
    assert 'node = "22"' in err


def test_node_literal_in_a_gitignored_dir_is_not_scanned(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scratch clone under an ignored dir (.context/tmp) ships nothing, so it can't shadow the pin."""
    version_file = tmp_path / ".node-version"
    version_file.write_text("24.22.1\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text(".context/\n", encoding="utf-8")
    scratch = tmp_path / ".context" / "tmp" / "clone"
    scratch.mkdir(parents=True)
    (scratch / "mise.toml").write_text('[tools]\nnode = "22"\n', encoding="utf-8")
    monkeypatch.setattr(check_tool_pins, "NODE_VERSION_FILE", version_file)
    monkeypatch.setattr(check_tool_pins, "NODE_FILE_REFERENCE_SURFACES", ())
    monkeypatch.setattr(check_tool_pins, "NODE_MIRRORS", ())
    monkeypatch.setattr(check_tool_pins, "NODE_DOCKERFILES", ())
    monkeypatch.setattr(check_tool_pins, "NODE_LITERAL_SCAN", ("**/mise.toml",))
    monkeypatch.setattr(check_tool_pins, "REPO_ROOT", _git_repo(tmp_path))
    _rc, _out, err = _run(capsys)
    assert "hardcodes a node version" not in err


def test_node_dockerfile_arg_must_mirror_the_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Docker cannot read a file in FROM, so its one default must still match."""
    version_file = tmp_path / ".node-version"
    version_file.write_text("24.22.1\n", encoding="utf-8")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        "ARG NODE_VERSION=24.21.0\nFROM node:${NODE_VERSION}-alpine\n", encoding="utf-8"
    )
    monkeypatch.setattr(check_tool_pins, "NODE_VERSION_FILE", version_file)
    monkeypatch.setattr(check_tool_pins, "NODE_FILE_REFERENCE_SURFACES", ())
    monkeypatch.setattr(
        check_tool_pins,
        "NODE_MIRRORS",
        ((dockerfile, r"^ARG\s+NODE_VERSION=(\d+\.\d+\.\d+)\s*$"),),
    )
    monkeypatch.setattr(check_tool_pins, "NODE_DOCKERFILES", (dockerfile,))
    monkeypatch.setattr(check_tool_pins, "NODE_LITERAL_SCAN", ())
    _rc, _out, err = _run(capsys)
    assert "mirrors node 24.21.0, .node-version is 24.22.1" in err


def test_node_second_stage_hardcode_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A parameterised base stage must not excuse a hardcoded runner stage."""
    version_file = tmp_path / ".node-version"
    version_file.write_text("24.22.1\n", encoding="utf-8")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        "ARG NODE_VERSION=24.22.1\n"
        "FROM node:${NODE_VERSION}-alpine AS base\n"
        "FROM node:24-alpine AS runner\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(check_tool_pins, "NODE_VERSION_FILE", version_file)
    monkeypatch.setattr(check_tool_pins, "NODE_FILE_REFERENCE_SURFACES", ())
    monkeypatch.setattr(
        check_tool_pins,
        "NODE_MIRRORS",
        ((dockerfile, r"^ARG\s+NODE_VERSION=(\d+\.\d+\.\d+)\s*$"),),
    )
    monkeypatch.setattr(check_tool_pins, "NODE_DOCKERFILES", (dockerfile,))
    monkeypatch.setattr(check_tool_pins, "NODE_LITERAL_SCAN", ())
    _rc, _out, err = _run(capsys)
    assert "hardcodes a node version outside the mirror" in err


def test_node_reference_surface_must_read_the_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Restating the version in a workflow is the drift being designed out."""
    version_file = tmp_path / ".node-version"
    version_file.write_text("24.22.1\n", encoding="utf-8")
    surface = tmp_path / "action.yml"
    surface.write_text('node-version: "24.22.1"\n', encoding="utf-8")
    monkeypatch.setattr(check_tool_pins, "NODE_VERSION_FILE", version_file)
    monkeypatch.setattr(check_tool_pins, "NODE_FILE_REFERENCE_SURFACES", (surface,))
    monkeypatch.setattr(check_tool_pins, "NODE_MIRRORS", ())
    monkeypatch.setattr(check_tool_pins, "NODE_DOCKERFILES", ())
    monkeypatch.setattr(check_tool_pins, "NODE_LITERAL_SCAN", ())
    _rc, _out, err = _run(capsys)
    assert "does not read the node version from .node-version" in err


def test_eas_cli_must_match_mise(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """eas.json refuses a CLI that mise does not install, so the two must agree."""
    mise = tmp_path / "mise.toml"
    mise.write_text('[tools]\n"npm:eas-cli" = "25.3.0"\n', encoding="utf-8")
    eas = tmp_path / "eas.json"
    eas.write_text('{"cli": {"version": "16.28.0"}}', encoding="utf-8")
    monkeypatch.setattr(check_tool_pins, "ROOT_MISE", mise)
    monkeypatch.setattr(check_tool_pins, "EAS_JSON", eas)
    monkeypatch.setattr(check_tool_pins, "PYTHON_VERSION_FILE", tmp_path / "absent")
    monkeypatch.setattr(check_tool_pins, "PYTHON_MIRRORS", ())
    monkeypatch.setattr(check_tool_pins, "RUST_MIRRORS", ())
    monkeypatch.setattr(check_tool_pins, "RUNTIME_SCAN", ())
    _rc, _out, err = _run(capsys)
    assert "cli.version is '16.28.0', mise pins 25.3.0" in err


def test_python_mirror_must_match_declaration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Python is declared in .python-version; the images mirror it."""
    version_file = tmp_path / ".python-version"
    version_file.write_text("3.12.15\n", encoding="utf-8")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        "ARG PYTHON_VERSION=3.12.11\nFROM python:${PYTHON_VERSION}-slim\n", encoding="utf-8"
    )
    monkeypatch.setattr(check_tool_pins, "PYTHON_VERSION_FILE", version_file)
    monkeypatch.setattr(
        check_tool_pins,
        "PYTHON_MIRRORS",
        ((dockerfile, r"ARG\s+PYTHON_VERSION=(\d+\.\d+\.\d+)"),),
    )
    monkeypatch.setattr(check_tool_pins, "RUST_MIRRORS", ())
    monkeypatch.setattr(check_tool_pins, "RUNTIME_SCAN", ())
    _rc, _out, err = _run(capsys)
    assert "mirrors python 3.12.11, declared 3.12.15" in err


def test_rust_mirror_must_match_mise(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rust has no idiomatic file, so mise.toml declares it and the image mirrors it."""
    mise = tmp_path / "mise.toml"
    mise.write_text('[tools]\nrust = "1.99.1"\n', encoding="utf-8")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        "ARG RUST_VERSION=1.98.0\nFROM rust:${RUST_VERSION}-slim-bookworm\n", encoding="utf-8"
    )
    monkeypatch.setattr(check_tool_pins, "ROOT_MISE", mise)
    monkeypatch.setattr(check_tool_pins, "PYTHON_MIRRORS", ())
    monkeypatch.setattr(check_tool_pins, "PYTHON_VERSION_FILE", tmp_path / "absent")
    monkeypatch.setattr(
        check_tool_pins,
        "RUST_MIRRORS",
        ((dockerfile, r"ARG\s+RUST_VERSION=(\d+\.\d+\.\d+)"),),
    )
    monkeypatch.setattr(check_tool_pins, "RUNTIME_SCAN", ())
    _rc, _out, err = _run(capsys)
    assert "mirrors rust 1.98.0, declared 1.99.1" in err


def test_pnpm_mirror_must_match_package_manager(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Corepack reads packageManager, so a Dockerfile mirroring it must agree."""
    package_json = tmp_path / "package.json"
    package_json.write_text('{\n  "packageManager": "pnpm@10.17.1"\n}\n', encoding="utf-8")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("RUN corepack prepare pnpm@10.16.0 --activate\n", encoding="utf-8")
    monkeypatch.setattr(check_tool_pins, "ROOT_PACKAGE_JSON", package_json)
    monkeypatch.setattr(
        check_tool_pins,
        "_PNPM_MIRRORS",
        ((dockerfile, r"corepack prepare pnpm@(\d+\.\d+\.\d+)"),),
    )
    monkeypatch.setattr(check_tool_pins, "REPO_ROOT", _git_repo(tmp_path))
    _rc, _out, err = _run(capsys)
    assert "mirrors pnpm 10.16.0, package.json declares 10.17.1" in err


def test_every_dockerfile_preparing_pnpm_is_a_mirror() -> None:
    """apps/api/Dockerfile's artifact-validator stage ran corepack unguarded: a drifted pin passed."""
    root = Path(__file__).resolve().parents[2]
    tracked = subprocess.run(
        ["git", "ls-files", "*Dockerfile"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.split()
    preparing = {
        root / rel
        for rel in tracked
        if "corepack prepare pnpm@" in check_tool_pins._executable_text((root / rel).read_text())
    }
    assert preparing <= {path for path, _pattern in check_tool_pins._PNPM_MIRRORS}


def test_pnpm_action_setup_explicit_version_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An explicit `version:` overrides packageManager, so it is a second pin."""
    package_json = tmp_path / "package.json"
    package_json.write_text('{\n  "packageManager": "pnpm@10.17.1"\n}\n', encoding="utf-8")
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "release.yml").write_text(
        "      - uses: pnpm/action-setup@abc123 # v6.0.10\n"
        "        with:\n"
        "          version: 10.17.1\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(check_tool_pins, "ROOT_PACKAGE_JSON", package_json)
    monkeypatch.setattr(check_tool_pins, "_PNPM_MIRRORS", ())
    monkeypatch.setattr(check_tool_pins, "REPO_ROOT", _git_repo(tmp_path))
    _rc, _out, err = _run(capsys)
    assert "pnpm/action-setup pins version 10.17.1 explicitly" in err


@pytest.mark.parametrize(
    ("line", "flagged"),
    [
        ("      - uses: actions/checkout@v5", True),
        ("      - uses: actions/checkout@main", True),
        ("      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1", False),
        ("      - uses: ./.github/actions/setup-uv", False),
        ("    uses: ./.github/workflows/web-build.yml", False),
        ("        uses: docker://semgrep/semgrep@sha256:" + "b" * 64, False),
    ],
)
def test_an_action_is_pinned_by_commit_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, line: str, flagged: bool
) -> None:
    """A tag can move under us; react-doctor.yml shipped actions/checkout@v5 past this lint."""
    workflow = tmp_path / "w.yml"
    workflow.write_text(f"jobs:\n  j:\n    steps:\n{line}\n")
    monkeypatch.setattr(check_tool_pins, "ACTION_SURFACES", (workflow,))
    assert bool(check_tool_pins._unpinned_action_violations()) is flagged


@pytest.mark.parametrize(
    ("line", "flagged"),
    [
        ("    runs-on: ubuntu-latest", True),
        ("    runs-on: ${{ vars.CI_DISPATCH_RUNNER || 'ubuntu-latest' }}", True),
        ("          - os: macos-latest", True),
        ("          - os: windows-latest", True),
        ("            runner: ubuntu-22.04", True),
        ("    runs-on: ubuntu-26.04-arm", True),
        ("    runs-on: ubuntu-24.04", False),
        ("    runs-on: ubuntu-24.04-arm", False),
        ("    runs-on: macos-26", False),
        ("    runs-on: blacksmith-4vcpu-ubuntu-2404", False),
        ("    # ubuntu-latest moved to 26.04 under us", False),
    ],
)
def test_a_hosted_runner_label_names_the_declared_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, line: str, flagged: bool
) -> None:
    """Regression for merge-queue run 45079269367: ubuntu-latest rolled to 26.04 mid-run."""
    declaration = tmp_path / "runner.py"
    declaration.write_text('HOSTED_LINUX_IMAGE = "ubuntu-24.04"\n')
    workflow = tmp_path / "w.yml"
    workflow.write_text(f"jobs:\n  j:\n{line}\n")
    monkeypatch.setattr(check_tool_pins, "HOSTED_IMAGE_DECLARATION", declaration)
    monkeypatch.setattr(check_tool_pins, "RUNNER_LABEL_SURFACES", (workflow,))
    assert bool(check_tool_pins._runner_label_violations()) is flagged


def test_a_missing_hosted_image_declaration_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    declaration = tmp_path / "runner.py"
    declaration.write_text("DEFAULT_FALLBACK = '[\"ubuntu-latest\"]'\n")
    monkeypatch.setattr(check_tool_pins, "HOSTED_IMAGE_DECLARATION", declaration)
    monkeypatch.setattr(check_tool_pins, "RUNNER_LABEL_SURFACES", ())
    assert check_tool_pins._runner_label_violations()
