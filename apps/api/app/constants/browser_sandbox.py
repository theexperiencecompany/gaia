"""The browser runner in the user's sandbox: where it is installed, where the API writes it, how it is run."""

from __future__ import annotations

from pathlib import PurePosixPath
import shlex

#: browser-use as the sandbox template installs it; its REPL and helpers run every cell.
BROWSER_USE_VERSION = "1.0.9"
SANDBOX_BROWSER_HOME = PurePosixPath("/home/user/.gaia-browser")
#: browser-use's own venv: the template installs it, and a sandbox made before that gets it on first use.
SANDBOX_BROWSER_VENV = SANDBOX_BROWSER_HOME / "venv"
SANDBOX_BROWSER_PYTHON = SANDBOX_BROWSER_VENV / "bin" / "python"
#: Where the API writes the runner when the browser opens, so it always matches the API's version.
SANDBOX_BROWSER_RUNNER_DIR = SANDBOX_BROWSER_HOME / "runner"
#: The runner files, as they sit in apps/api/scripts/sandbox_browser.
SANDBOX_BROWSER_RUNNER_FILES = ("gaia_browser.py", "agent_helpers.py", "page_list.py")
SANDBOX_BROWSER_RUNNER = SANDBOX_BROWSER_RUNNER_DIR / "gaia_browser.py"
SANDBOX_BROWSER_LOG_DIR = SANDBOX_BROWSER_HOME / "logs"
#: browser-use's calls home, off in the runner and every REPL it starts: its usage telemetry
#: and its PyPI version check (up to 3 s each start).
SANDBOX_BROWSER_QUIET_ENV = {"ANONYMIZED_TELEMETRY": "false", "BROWSER_USE_NO_UPDATE_CHECK": "1"}
#: How long installing browser-use may take, in a sandbox whose template predates it.
SANDBOX_BROWSER_INSTALL_TIMEOUT_SECONDS = 240.0
#: How long the runner may take to start browser-use and attach to the host's browser.
SANDBOX_BROWSER_START_TIMEOUT_SECONDS = 60.0
#: A cell's deadline in the runner, its worker's start included; the margin covers the runner's 5 s tab read after it and the answer's way back.
BROWSER_CELL_TIMEOUT_SECONDS = 120.0
BROWSER_CELL_COMMAND_MARGIN_SECONDS = 15.0
#: Installs the pinned browser-use unless the venv already has it; the template's run is the same command.
_INSTALLED_VERSION = shlex.quote('import importlib.metadata as m; print(m.version("browser-use"))')
SANDBOX_BROWSER_INSTALL_COMMAND = (
    f'[ "$({SANDBOX_BROWSER_PYTHON} -c {_INSTALLED_VERSION}'
    f' 2>/dev/null)" = {BROWSER_USE_VERSION} ] || '
    f"{{ python3 -m venv {SANDBOX_BROWSER_VENV} && "
    f"{SANDBOX_BROWSER_VENV}/bin/pip install --quiet --no-cache-dir "
    f"browser-use=={BROWSER_USE_VERSION}; }}"
)
