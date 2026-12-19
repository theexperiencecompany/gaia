"""Meta-tests: import fences and architecture invariants.

Regression fences for invariants no custom AST lint (tools/lints/) covers;
the lints own repository boundaries and service classes. Mirrors OpenClaw's
repo-scanning invariant tests (git ls-files, assert offenders == []).
"""

from __future__ import annotations

import ast
import importlib
import logging
import os
from pathlib import Path
import subprocess
import sys

import pytest

os.environ.setdefault("ENV", "development")

logger = logging.getLogger(__name__)

APP_DIR = Path(__file__).resolve().parents[2] / "app"
#: Alembic entry points: they run a migration on import and only import inside an alembic run.
ALEMBIC_ENTRY_MODULES = frozenset({"app.db.migrations.env"})


def _git_tracked_py_files() -> list[Path]:
    """Return all app/**/*.py files tracked by git (never os.walk — untracked experiments must not change what's asserted)."""
    root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
    out = subprocess.check_output(["git", "ls-files", "apps/api/app"], cwd=root, text=True)
    return [root / p for p in out.splitlines() if p.endswith(".py")]


def test_every_app_module_imports_cleanly() -> None:
    """Every production module under app/ imports without error (Haystack's test_imports pattern)."""
    failures: list[str] = []
    for path in _git_tracked_py_files():
        parts = path.relative_to(APP_DIR.parent).with_suffix("").parts
        # Sandbox assets (skill templates under hyphenated dirs) are files, not modules.
        if not all(part.isidentifier() for part in parts):
            continue
        module = ".".join(parts)
        if module.split(".")[-1] == "__init__" or module in ALEMBIC_ENTRY_MODULES:
            continue
        try:
            importlib.import_module(module)
        except Exception as exc:
            # The assertion message carries only the exception summary; a
            # circular-import chain is unreadable without the frames, so the
            # full traceback goes to the captured log pytest prints on failure.
            logger.exception("module failed to import: %s", module)
            failures.append(f"{module}: {type(exc).__name__}: {exc}")
    assert not failures, "import failures:\n" + "\n".join(failures[:30])


#: The only modules that speak the mcp library's authorization-server types; everything else
#: speaks GAIA's own (ConnectedAppPrincipal, ConnectedAppAccess, the grant row).
MCP_SERVER_AUTH_IMPORTERS = frozenset(
    {
        "app.api.authorization_server",
        "app.config.connected_apps",
        "app.services.connected_apps.provider",
    }
)


def _imports_of(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            # "from mcp.server import auth" imports mcp.server.auth, so each name may be a module.
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


@pytest.mark.regression
def test_the_import_scanner_sees_a_module_imported_by_name_from_its_package(
    tmp_path: Path,
) -> None:
    source = tmp_path / "importer.py"
    source.write_text("from mcp.server import (\n    auth,\n)\nfrom . import sibling\n")

    names = _imports_of(source)

    assert "mcp.server.auth" in names
    assert "sibling" not in names


def test_mcp_server_auth_stays_behind_the_connected_apps_provider() -> None:
    """import-linter squashes an external package to its root, so this fence lives here."""
    importers: set[str] = set()
    for path in _git_tracked_py_files():
        if any(name.startswith("mcp.server.auth") for name in _imports_of(path)):
            importers.add(".".join(path.relative_to(APP_DIR.parent).with_suffix("").parts))

    assert importers == MCP_SERVER_AUTH_IMPORTERS


def test_the_conversation_core_imports_without_settings() -> None:
    """The log, frames, reducer, verdict and the step on its ports never load settings, a database or LangGraph."""
    probe = (
        "import sys\n"
        "import app.models.conversation_log_models, app.models.conversation_frame_models\n"
        "import app.services.conversation.reducer, app.services.conversation.verdict\n"
        "import app.services.conversation.ports, app.services.conversation.log\n"
        "import app.services.conversation.step\n"
        "banned = ('app.config.settings', 'langgraph', 'sqlalchemy', 'asyncpg', 'redis')\n"
        "loaded = [name for name in banned if name in sys.modules]\n"
        "sys.exit(f'imported {loaded}' if loaded else 0)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        check=False,
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[2],
        env={"ENV": "test", "PATH": os.environ["PATH"], "LOG_LEVEL": "ERROR"},
    )
    assert result.returncode == 0, result.stderr[-2000:]


def test_the_configurable_key_matches_langgraphs() -> None:
    """app.models.agent_config spells langgraph's CONF out to stay a leaf."""
    from langgraph.constants import CONF

    from app.models.agent_config import CONFIGURABLE_KEY

    assert CONFIGURABLE_KEY == CONF


def _calls(path: Path) -> list[ast.Call]:
    return [node for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.Call)]


def _call_name(call: ast.Call) -> str:
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr
    return func.id if isinstance(func, ast.Name) else ""


def _is_attribute_call(call: ast.Call, owner: str, attr: str) -> bool:
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == attr
        and isinstance(func.value, ast.Attribute)
        and func.value.attr == owner
    )


def test_thread_pools_carry_the_callers_context() -> None:
    """Every app thread pool is ContextThreadPoolExecutor: a plain pool drops the Composio account scope."""
    offenders = [
        f"{path}:{call.lineno}"
        for path in _git_tracked_py_files()
        if not str(path).endswith("app/utils/concurrency.py")
        for call in _calls(path)
        if _call_name(call) == "ThreadPoolExecutor"
    ]
    assert not offenders, "use app.utils.concurrency.ContextThreadPoolExecutor:\n" + "\n".join(
        offenders
    )


def test_every_composio_call_names_its_account() -> None:
    """execute_request and a bare tools.proxy carry no account; tools.execute must name or pin one."""
    offenders: list[str] = []
    for path in _git_tracked_py_files():
        for call in _calls(path):
            keywords = {k.arg for k in call.keywords}
            unscoped = (
                (isinstance(call.func, ast.Name) and call.func.id == "execute_request")
                or (
                    _is_attribute_call(call, "tools", "proxy")
                    and not str(path).endswith("app/services/composio/proxy_client.py")
                )
                or (
                    _is_attribute_call(call, "tools", "execute")
                    and not keywords & {"connected_account_id", "modifiers"}
                )
            )
            if unscoped:
                offenders.append(f"{path}:{call.lineno}")
    assert not offenders, "Composio calls with no account:\n" + "\n".join(offenders)
