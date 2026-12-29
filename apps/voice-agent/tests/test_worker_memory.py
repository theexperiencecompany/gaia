"""Guards for what keeps the voice worker's idle memory under 100 MB.

- Calls run as threads of one worker (no warm child processes, no forkserver preload).
- No local turn-taking model runner is registered.
- Heavy call-only dependencies (noise_cancellation BVC weights, PyAV, OpenAI, OpenTelemetry)
  stay unloaded across worker boot and prewarm, and still resolve cleanly on first call.
"""

import asyncio
import gc
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tracemalloc
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock, call

from livekit import rtc
from livekit.agents import JobExecutorType, WorkerOptions
from livekit.agents.inference_runner import _InferenceRunner
import pytest
from src import __main__, agent, load_on_use
from src.conversation import VoiceConversation, parse_event

from shared.py.wide_events import log, log_context

VOICE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = VOICE_DIR.parents[1]

_BUDGET_SPEC = importlib.util.spec_from_file_location(
    "voice_memory_budgets", REPO_ROOT / "scripts/ci/lib/memory_budgets.py"
)
assert _BUDGET_SPEC is not None and _BUDGET_SPEC.loader is not None
_BUDGET_MOD = importlib.util.module_from_spec(_BUDGET_SPEC)
_BUDGET_SPEC.loader.exec_module(_BUDGET_MOD)
_MEMORY_BUDGETS = cast(dict[str, int | float], _BUDGET_MOD.MEMORY_BUDGETS)

#: Modules that cost 10-440 MB each and must never load while the worker sits idle.
FORBIDDEN_AT_BOOT = (
    "livekit.local_inference",
    "livekit.plugins.noise_cancellation",
    "av",
    "openai",
    "opentelemetry",
)

#: Ratcheted ceiling on modules loaded after boot + prewarm (owned by scripts/ci/lib/memory_budgets.py).
BOOT_MODULES_BUDGET = int(_MEMORY_BUDGETS["voice:boot_modules"])

#: Ratcheted ceiling on Linux VmRSS (MB) after boot + prewarm (owned by scripts/ci/lib/memory_budgets.py).
BOOT_RSS_BUDGET_MB = float(_MEMORY_BUDGETS["voice:boot_rss_mb"])

#: Ratcheted steady-state GC live object growth ceiling across voice conversation lifecycles.
STEADY_STATE_OBJECT_GROWTH_PCT = float(_MEMORY_BUDGETS["voice:steady_state_object_growth_pct"])

PROBE = """
import json, os, sys
from types import SimpleNamespace

from src.load_on_use import switch_on
switch_on()

os.environ["ENV"] = "development"
from src import agent

proc = SimpleNamespace(userdata={})
agent.prewarm(proc)

from prometheus_client import REGISTRY
has_voice_metric = any(
    name.startswith("gaia_voice_session") for name in REGISTRY._names_to_collectors
)
forbidden = (
    "livekit.local_inference",
    "livekit.plugins.noise_cancellation",
    "av",
    "openai",
    "opentelemetry",
)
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


THREAD_INIT_PROBE = """
import asyncio, json, os, sys
from src.load_on_use import switch_on
switch_on()

os.environ["ENV"] = "development"
from src import agent
from livekit.agents.ipc.job_thread_executor import ThreadJobExecutor

async def _noop(_):
    return None

async def _run():
    ex = ThreadJobExecutor(
        initialize_process_fnc=agent.prewarm,
        job_entrypoint_fnc=_noop,
        session_end_fnc=None,
        simulation_end_fnc=None,
        inference_executor=None,
        initialize_timeout=10,
        close_timeout=1,
        session_end_timeout=1,
        ping_interval=2.5,
        high_ping_threshold=0.5,
        http_proxy=None,
        loop=asyncio.get_running_loop(),
    )
    await ex.start()
    await ex.initialize()
    forbidden = ("livekit.local_inference", "livekit.plugins.noise_cancellation")
    loaded_forbidden = [name for name in forbidden if name in sys.modules]
    rss_mb = None
    if os.path.isfile("/proc/self/status"):
        with open("/proc/self/status") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    rss_mb = round(int(line.split()[1]) / 1024, 1)
                    break
    await ex.aclose()
    print(json.dumps({
        "preload_env": os.environ.get("LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE"),
        "loaded_forbidden": loaded_forbidden,
        "rss_mb": rss_mb,
    }))

agent.inject_infisical_secrets = lambda: None
agent._run_worker_cli = lambda: asyncio.run(_run())
agent.start_worker()
"""


def test_start_worker_sets_preload_default_after_infisical_and_preserves_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE", raising=False)
    seen: list[str | None] = []
    monkeypatch.setattr(agent, "inject_infisical_secrets", lambda: None)
    monkeypatch.setattr(
        agent,
        "_run_worker_cli",
        lambda: seen.append(os.environ.get("LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE")),
    )

    agent.start_worker()
    assert seen == ["0"]

    monkeypatch.delenv("LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE", raising=False)
    monkeypatch.setattr(
        agent,
        "inject_infisical_secrets",
        lambda: os.environ.__setitem__("LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE", "1"),
    )
    agent.start_worker()
    assert seen == ["0", "1"]


def test_thread_executor_init_never_preloads_local_inference_models() -> None:
    """Regression: livekit-agents >=1.8 preloads a ~440 MB local EOT model in thread mode unless disabled."""
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(VOICE_DIR), str(REPO_ROOT / "libs")]),
        "MUTANT_UNDER_TEST": "",
    }
    env.pop("LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE", None)
    finished = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", THREAD_INIT_PROBE],
        cwd=VOICE_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert finished.returncode == 0, finished.stderr[-3000:]
    report = json.loads(finished.stdout.splitlines()[-1])
    assert report["preload_env"] == "0"
    assert report["loaded_forbidden"] == []
    if report["rss_mb"] is not None:
        assert report["rss_mb"] <= BOOT_RSS_BUDGET_MB


def test_voice_conversation_lifecycle_stays_flat_in_steady_state() -> None:
    """Repeated voice sessions must release their state instead of climbing linearly per call."""
    fake_room = cast(rtc.Room, SimpleNamespace(name="gaia_507f1f77bcf86cd799439011_call"))
    sample_events = (
        json.dumps({"frame": {"kind": "conversation_updated", "description": "Daily check-in"}}),
        json.dumps(
            {
                "frame": {
                    "kind": "reply_delta",
                    "item_id": "item-1",
                    "delta": {"kind": "text", "text": "Hello from GAIA!"},
                }
            }
        ),
    )

    async def run_round(round_idx: int) -> None:
        for call_idx in range(12):
            async with log_context(
                "voice_session",
                room=f"room-{round_idx}-{call_idx}",
                user_id="507f1f77bcf86cd799439011",
            ):
                log.set(turn=call_idx)
                conversation = VoiceConversation("http://127.0.0.1:8000", fake_room, "u1")
                conversation.agent_token = f"tok-{round_idx}-{call_idx}"
                for raw in sample_events:
                    parse_event(raw)
                await conversation.aclose()

    async def scenario() -> tuple[int, int, list[str]]:
        # Warmup rounds let one-time TypeAdapter / logging / asyncio structures settle.
        for warmup in range(2):
            await run_round(warmup)
        gc.collect()
        tracemalloc.start()
        try:
            await run_round(2)
            gc.collect()
            baseline_objs = len(gc.get_objects())
            snap_first = tracemalloc.take_snapshot()

            for measured in range(3, 7):
                await run_round(measured)
            gc.collect()
            final_objs = len(gc.get_objects())
            snap_last = tracemalloc.take_snapshot()
            top = [str(stat) for stat in snap_last.compare_to(snap_first, "lineno")[:10]]
            return baseline_objs, final_objs, top
        finally:
            tracemalloc.stop()

    baseline_objs, final_objs, top_sites = asyncio.run(scenario())
    growth_pct = ((final_objs - baseline_objs) / max(baseline_objs, 1)) * 100.0
    assert growth_pct <= STEADY_STATE_OBJECT_GROWTH_PCT, (
        f"voice steady-state GC objects grew {growth_pct:.2f}% "
        f"({baseline_objs} -> {final_objs}, budget {STEADY_STATE_OBJECT_GROWTH_PCT}%). "
        f"Top tracemalloc growth sites:\n" + "\n".join(top_sites)
    )
