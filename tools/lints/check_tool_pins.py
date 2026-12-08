#!/usr/bin/env python3
"""Tool-version skew guard: every surface that runs a linter runs the SAME pin.

The whole point of pinning is that "passed locally" means "passes CI". This
check fails when the versions drift apart across the surfaces in SURFACES:
every prek config (whose local hooks must enter mise), ci.yml, the CI checks' nx targets
(tools/ci/project.json), the root package.json quality scripts, the
api mise tasks and taskipy scripts, the ignore-staleness guard's own ruff
invocation, uv.lock, for biome pnpm-lock.yaml plus every biome.json schema, and
for uv itself mise.toml, the setup-uv action and the app Dockerfiles.

Node is the exception to the EXPECTED table, because it is derived rather than
repeated: ``.node-version`` is the single declaration, mise reads it (via
``idiomatic_version_file_enable_tools``), actions/setup-node reads it (via
``node-version-file``). The only
permitted mirror is one ``ARG NODE_VERSION`` default per Dockerfile, since
Docker cannot read a file in a FROM line. Any other hardcoded node version in
the scanned surfaces is a failure.

Single source of truth is the EXPECTED table below; bump it in the same commit
that bumps any invocation, or this fails and tells you which side drifted.

Usage::

    uv run --frozen --no-build --isolated --only-group harness python3 tools/lints/check_tool_pins.py

Needs PyYAML, which the harness dependency group provides.
"""

from __future__ import annotations

import fnmatch
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib

from _common import Violation, report_rule
import yaml

RULE = "tool-pins"
WHY = (
    "local hooks and CI must run the same tool versions \u2014 version skew makes "
    "'passed locally' and 'passed CI' different statements"
)
DOC = "tools/lints/README.md#tool-pins"

_HERE = Path(__file__).resolve().parent
REPO_ROOT = _HERE.parents[1]

ROOT_PACKAGE_JSON = REPO_ROOT / "package.json"
ROOT_MISE = REPO_ROOT / "mise.toml"
PNPM_LOCK = REPO_ROOT / "pnpm-lock.yaml"
SETUP_UV = REPO_ROOT / ".github/actions/setup-uv/action.yml"
ACTION_SURFACES = (
    *sorted((REPO_ROOT / ".github/workflows").glob("*.y*ml")),
    *sorted((REPO_ROOT / ".github/actions").glob("*/action.y*ml")),
)
# A remote action or reusable workflow pinned by a full commit SHA; a local one
# (./…) and a digest-pinned docker:// image need no pin of their own.
_USES = re.compile(r"^\s*(?:-\s+)?uses:\s*(\S+)")
_PINNED_USES = re.compile(r"^(?:\./|docker://\S+@sha256:[0-9a-f]{64}$|[^@\s]+@[0-9a-f]{40}$)")
# Node is derived, not repeated: .node-version is the single declaration and
# every consumer reads it. These are the surfaces that must reference the file
# rather than restate the version.
NODE_VERSION_FILE = REPO_ROOT / ".node-version"
NODE_FILE_REFERENCE_SURFACES = (REPO_ROOT / ".github/actions/setup-node-pnpm/action.yml",)
# Docker cannot read a file in a FROM line, so each Dockerfile carries a single
# mirrored literal, and the guard ties each one back to .node-version so a stale
# mirror fails CI instead of shipping.
NODE_MIRRORS = (
    (REPO_ROOT / "infra/docker/ci-base.Dockerfile", r"^ARG\s+NODE_VERSION=(\d+\.\d+\.\d+)\s*$"),
    (REPO_ROOT / "apps/web/Dockerfile", r"^ARG\s+NODE_VERSION=(\d+\.\d+\.\d+)\s*$"),
    (REPO_ROOT / "apps/bots/Dockerfile", r"^ARG\s+NODE_VERSION=(\d+\.\d+\.\d+)\s*$"),
    (REPO_ROOT / "apps/api/Dockerfile", r"^ARG\s+NODE_VERSION=(\d+\.\d+\.\d+)\s*$"),
)
# Every Dockerfile that must take its tag from the ARG rather than restating it.
NODE_DOCKERFILES = (
    REPO_ROOT / "infra/docker/ci-base.Dockerfile",
    REPO_ROOT / "apps/web/Dockerfile",
    REPO_ROOT / "apps/bots/Dockerfile",
    REPO_ROOT / "apps/api/Dockerfile",
)
# Bounded set of files that could reintroduce a hardcoded node version.
NODE_LITERAL_SCAN = (
    "mise.toml",
    "apps/*/mise.toml",
    "docs/mise.toml",
    ".github/workflows/*.yml",
    ".github/actions/*/action.yml",
    "**/Dockerfile",
    "**/*.Dockerfile",
)
_NODE_SKIP = ("node_modules", ".venv", ".git", ".nx", ".next", "dist")
UV_DOCKERFILES = (
    REPO_ROOT / "apps/api/Dockerfile",
    REPO_ROOT / "apps/voice-agent/Dockerfile",
)
BIOME_CONFIGS = (
    REPO_ROOT / "biome.json",
    REPO_ROOT / "apps/desktop/biome.json",
    REPO_ROOT / "apps/mobile/biome.json",
)

#: tool -> exact version every surface must agree on.
EXPECTED = {
    "biome": "2.6.2",
    "uv": "0.12.23",
}

# Where each expectation must literally appear. Values are the module
# constants naming the surface files (a Path, or a tuple of Paths), resolved
# at call time (not import time) so the guard always reads the constants it
# reports against — and so the tests can monkeypatch them onto fixture files.
SURFACES = {
    # package.json keeps syncpack's caret policy; the version pnpm-lock.yaml
    # resolved is the pin, and every biome.json $schema must name that release.
    "biome": ("PNPM_LOCK", "BIOME_CONFIGS"),
    # uv writes and reads uv.lock, so a local uv other than CI's re-resolves it differently.
    "uv": ("ROOT_MISE", "SETUP_UV", "UV_DOCKERFILES"),
}


def _surface_files(tool: str) -> list[Path]:
    """Return the surfaces a tool's pin must appear on, from the current constants."""
    out: list[Path] = []
    for name in SURFACES[tool]:
        value = globals()[name]
        out.extend(value if isinstance(value, tuple) else (value,))
    return out


def _pin_forms(tool: str, version: str) -> list[re.Pattern[str]]:
    """Every literal shape a pin of ``tool@version`` takes on some surface."""
    t, v = re.escape(tool), re.escape(version)
    forms = [
        rf'name = "{t}"\nversion = "{v}"',  # uv.lock [[package]] block
    ]
    if tool == "uv":
        forms.append(rf'^uv = "{v}"')  # mise.toml [tools]
        forms.append(rf'^\s*default: "{v}"')  # the setup-uv action's version input
        forms.append(rf"astral-sh/uv:{v}\b")  # Dockerfile COPY --from
    if tool == "biome":
        forms.append(rf"'@biomejs/biome@{v}':")  # pnpm-lock.yaml resolution
        forms.append(rf"biomejs\.dev/schemas/{v}/schema\.json")  # biome.json $schema
    return [re.compile(form, re.MULTILINE) for form in forms]


def _executable_text(text: str) -> str:
    """Return the file text with comments removed — prose cannot pin a tool.

    Full-line comments are dropped, and each remaining line is cut at its
    first ``#`` (a trailing comment). What is left is only executable/config
    context: the literal lines a pin must be part of. A mention that lives in
    a comment — full-line or trailing — is not a pin and must never satisfy
    the guard.
    """
    lines = [
        line.split("#", 1)[0] for line in text.splitlines() if not line.lstrip().startswith("#")
    ]
    return "\n".join(lines)


def _missing(tool: str, version: str) -> list[Path]:
    """Surfaces missing an explicit pin of tool@version / tool==version."""
    forms = _pin_forms(tool, version)
    out: list[Path] = []
    for surface in _surface_files(tool):
        text = _executable_text(surface.read_text(encoding="utf-8"))
        if not any(form.search(text) for form in forms):
            out.append(surface)
    return out


# ── Node: one declaration, everything else derives from it ───────────────────
# The node version used to be restated on nine surfaces across four commits and
# they drifted. It is now declared once in .node-version, which mise reads
# (via idiomatic_version_file_enable_tools), actions/setup-node reads (via
# node-version-file). These checks turn a
# second declaration into a build failure instead of a bad afternoon later.
_NODE_FILE_FORM = re.compile(r"^\d+\.\d+\.\d+$")
_NODE_FILE_REF = re.compile(r"""node-version-file:\s*['"]?\.node-version""")
_NODE_MISE_SETTING = re.compile(r'idiomatic_version_file_enable_tools\s*=\s*\[[^\]]*"node"')
_NODE_ARG_USED = re.compile(r"^FROM\s+node:\$\{NODE_VERSION\}", re.MULTILINE)
# Any of these on an executable line is a second declaration of the version.
# `ARG NODE_VERSION=1.2.3` matches none of them: it is the one allowed mirror.
_NODE_LITERALS = (
    re.compile(r'\bnode\s*=\s*"\d+(?:\.\d+)*"'),  # mise [tools]
    re.compile(r'\bnode-version:\s*"?\d+(?:\.\d+)*"?'),  # setup-node literal
    re.compile(r"\bnode:\d+(?:\.\d+)*"),  # image tag
)


def _node_version() -> str | None:
    """Return the declared node version, or None when .node-version is absent."""
    if not NODE_VERSION_FILE.is_file():
        return None
    text = NODE_VERSION_FILE.read_text(encoding="utf-8").strip()
    return text if _NODE_FILE_FORM.match(text) else None


# ── pnpm: package.json#packageManager is the declaration ─────────────────────
# corepack already treats that field as the source of truth, so the rest are
# mirrors. Four of them cannot derive (the Dockerfiles run `corepack prepare`
# before package.json is in the image, and ci-base has no repo at all), so the
# guard ties them back the same way it does for node.
_PNPM_PACKAGE_MANAGER = re.compile(r'"packageManager"\s*:\s*"pnpm@(\d+\.\d+\.\d+)"')
_PNPM_MIRRORS = (
    (
        REPO_ROOT / "infra/docker/ci-base.Dockerfile",
        r"corepack prepare pnpm@(\d+\.\d+\.\d+)",
    ),
    (REPO_ROOT / "apps/web/Dockerfile", r"corepack prepare pnpm@(\d+\.\d+\.\d+)"),
    (REPO_ROOT / "apps/bots/Dockerfile", r"corepack prepare pnpm@(\d+\.\d+\.\d+)"),
    (REPO_ROOT / "apps/api/Dockerfile", r"corepack prepare pnpm@(\d+\.\d+\.\d+)"),
)
_PNPM_ACTION_SETUP = "pnpm/action-setup"


def _pnpm_version() -> str | None:
    """Return the pnpm version package.json declares to corepack."""
    if not ROOT_PACKAGE_JSON.is_file():
        return None
    match = _PNPM_PACKAGE_MANAGER.search(ROOT_PACKAGE_JSON.read_text(encoding="utf-8"))
    return match.group(1) if match else None


def _pnpm_declaration_violation() -> Violation:
    """Build the violation for a missing packageManager declaration."""
    return Violation(
        path=ROOT_PACKAGE_JSON,
        line=1,
        detail='no `"packageManager": "pnpm@x.y.z"` declaration',
        fix="add it — corepack reads this field, so it is the one place the pnpm "
        "version is declared",
    )


def _pnpm_mirror_violation(path: Path, pattern: str, version: str) -> Violation | None:
    """One mirror that is missing or names a different release."""
    if not path.is_file():
        return None
    text = _executable_text(path.read_text(encoding="utf-8"))
    match = re.compile(pattern, re.MULTILINE).search(text)
    if match is None:
        return Violation(
            path=path,
            line=1,
            detail="no pnpm version mirror found",
            fix=f"mirror package.json's pnpm@{version} here",
        )
    if match.group(1) != version:
        return Violation(
            path=path,
            line=1,
            detail=f"mirrors pnpm {match.group(1)}, package.json declares {version}",
            fix=f"set it to {version} — package.json#packageManager is the declaration",
        )
    return None


def _pnpm_workflow_violation(workflow: Path) -> Violation | None:
    """Detect an explicit `version:` on pnpm/action-setup, which overrides package.json.

    The action reads packageManager when the input is absent, so naming a
    version here is a second declaration the guard cannot otherwise see.
    """
    lines = workflow.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if _PNPM_ACTION_SETUP not in line or line.lstrip().startswith("#"):
            continue
        step_indent = len(line) - len(line.lstrip())
        for follow in lines[index + 1 : index + 8]:
            stripped = follow.strip()
            if not stripped or stripped.startswith("#"):
                continue
            # The next list item ends this step.
            if stripped.startswith("-") and (len(follow) - len(follow.lstrip())) <= step_indent:
                break
            explicit = re.match(r"^version:\s*[\"']?(\d+\.\d+\.\d+)", stripped)
            if explicit:
                return Violation(
                    path=workflow,
                    line=index + 1,
                    detail=f"pnpm/action-setup pins version {explicit.group(1)} explicitly",
                    fix="drop the `version:` input — the action reads "
                    "package.json#packageManager, so the pin lives in one place",
                )
    return None


def _pnpm_violations() -> list[Violation]:
    """Report every pnpm mirror that disagrees, or an explicit action-setup pin."""
    version = _pnpm_version()
    if version is None:
        return [_pnpm_declaration_violation()]
    found = [_pnpm_mirror_violation(p, pat, version) for p, pat in _PNPM_MIRRORS]
    found += [
        _pnpm_workflow_violation(w) for w in sorted((REPO_ROOT / ".github/workflows").glob("*.yml"))
    ]
    return [v for v in found if v is not None]


def _rel_matches(rel: str, pattern: str) -> bool:
    """Match a repo-relative path against a scan pattern.

    fnmatch's ``*`` already crosses ``/``, but a leading ``**/`` must also match
    a file at the repo root (``**/mise.toml`` has to match ``mise.toml``), which
    fnmatch alone does not do.
    """
    if fnmatch.fnmatch(rel, pattern):
        return True
    return pattern.startswith("**/") and fnmatch.fnmatch(rel, pattern[3:])


def _node_scan_files() -> list[Path]:
    """Every file that could reintroduce a hardcoded node version.

    Walks with the skip dirs pruned instead of using a ``**`` glob: a
    ``**/Dockerfile`` glob descends node_modules, which on an installed
    checkout is millions of files for a lint that must stay pre-commit fast.
    """
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(REPO_ROOT):
        dirnames[:] = [d for d in dirnames if d not in _NODE_SKIP]
        for name in filenames:
            path = Path(dirpath) / name
            rel = path.relative_to(REPO_ROOT).as_posix()
            if any(_rel_matches(rel, pattern) for pattern in NODE_LITERAL_SCAN):
                out.append(path)
    return sorted(out)


def _node_declaration_violation() -> Violation:
    """Build the violation for a missing .node-version declaration."""
    return Violation(
        path=NODE_VERSION_FILE,
        line=1,
        detail=".node-version is missing or is not a bare x.y.z version",
        fix="create .node-version with one line, e.g. 24.22.1 — it is the only place "
        "the node version is declared",
    )


def _node_reference_violation(surface: Path) -> Violation | None:
    """Detect a surface that restates the version instead of reading the file."""
    text = _executable_text(surface.read_text(encoding="utf-8"))
    if _NODE_FILE_REF.search(text):
        return None
    return Violation(
        path=surface,
        line=1,
        detail="does not read the node version from .node-version",
        fix='replace the version with `node-version-file: ".node-version"` so this '
        "surface cannot disagree with the repo",
    )


def _node_mise_setting_violation() -> Violation | None:
    """Mise ignores .node-version unless idiomatic version files are enabled."""
    mise = _executable_text(ROOT_MISE.read_text(encoding="utf-8"))
    if _NODE_MISE_SETTING.search(mise):
        return None
    return Violation(
        path=ROOT_MISE,
        line=1,
        detail="idiomatic version files are not enabled, so mise ignores .node-version",
        fix='add `idiomatic_version_file_enable_tools = ["node"]` under [settings]',
    )


def _node_mirror_violation(path: Path, pattern: str, version: str) -> Violation | None:
    """One mirrored literal that is missing, stale, or joined by a stray tag."""
    if not path.is_file():
        return None
    text = _executable_text(path.read_text(encoding="utf-8"))
    form = re.compile(pattern, re.MULTILINE)
    match = form.search(text)
    if match is None:
        return Violation(
            path=path,
            line=1,
            detail="no node version mirror found",
            fix=f"mirror .node-version here ({version}) — this file cannot read the file "
            "at build time, so the guard ties it back",
        )
    if match.group(1) != version:
        return Violation(
            path=path,
            line=1,
            detail=f"mirrors node {match.group(1)}, .node-version is {version}",
            fix=f"set it to {version} — this file cannot read .node-version, so the guard "
            "exists to keep the two identical",
        )
    # One permitted mirror per file is not enough: a second stage can carry its
    # own tag (a hardcoded `FROM node:24-alpine AS runner` beside a
    # parameterised base). Strip the permitted form; anything left that names a
    # version is drift.
    residual = form.sub("", text)
    for literal in _NODE_LITERALS:
        stray = literal.search(residual)
        if stray:
            return Violation(
                path=path,
                line=1,
                detail=f"hardcodes a node version outside the mirror: {stray.group(0)!r}",
                fix="use the single mirror in this file — `ARG NODE_VERSION` + "
                "`FROM node:${NODE_VERSION}` in a Dockerfile",
            )
    return None


def _node_from_violation(dockerfile: Path) -> Violation | None:
    """Detect a Dockerfile whose FROM restates a tag instead of using the ARG."""
    if not dockerfile.is_file():
        return None
    text = _executable_text(dockerfile.read_text(encoding="utf-8"))
    if _NODE_ARG_USED.search(text):
        return None
    return Violation(
        path=dockerfile,
        line=1,
        detail="FROM does not use ${NODE_VERSION}",
        fix="write `FROM node:${NODE_VERSION}-<variant>` so the tag comes from the ARG",
    )


def _node_stray_violation(path: Path, mirrors: set[Path]) -> Violation | None:
    """Detect a hardcoded version anywhere outside the permitted mirrors."""
    if path.resolve() in mirrors:
        return None
    text = _executable_text(path.read_text(encoding="utf-8"))
    for form in _NODE_LITERALS:
        match = form.search(text)
        if match:
            return Violation(
                path=path,
                line=1,
                detail=f"hardcodes a node version: {match.group(0)!r}",
                fix="derive it instead — .node-version is the single declaration "
                "(mise reads it, CI uses node-version-file, images use ARG NODE_VERSION)",
            )
    return None


def _node_violations() -> list[Violation]:
    """Report every place that declares a node version besides .node-version."""
    version = _node_version()
    if version is None:
        return [_node_declaration_violation()]
    mirrors = {path.resolve() for path, _ in NODE_MIRRORS}
    found = [_node_reference_violation(s) for s in NODE_FILE_REFERENCE_SURFACES]
    found.append(_node_mise_setting_violation())
    found += [_node_mirror_violation(p, pat, version) for p, pat in NODE_MIRRORS]
    found += [_node_from_violation(d) for d in NODE_DOCKERFILES]
    found += [_node_stray_violation(p, mirrors) for p in _node_scan_files()]
    return [v for v in found if v is not None]


# ── Python and Rust: the same single-declaration shape ───────────────────────
# Python is declared in .python-version (uv and mise both read it) and mirrored
# in the three images. Rust has no idiomatic file, so mise.toml declares it and
# the api image mirrors it. apps/api/.python-version used to pin 3.12.11 while
# the root said 3.12.15, which is exactly the drift the stray scan catches.
PYTHON_VERSION_FILE = REPO_ROOT / ".python-version"
PYTHON_MIRRORS = (
    (REPO_ROOT / "apps/api/Dockerfile", r"ARG\s+PYTHON_VERSION=(\d+\.\d+\.\d+)"),
    (REPO_ROOT / "apps/voice-agent/Dockerfile", r"ARG\s+PYTHON_VERSION=(\d+\.\d+\.\d+)"),
    (
        REPO_ROOT / "apps/api/app/services/sandbox/local_sandbox.Dockerfile",
        r"ARG\s+PYTHON_VERSION=(\d+\.\d+\.\d+)",
    ),
)
RUST_MIRRORS = ((REPO_ROOT / "apps/api/Dockerfile", r"ARG\s+RUST_VERSION=(\d+\.\d+\.\d+)"),)
PYTHON_FROM = re.compile(r"^FROM\s+python:\$\{PYTHON_VERSION\}", re.MULTILINE)
RUST_FROM = re.compile(r"^FROM\s+rust:\$\{RUST_VERSION\}", re.MULTILINE)
RUNTIME_SCAN = (
    "mise.toml",
    "apps/*/mise.toml",
    "docs/mise.toml",
    "**/Dockerfile",
    "**/*.Dockerfile",
)
_PYTHON_LITERALS = (
    re.compile(r'\bpython\s*=\s*"3\.\d+(?:\.\d+)?"'),
    re.compile(r"\bpython:3\.\d+(?:\.\d+)?"),
)
_RUST_LITERALS = (
    re.compile(r'\brust\s*=\s*"1(?:\.\d+){0,2}"'),
    re.compile(r"\brust:1(?:\.\d+){0,2}"),
)
_MISE_IDIOMATIC = r'idiomatic_version_file_enable_tools\s*=\s*\[[^\]]*"{tool}"'


def _scan_files(patterns: tuple[str, ...]) -> list[Path]:
    """Walk the tree once, pruning the directories that never hold pins."""
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(REPO_ROOT):
        dirnames[:] = [d for d in dirnames if d not in _NODE_SKIP]
        for name in filenames:
            path = Path(dirpath) / name
            rel = path.relative_to(REPO_ROOT).as_posix()
            if any(_rel_matches(rel, pattern) for pattern in patterns):
                out.append(path)
    return sorted(out)


def _declared_in_file(path: Path) -> str | None:
    """Return the bare x.y.z a version file declares."""
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8").strip()
    return text if _NODE_FILE_FORM.match(text) else None


def _declared_in_mise(tool: str) -> str | None:
    """Return a tool's version from the root mise.toml [tools] table."""
    text = _executable_text(ROOT_MISE.read_text(encoding="utf-8"))
    match = re.search(rf'^{tool}\s*=\s*"(\d+\.\d+\.\d+)"', text, re.MULTILINE)
    return match.group(1) if match else None


def _mirror_violations(
    tool: str, version: str, mirrors: tuple[tuple[Path, str], ...], from_form: re.Pattern[str]
) -> list[Violation]:
    """Report an ARG that is missing or stale, and a FROM that ignores it."""
    out: list[Violation] = []
    arg = f"{tool.upper()}_VERSION"
    for path, pattern in mirrors:
        if not path.is_file():
            continue
        text = _executable_text(path.read_text(encoding="utf-8"))
        match = re.search(pattern, text, re.MULTILINE)
        if match is None:
            out.append(
                Violation(
                    path=path,
                    line=1,
                    detail=f"no {tool} version mirror found",
                    fix=f"add `ARG {arg}={version}` before the first FROM",
                )
            )
        elif match.group(1) != version:
            out.append(
                Violation(
                    path=path,
                    line=1,
                    detail=f"mirrors {tool} {match.group(1)}, declared {version}",
                    fix=f"set `ARG {arg}={version}` — Docker cannot read the declaration file",
                )
            )
        if not from_form.search(text):
            out.append(
                Violation(
                    path=path,
                    line=1,
                    detail=f"FROM does not use ${{{arg}}}",
                    fix=f"write `FROM {tool}:${{{arg}}}-<variant>` so the tag comes from the ARG",
                )
            )
    return out


def _stray_violations(
    tool: str, literals: tuple[re.Pattern[str], ...], skip: set[Path]
) -> list[Violation]:
    """Report a hardcoded version anywhere outside the permitted declaration."""
    out: list[Violation] = []
    for path in _scan_files(RUNTIME_SCAN):
        if path.resolve() in skip:
            continue
        text = _executable_text(path.read_text(encoding="utf-8"))
        for form in literals:
            match = form.search(text)
            if match:
                out.append(
                    Violation(
                        path=path,
                        line=1,
                        detail=f"hardcodes a {tool} version: {match.group(0)!r}",
                        fix=f"declare it once and mirror it — a second {tool} pin drifts silently",
                    )
                )
                break
    return out


VERSION_FILE_GLOBS = ("**/.node-version", "**/.python-version", "**/.nvmrc", "**/.tool-versions")


EAS_JSON = REPO_ROOT / "apps/mobile/eas.json"


def _eas_cli_violations() -> list[Violation]:
    """Report an eas.json CLI requirement that disagrees with the mise pin.

    Two declarations of the same tool: mise installs the CLI the mobile tasks
    shell out to, and eas.json refuses to run if the CLI does not satisfy its
    range. They must name the same version or a build uses one the other rejects.
    """
    if not EAS_JSON.is_file():
        return []
    mise = _executable_text(ROOT_MISE.read_text(encoding="utf-8"))
    pinned = re.search(r'"npm:eas-cli"\s*=\s*"(\d+\.\d+\.\d+)"', mise)
    required = str(
        json.loads(EAS_JSON.read_text(encoding="utf-8")).get("cli", {}).get("version", "")
    )
    if pinned is None:
        return [
            Violation(
                path=ROOT_MISE,
                line=1,
                detail="no npm:eas-cli pin",
                fix='add `"npm:eas-cli" = "x.y.z"` — the mobile tasks invoke `eas` from PATH',
            )
        ]
    if required != pinned.group(1):
        return [
            Violation(
                path=EAS_JSON,
                line=1,
                detail=f"cli.version is {required!r}, mise pins {pinned.group(1)}",
                fix=f'set cli.version to "{pinned.group(1)}" so the CLI that runs is the one required',
            )
        ]
    return []


def _stray_version_file_violations() -> list[Violation]:
    """Report a second version file anywhere below the repo root.

    apps/api/.python-version once pinned 3.12.11 against the root's 3.12.15 and
    nothing noticed for months: a per-app version file silently wins for anyone
    working in that directory. The root declarations are the only permitted ones.
    """
    allowed = {NODE_VERSION_FILE.resolve(), PYTHON_VERSION_FILE.resolve()}
    out: list[Violation] = []
    for path in _scan_files(VERSION_FILE_GLOBS):
        if path.resolve() in allowed:
            continue
        out.append(
            Violation(
                path=path,
                line=1,
                detail=f"second version file {path.name!r} shadows the root declaration",
                fix="delete it — .node-version and .python-version at the repo root are "
                "the only declarations; per-directory copies drift silently",
            )
        )
    return out


def _python_violations() -> list[Violation]:
    """Report every place that declares Python besides .python-version."""
    version = _declared_in_file(PYTHON_VERSION_FILE)
    if version is None:
        return [
            Violation(
                path=PYTHON_VERSION_FILE,
                line=1,
                detail=".python-version is missing or is not a bare x.y.z version",
                fix="create it with one line, e.g. 3.12.15",
            )
        ]
    out = _mirror_violations("python", version, PYTHON_MIRRORS, PYTHON_FROM)
    mise = _executable_text(ROOT_MISE.read_text(encoding="utf-8"))
    if not re.search(_MISE_IDIOMATIC.format(tool="python"), mise):
        out.append(
            Violation(
                path=ROOT_MISE,
                line=1,
                detail='idiomatic version files do not include "python", so mise ignores .python-version',
                fix='add "python" to idiomatic_version_file_enable_tools under [settings]',
            )
        )
    return out + _stray_violations("python", _PYTHON_LITERALS, set())


def _rust_violations() -> list[Violation]:
    """Report every place that declares Rust besides mise.toml."""
    version = _declared_in_mise("rust")
    if version is None:
        return [
            Violation(
                path=ROOT_MISE,
                line=1,
                detail="no rust version declared under [tools]",
                fix='add `rust = "1.99.1"` — mise has no idiomatic file for rust',
            )
        ]
    out = _mirror_violations("rust", version, RUST_MIRRORS, RUST_FROM)
    return out + _stray_violations("rust", _RUST_LITERALS, {ROOT_MISE.resolve()})


def _unpinned_action_violations() -> list[Violation]:
    out = []
    for surface in ACTION_SURFACES:
        for n, line in enumerate(surface.read_text(encoding="utf-8").splitlines(), 1):
            match = _USES.match(line)
            if match and not _PINNED_USES.match(match.group(1)):
                out.append(
                    Violation(
                        path=surface,
                        line=n,
                        detail=f"{match.group(1)} is pinned by a tag, which can move",
                        fix="pin the full commit SHA with the tag as a trailing comment (`@<sha> # vX.Y.Z`)",
                    )
                )
    return out


# ── Hosted runner image: one declaration, every literal label agrees ─────────
# ubuntu-latest rolled to 26.04 job by job and broke the Playwright install
# (merge-queue run 45079269367). The release is declared once, in runner.py
# (it routes every select-runner pool); a literal runs-on in a workflow cannot
# read it, so each must name the same release and none may name a *-latest.
HOSTED_IMAGE_DECLARATION = REPO_ROOT / "scripts/ci/runner.py"
RUNNER_LABEL_SURFACES = (
    *ACTION_SURFACES,
    *sorted((REPO_ROOT / "scripts/ci").rglob("*.py")),
    *sorted((REPO_ROOT / "scripts/ci").rglob("*.sh")),
)
_HOSTED_IMAGE = re.compile(r'^HOSTED_LINUX_IMAGE = "ubuntu-(\d{2}\.\d{2})"$', re.MULTILINE)
_LATEST_LABEL = re.compile(r"\b(?:ubuntu|macos|windows)-latest[\w-]*")
_UBUNTU_LABEL = re.compile(r"\bubuntu-(\d{2}\.\d{2})\b")


def _runner_label_violations() -> list[Violation]:
    declared = _HOSTED_IMAGE.search(HOSTED_IMAGE_DECLARATION.read_text(encoding="utf-8"))
    if declared is None:
        return [
            Violation(
                path=HOSTED_IMAGE_DECLARATION,
                line=1,
                detail='no HOSTED_LINUX_IMAGE = "ubuntu-NN.NN" declaration',
                fix="declare the GitHub-hosted Linux image once, as HOSTED_LINUX_IMAGE",
            )
        ]
    release = declared.group(1)
    out = []
    for surface in RUNNER_LABEL_SURFACES:
        lines = surface.read_text(encoding="utf-8").splitlines()
        for n, line in enumerate(lines, 1):
            if line.lstrip().startswith("#"):
                continue
            code = line.split("#", 1)[0]
            for match in _LATEST_LABEL.finditer(code):
                out.append(
                    Violation(
                        path=surface,
                        line=n,
                        detail=f"{match.group(0)} is a moving image label",
                        fix="name the versioned image (ubuntu-NN.NN, macos-NN, windows-YYYY…)",
                    )
                )
            for match in _UBUNTU_LABEL.finditer(code):
                if match.group(1) != release:
                    out.append(
                        Violation(
                            path=surface,
                            line=n,
                            detail=f"{match.group(0)} differs from HOSTED_LINUX_IMAGE (ubuntu-{release})",
                            fix="move every hosted Linux label and HOSTED_LINUX_IMAGE in one commit",
                        )
                    )
    return out


ROOT_PYPROJECT = REPO_ROOT / "pyproject.toml"
# Where a Python tool gets invoked: a `uvx tool@x` there would be a second pin.
UVX_SURFACES = (
    *ACTION_SURFACES,
    REPO_ROOT / ".pre-commit-config.yaml",
    REPO_ROOT / "apps/api/.pre-commit-config.yaml",
    ROOT_MISE,
    REPO_ROOT / "apps/api/mise.toml",
    REPO_ROOT / "apps/api/pyproject.toml",
    ROOT_PACKAGE_JSON,
    REPO_ROOT / "tools/ci/project.json",
    *sorted((REPO_ROOT / "scripts/ci").glob("*.sh")),
    *sorted(_HERE.glob("check_*.py")),
    *sorted(REPO_ROOT.glob("libs/shared/py/project.json")),
)


def _lint_group_tools() -> set[str]:
    """Return the tools the root pyproject's lint group locks, by distribution and command name."""
    group = tomllib.loads(ROOT_PYPROJECT.read_text(encoding="utf-8"))["dependency-groups"]["lint"]
    names = {re.split(r"[=<>!~\[ ]", spec, maxsplit=1)[0] for spec in group}
    return names | ({"lint-imports"} if "import-linter" in names else set())


def _uvx_violations() -> list[Violation]:
    """Flag a `uvx` run of a tool the lint group locks: it names its own version, a second pin."""
    tools = "|".join(sorted(map(re.escape, _lint_group_tools())))
    uvx = re.compile(rf"\buvx\s+(?:--\S+\s+)*?(?:--from\s+)?({tools})\b")
    out = []
    for surface in UVX_SURFACES:
        for n, line in enumerate(
            _executable_text(surface.read_text(encoding="utf-8")).splitlines(), 1
        ):
            if match := uvx.search(line):
                out.append(
                    Violation(
                        path=surface,
                        line=n,
                        detail=f"runs {match.group(1)} through uvx, which pins its own version",
                        fix="run it from the root pyproject's lint group: "
                        "`uv run --frozen --no-build --isolated --only-group lint "
                        + match.group(1)
                        + " …`",
                    )
                )
    return out


# ── PEP 723 scripts: every inline dependency is exact ─────────────────────────
# The llm stub declared fastapi>=0.115; uv resolved fastapi 0.165.1 with an
# opentelemetry-api it could not call, and every stub request returned 500.
INLINE_SCRIPTS = tuple(
    REPO_ROOT / name
    for name in subprocess.run(
        ["git", "grep", "-l", "^# /// script$", "--", "*.py"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
)
# The reference regex from PEP 723.
_INLINE_METADATA = re.compile(r"(?m)^# /// script$\s(?P<content>(^#(| .*)$\s)+)^# ///$")
_EXACT_REQUIREMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[^\]]*\])?==[^,;\s*]+$")


def _inline_script_violations() -> list[Violation]:
    """Flag a PEP 723 dependency given as a range: each new script env resolves it afresh."""
    out = []
    for script in INLINE_SCRIPTS:
        text = script.read_text(encoding="utf-8")
        block = _INLINE_METADATA.search(text)
        if block is None:
            out.append(
                Violation(
                    path=script,
                    line=1,
                    detail="opens a `# /// script` block that never closes",
                    fix="end the inline metadata with a `# ///` line",
                )
            )
            continue
        metadata = tomllib.loads(
            "".join(
                line[2:] if line.startswith("# ") else line[1:]
                for line in block["content"].splitlines(keepends=True)
            )
        )
        out.extend(
            Violation(
                path=script,
                line=text[: block.start()].count("\n") + 1,
                detail=f"inline dependency {dep!r} is not pinned to one version",
                fix="pin it with == (the version uv.lock resolves, when it locks one), "
                "then refresh its lock with `uv lock --script <script>`",
            )
            for dep in metadata.get("dependencies", [])
            if not _EXACT_REQUIREMENT.match(dep)
        )
    return out


# prek's workspace mode runs every nested config, one directory per project.
HOOK_CONFIGS = tuple(
    REPO_ROOT / name
    for name in subprocess.run(
        ["git", "ls-files", "--", ".pre-commit-config.yaml", "*/.pre-commit-config.yaml"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
)


def _local_hook_entries(config: Path) -> list[tuple[int, str]]:
    """Return (line, decoded entry) for every hook under a `repo: local` in a prek config."""
    root = yaml.compose(config.read_text(encoding="utf-8"), Loader=yaml.SafeLoader)
    out = []
    for repo in _mapping(root)["repos"].value:
        fields = _mapping(repo)
        if fields["repo"].value != "local":
            continue
        for hook in fields["hooks"].value:
            entry = _mapping(hook).get("entry")
            if isinstance(entry, yaml.ScalarNode):
                out.append((entry.start_mark.line + 1, entry.value))
    return out


def _mapping(node: yaml.Node) -> dict[str, yaml.Node]:
    return {key.value: value for key, value in node.value}


def _hook_toolchain_violations() -> list[Violation]:
    """Flag a local hook whose command is found on the caller's PATH instead of through mise."""
    out = []
    for config in HOOK_CONFIGS:
        for line, entry in _local_hook_entries(config):
            program = entry.split()[0]
            if program != "mise" and "/" not in program:
                out.append(
                    Violation(
                        path=config,
                        line=line,
                        detail=f"runs `{program}` from the committing shell's PATH, "
                        "which may hold another uv or node than mise.toml pins",
                        fix="start the entry with `mise exec -- `",
                    )
                )
    return out


def main(argv: list[str]) -> int:
    """Report every drift from EXPECTED or .node-version; return the exit code."""
    del argv
    violations: list[Violation] = []
    for tool, version in sorted(EXPECTED.items()):
        for surface in _missing(tool, version):
            violations.append(
                Violation(
                    path=surface,
                    line=1,
                    detail=f"{tool} is not pinned to {version} in {surface.name}",
                    fix=(
                        f"pin it ({tool}@{version} for uvx invocations, "
                        f"{tool}=={version} for uv-tool-run, the lockfile resolution / "
                        f"biome.json $schema for biome) — or bump EXPECTED "
                        f"in tools/lints/check_tool_pins.py in the same commit"
                    ),
                )
            )
    violations.extend(_node_violations())
    violations.extend(_pnpm_violations())
    violations.extend(_python_violations())
    violations.extend(_rust_violations())
    violations.extend(_stray_version_file_violations())
    violations.extend(_eas_cli_violations())
    violations.extend(_unpinned_action_violations())
    violations.extend(_runner_label_violations())
    violations.extend(_uvx_violations())
    violations.extend(_inline_script_violations())
    violations.extend(_hook_toolchain_violations())

    if violations:
        report_rule(RULE, WHY, DOC, violations)
        print(f"\n{len(violations)} unpinned tool invocation(s).", file=sys.stderr)
        return 1

    node = _node_version() or "?"
    pnpm = _pnpm_version() or "?"
    python = _declared_in_file(PYTHON_VERSION_FILE) or "?"
    rust = _declared_in_mise("rust") or "?"
    print(
        f"{RULE}: OK — {len(EXPECTED)} tool pins consistent across hooks and CI, "
        f"node {node} in .node-version, pnpm {pnpm} in package.json, "
        f"python {python} in .python-version, rust {rust} in mise.toml"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
