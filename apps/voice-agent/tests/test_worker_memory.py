"""Guards for what keeps the voice worker's idle memory under 100 MB.

- Calls run as threads of one worker (no warm child processes, no forkserver preload).
- No local turn-taking model runner is registered.
- Heavy call-only dependencies (noise_cancellation BVC weights, PyAV, OpenAI, OpenTelemetry)
  stay unloaded across worker boot and prewarm, and still resolve cleanly on first call.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, call

from livekit.agents import JobExecutorType, WorkerOptions
from livekit.agents.inference_runner import _InferenceRunner
import pytest
from src import __main__, agent, load_on_use

VOICE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = VOICE_DIR.parents[1]

#: Modules that cost 10-160 MB each and must never load while the worker sits idle.
FORBIDDEN_AT_BOOT = (
    "livekit.plugins.noise_cancellation",
    "av",
    "openai",
    "opentelemetry",
)

#: Ratcheted ceiling on modules loaded after boot + prewarm (measured ~650 on Python 3.15).
BOOT_MODULES_BUDGET = 850

#: Ratcheted ceiling on Linux VmRSS (MB) after boot + prewarm (measured ~68-75 MB on Python 3.15).
BOOT_RSS_BUDGET_MB = 120

PROBE = """
import json, os, sys
from types import SimpleNamespace

from src.load_on_use import switch_on
switch_on()

os.environ["ENV"] = "development"
from src import agent, livekit_patch
livekit_patch.apply()

proc = SimpleNamespace(userdata={})
agent.prewarm(proc)

from prometheus_client import REGISTRY
has_voice_metric = any(
    name.startswith("gaia_voice_session") for name in REGISTRY._names_to_collectors
)
forbidden = ("livekit.plugins.noise_cancellation", "av", "openai", "opentelemetry")
loaded_forbidden = [name for name in forbidden if name in sys.modules]
boot_modules = len(sys.modules)

rss_mb = None
if os.path.isfile("/proc/self/status"):
    with open("/proc/self/status") as handle:
        for line in handle:
            if line.startswith("VmRSS:"):
                rss_mb = round(int(line.split()[1]) / 1024, 1)
                break

# Resolve every deferred attribute in src.* to confirm nothing breaks when a real call starts.
broken = []
for name, module in list(sys.modules.items()):
    if module is None or not (name == "src" or name.startswith("src.")):
        continue
    for key in list(vars(module)):
        try:
            getattr(module, key)
        except Exception as exc:
            broken.append(f"{name}.{key}: {type(exc).__name__}: {exc}")

bvc_resolved = hasattr(agent.noise_cancellation, "BVC")
print(json.dumps({
    "boot_modules": boot_modules,
    "rss_mb": rss_mb,
    "loaded_forbidden": loaded_forbidden,
    "has_voice_metric": has_voice_metric,
    "broken": broken,
    "bvc_resolved": bvc_resolved,
}))
"""


def test_calls_run_as_threads_of_the_one_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[WorkerOptions] = []
    monkeypatch.setattr(agent.cli, "run_app", started.append)
    # CI runs with ENV=test, which is no deployment of the worker's.
    monkeypatch.setattr(agent, "get_settings", lambda: SimpleNamespace(ENV="development"))

    agent._run_worker_cli()

    assert started[0].job_executor_type is JobExecutorType.THREAD
    assert started[0].num_idle_processes == 1
    assert started[0].multiprocessing_context == "spawn"


def test_no_model_process_is_registered() -> None:
    # LiveKit starts one more process, which loads the model, as soon as a plugin registers a runner.
    assert _InferenceRunner.registered_runners == {}


@pytest.mark.parametrize(
    ("importing", "imported", "names", "expected"),
    [
        ("src.agent", "livekit.plugins", ("noise_cancellation",), True),
        ("shared.py.wide_events", "loguru", None, True),
        ("livekit.agents.cli", "livekit.agents.telemetry", None, True),
        ("livekit.plugins.deepgram", "aiohttp", None, True),
        ("openai.types", "openai.types.chat", None, True),
        ("av.audio", "av.codec", None, True),
        ("opentelemetry.sdk", "opentelemetry.proto", None, True),
        ("src", "src.agent", None, False),
        ("some_other_lib", "os", None, False),
        (None, "builtins", None, False),
    ],
)
def test_load_on_use_waits_rule(
    importing: str | None, imported: str, names: tuple[str, ...] | None, expected: bool
) -> None:
    assert load_on_use.waits(importing, imported, names) is expected


def test_switch_on_installs_the_lazy_import_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    interpreter = MagicMock()
    monkeypatch.setattr(load_on_use, "interpreter", interpreter)

    load_on_use.switch_on()

    assert interpreter.mock_calls == [
        call.set_lazy_imports_filter(load_on_use.waits),
        call.set_lazy_imports("all"),
    ]


def test_main_enables_lazy_imports_before_starting_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    monkeypatch.setattr(sys, "argv", ["src", "start"])
    monkeypatch.setattr(__main__, "switch_on", lambda: events.append("switch_on"))
    monkeypatch.setattr(agent, "start_worker", lambda: events.append("start_worker"))

    __main__.main()

    assert events == ["switch_on", "start_worker"]


def test_worker_boot_defers_heavy_modules_and_stays_under_budget() -> None:
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(VOICE_DIR), str(REPO_ROOT / "libs")]),
        "MUTANT_UNDER_TEST": "",
    }
    finished = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", PROBE],
        cwd=VOICE_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert finished.returncode == 0, finished.stderr[-3000:]
    report = json.loads(finished.stdout.splitlines()[-1])
    assert report["loaded_forbidden"] == []
    assert report["has_voice_metric"] is True
    assert report["broken"] == []
    assert report["bvc_resolved"] is True
    assert report["boot_modules"] <= BOOT_MODULES_BUDGET
    if report["rss_mb"] is not None:
        assert report["rss_mb"] <= BOOT_RSS_BUDGET_MB
