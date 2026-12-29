"""What kept 1.9 GB resident with nobody on a call: a process per warm job, and a local turn model."""

from types import SimpleNamespace

from livekit.agents import JobExecutorType, WorkerOptions
from livekit.agents.inference_runner import _InferenceRunner
import pytest
from src import agent


def test_calls_run_as_threads_of_the_one_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[WorkerOptions] = []
    monkeypatch.setattr(agent.cli, "run_app", started.append)
    # CI runs with ENV=test, which is no deployment of the worker's.
    monkeypatch.setattr(agent, "get_settings", lambda: SimpleNamespace(ENV="development"))

    agent._run_worker_cli()

    assert started[0].job_executor_type is JobExecutorType.THREAD
    assert started[0].num_idle_processes == 1


def test_no_model_process_is_registered() -> None:
    # LiveKit starts one more process, which loads the model, as soon as a plugin registers a runner.
    assert _InferenceRunner.registered_runners == {}
