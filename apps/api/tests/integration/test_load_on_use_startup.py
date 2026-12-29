"""What the server leaves unloaded at start-up still loads, and nothing needed it loaded sooner."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import cast

import pytest

API_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = API_DIR.parents[1]


def load_memory_budgets() -> dict[str, int | float]:
    """Load the ratcheted memory ceilings from scripts/ci/lib/memory_budgets.py."""
    budgets_file = REPO_ROOT / "scripts" / "ci" / "lib" / "memory_budgets.py"
    spec = importlib.util.spec_from_file_location("gaia_memory_budgets", budgets_file)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast(dict[str, int | float], module.MEMORY_BUDGETS)


_MEMORY_BUDGETS = load_memory_budgets()

#: Heavy SDK trees that must stay unloaded across `import app.main` (boot before first feature use).
FORBIDDEN_AT_BOOT = (
    "composio",
    "composio_client",
    "crawl4ai",
    "langchain_core",
    "langchain_openai",
    "langchain_openrouter",
    "langsmith",
    "openai",
    "openrouter",
    "opentelemetry",
    "playwright",
)

#: Ratcheted ceiling on modules loaded by `import app.main` (owned by scripts/ci/lib/memory_budgets.py).
BOOT_MODULES_BUDGET = int(_MEMORY_BUDGETS["api:boot_modules"])

#: Ratcheted ceiling on Linux VmRSS (MB) after `import app.main` (owned by scripts/ci/lib/memory_budgets.py).
BOOT_RSS_BUDGET_MB = float(_MEMORY_BUDGETS["api:boot_rss_mb"])

#: Builds the app as the server does, then loads everything that waited and reports what that changed.
PROBE = """
import json, os, sys
import tests.offline_env, tests.model_libraries
tests.model_libraries.stand_in_for_missing_libraries()
import app.main
from prometheus_client import REGISTRY

CONTAINERS = (dict, list, set)
# The limiter files each limit under its handler's name, as the handler is defined: never late.
WITH_ITS_HANDLER = ("limiter._route_limits", "limiter._Limiter__marked_for_limiting")
FORBIDDEN = (
    "composio",
    "composio_client",
    "crawl4ai",
    "langchain_core",
    "langchain_openai",
    "langchain_openrouter",
    "langsmith",
    "openai",
    "openrouter",
    "opentelemetry",
    "playwright",
)

def ours():
    return [(n, m) for n, m in list(sys.modules.items()) if m and n.split(".")[0] in ("app", "shared")]

def sizes():
    found = {f"metric {name}": 1 for name in REGISTRY._names_to_collectors}
    for name, module in ours():
        for key, value in list(vars(module).items()):
            if key.startswith("__"):
                continue
            if isinstance(value, CONTAINERS):
                found[f"{name}.{key}"] = len(value)
            elif type(value).__module__.startswith(("app.", "shared.")):
                for field, held in list(getattr(value, "__dict__", {}).items()):
                    if isinstance(held, CONTAINERS):
                        found[f"{name}.{key}.{field}"] = len(held)
    return found

at_start, before, broken = len(sys.modules), sizes(), []
loaded_forbidden = [name for name in FORBIDDEN if name in sys.modules]
boot_rss_mb = None
if os.path.isfile("/proc/self/status"):
    with open("/proc/self/status") as handle:
        for line in handle:
            if line.startswith("VmRSS:"):
                boot_rss_mb = round(int(line.split()[1]) / 1024, 1)
                break

from app.services.email.service import jinja_env
emails = [jinja_env.get_template(name).name for name in jinja_env.list_templates(extensions=["html"])]

while True:
    loaded = len(sys.modules)
    for name, module in ours():
        for key in list(vars(module)):
            try:
                getattr(module, key)
            except Exception as error:
                broken.append(f"{name}.{key}: {type(error).__name__}: {error}")
    if len(sys.modules) == loaded:
        break
after = sizes()
grew = [key for key in before if after.get(key) != before[key] and not key.endswith(WITH_ITS_HANDLER)]
grew += [key for key in after if key.startswith("metric ") and key not in before]
print(json.dumps({
    "at_start": at_start,
    "in_all": len(sys.modules),
    "boot_rss_mb": boot_rss_mb,
    "loaded_forbidden": loaded_forbidden,
    "broken": broken,
    "grew": grew,
    "emails": emails,
}))
"""


@pytest.mark.integration
def test_everything_that_waits_loads_and_registers_nothing_late() -> None:
    """A module that fails to load fails on a user's request; one that registers something is missing until then."""
    finished = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", PROBE],
        cwd=API_DIR,
        # A mutation run's marker asks who called, which an import cannot answer: the rule has its own test.
        env={**os.environ, "MUTANT_UNDER_TEST": ""},
        capture_output=True,
        text=True,
        check=False,
    )

    assert finished.returncode == 0, finished.stderr[-3000:]
    report = json.loads(finished.stdout.splitlines()[-1])
    assert report["broken"] == []
    assert report["grew"] == []
    assert report["emails"] != []
    assert report["loaded_forbidden"] == []
    assert report["at_start"] < report["in_all"] / 2
    assert report["at_start"] <= BOOT_MODULES_BUDGET
    if report["boot_rss_mb"] is not None:
        assert report["boot_rss_mb"] <= BOOT_RSS_BUDGET_MB
