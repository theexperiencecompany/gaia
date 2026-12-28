"""deploy.sh leaves the browser hosts running when none of their files changed, so the list must be whole."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[4]
INPUTS = ROOT / "scripts/ci/lib/browser-host-inputs.txt"
_LIST_LOADED = """
import json, sys
import app.browser_host.server, app.browser_host.host
print(json.dumps([m.__file__ for m in list(sys.modules.values()) if getattr(m, "__file__", None)]))
"""


def _listed() -> list[str]:
    return [line for line in INPUTS.read_text().splitlines() if line and not line.startswith("#")]


def test_every_file_the_browser_hosts_load_is_listed() -> None:
    """A change to a file that is not listed would ship without ever reaching the hosts."""
    done = subprocess.run(
        [sys.executable, "-c", _LIST_LOADED],
        cwd=ROOT / "apps/api",
        env={**os.environ, "ENV": "development", "BROWSER_ENGINE": "chromium"},
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    loaded = {
        str(Path(file).relative_to(ROOT))
        for file in json.loads(done.stdout.splitlines()[-1])
        if Path(file).is_relative_to(ROOT) and ".venv" not in file
    }
    assert "apps/api/app/browser_host/host.py" in loaded
    listed = _listed()
    folders = tuple(line for line in listed if line.endswith("/"))
    assert sorted(f for f in loaded if f not in listed and not f.startswith(folders)) == []


@pytest.mark.parametrize("listed", _listed())
def test_every_listed_path_exists(listed: str) -> None:
    assert (ROOT / listed).exists()
