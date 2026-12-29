"""What the server leaves unloaded at start-up still loads, and nothing needed it loaded sooner."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

API_DIR = Path(__file__).resolve().parents[2]

#: Builds the app as the server does, then loads everything that waited and reports what that changed.
PROBE = """
import json, sys
import tests.offline_env, tests.model_libraries
tests.model_libraries.stand_in_for_missing_libraries()
import app.main
from prometheus_client import REGISTRY

CONTAINERS = (dict, list, set)
# The limiter files each limit under its handler's name, as the handler is defined: never late.
WITH_ITS_HANDLER = ("limiter._route_limits", "limiter._Limiter__marked_for_limiting")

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
print(json.dumps({"at_start": at_start, "in_all": len(sys.modules), "broken": broken, "grew": grew, "emails": emails}))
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
    assert report["at_start"] < report["in_all"] / 2
