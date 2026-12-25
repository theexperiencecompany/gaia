"""Coding agents in the sandbox: what each one reports starts the task that launched it, and only that one.

The real seed runs through local bash; the sandbox itself, the plan and the flag are pretend.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HARMLESS, ME, World
from tests.e2e._harness.fake_sandbox import FakeAsyncSandbox
from tests.helpers import acquire_yielding, fake_sandbox, present
import time_machine

from app.agents.tools.coding import bash_tool
from app.agents.tools.coding.bash_tool import _LabRun, _setup_lab_run
from app.config.settings import settings
from app.constants.execute import LAB_EVENT_MAX_RAW_BYTES, SANDBOX_LAB_MAX_RUN_SECONDS
from app.constants.sandbox import SANDBOX_USER_HOME
from app.constants.tasks import TaskDocumentKind, TriggerSetter
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.decorators.entitlements import SubscriptionRequiredException
from app.services.agent_lab import agents_home, lab_runs, sandbox_setup
from app.services.agent_lab.lab_events import record_lab_event
from app.services.agent_lab.sandbox_events import SandboxEventKind, report_sandbox_event
from app.services.sandbox import execute_token, script_run
from app.services.tasks.writing import remove_trigger
from app.utils.errors import AppError

THEM = "6812f0b3c9a14e2b7d5a9b02"
EVENTS_URL = "https://gaia.test/api/v1/lab/events"
STOP: dict[str, object] = {"hook_event_name": "Stop", "session_id": "6f1c"}


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    await make_user(THEM)
    here = World(pg_engine, datetime.now(UTC))
    await here.move_to(here.zone)
    return here


@pytest.fixture(autouse=True)
def lab(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, AsyncMock]]:
    """Open the lab to a paying user with the flag on."""
    monkeypatch.setattr(settings, "SANDBOX_LAB_EVENTS_CALLBACK_URL", EVENTS_URL)
    monkeypatch.setattr(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", "test-secret-" + "x" * 32)
    paid, flag = AsyncMock(return_value=True), AsyncMock(return_value=True)
    with (
        patch.object(lab_runs, "is_paid", paid),
        patch.object(lab_runs, "is_agent_lab_enabled", flag),
    ):
        yield {"paid": paid, "flag": flag}


async def _launch(task_id: str, sandbox: FakeAsyncSandbox | None = None) -> _LabRun:
    fake = sandbox or FakeAsyncSandbox()
    run = await _setup_lab_run(user_id=ME, task_id=task_id, sbx=fake.as_sandbox())
    assert isinstance(run, _LabRun), run
    return run


async def _refused(task_id: str) -> str:
    """Try to launch; return why not, having checked nothing ran in the sandbox."""
    fake = FakeAsyncSandbox()
    with patch.object(fake.commands, "run", AsyncMock()) as ran:
        answer = await _setup_lab_run(user_id=ME, task_id=task_id, sbx=fake.as_sandbox())
    ran.assert_not_awaited()
    assert isinstance(answer, str)
    return answer


async def _heard(world: World, task_id: str) -> list[dict[str, object]]:
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text("SELECT payload FROM task_events WHERE task_id = :id ORDER BY received_at, id"),
            {"id": task_id},
        )
        return [row[0] for row in rows]


async def test_what_an_agent_reports_starts_its_task_at_once_with_the_whole_report(
    world: World,
) -> None:
    task = await world.make()
    run = await _launch(task)
    receipt = await record_lab_event(run.run_id, user_id=ME, body=STOP)
    assert (receipt.task_id, receipt.kind) == (task, "Stop")
    world.now = datetime.now(UTC)
    await world.tick()
    live = await world.live(task)
    [event] = await task_event_repository.of_run(live.id)
    assert event.payload == {"kind": "Stop", "event": STOP}


async def test_two_agents_at_once_each_start_only_their_own_task(world: World) -> None:
    first, second = await world.make(), await world.make()
    sandbox = FakeAsyncSandbox()
    a, b = await _launch(first, sandbox), await _launch(second, sandbox)
    question: dict[str, object] = {"hook_event_name": "Notification", "message": "same question"}
    for run in (a, b, a):
        await record_lab_event(run.run_id, user_id=ME, body=question)
    assert (len(await _heard(world, first)), len(await _heard(world, second))) == (2, 1)


async def test_one_task_with_two_agents_hears_both(world: World) -> None:
    task = await world.make()
    a, b = await _launch(task), await _launch(task)
    await record_lab_event(a.run_id, user_id=ME, body={"kind": "a"})
    await record_lab_event(b.run_id, user_id=ME, body={"kind": "b"})
    assert [heard["kind"] for heard in await _heard(world, task)] == ["a", "b"]


async def test_a_report_during_the_tasks_own_run_waits_for_the_next_one(world: World) -> None:
    """The agent finishes while the run that launched it is still writing its notes."""
    task = await world.make()
    run = await _launch(task)
    await record_lab_event(run.run_id, user_id=ME, body={"kind": "asking"})
    world.now = datetime.now(UTC)
    await world.tick()
    await record_lab_event(run.run_id, user_id=ME, body={"kind": "finished"})
    await world.play(task)
    world.now = datetime.now(UTC)
    await world.tick()
    live = await world.live(task)
    events = await task_event_repository.of_run(live.id)
    assert [present(event.payload)["kind"] for event in events] == ["finished"]


async def test_a_report_is_read_again_when_the_run_that_read_it_breaks(world: World) -> None:
    task = await world.make()
    run = await _launch(task)
    await record_lab_event(run.run_id, user_id=ME, body=STOP)
    world.now = datetime.now(UTC)
    await world.tick()
    await world.play(task, HARMLESS)
    world.now += DAY
    await world.tick()
    [event] = await task_event_repository.of_run((await world.live(task)).id)
    assert present(event.payload)["kind"] == "Stop"


async def test_a_report_after_the_task_ended_is_turned_away(world: World) -> None:
    task = await world.make()
    run = await _launch(task)
    await world.change(task, is_done=True)
    with pytest.raises(AppError) as turned_away:
        await record_lab_event(run.run_id, user_id=ME, body=STOP)
    refused = turned_away.value
    assert (refused.status_code, refused.message, refused.fix) == (
        404,
        "no open task is listening to this sandbox run",
        "launch the run with bash task_id so its task listens to it",
    )
    assert await _heard(world, task) == []


async def test_nobody_elses_token_reaches_your_agent(world: World) -> None:
    task = await world.make()
    run = await _launch(task)
    with pytest.raises(AppError) as turned_away:
        await record_lab_event(run.run_id, user_id=THEM, body=STOP)
    assert turned_away.value.status_code == 404
    assert await _heard(world, task) == []


async def test_a_plan_or_flag_that_lapsed_mid_run_turns_reports_away(
    world: World, lab: dict[str, AsyncMock]
) -> None:
    task = await world.make()
    run = await _launch(task)
    lab["flag"].return_value = False
    with pytest.raises(AppError) as off:
        await record_lab_event(run.run_id, user_id=ME, body=STOP)
    assert (off.value.status_code, off.value.code) == (403, "agent_lab_disabled")
    lab["paid"].return_value = False
    with pytest.raises(SubscriptionRequiredException):
        await record_lab_event(run.run_id, user_id=ME, body=STOP)
    assert await _heard(world, task) == []


async def test_a_huge_report_still_starts_the_task_cut_down(world: World) -> None:
    task = await world.make()
    run = await _launch(task)
    body: dict[str, object] = {"kind": "log", "raw": "x" * LAB_EVENT_MAX_RAW_BYTES}
    await record_lab_event(run.run_id, user_id=ME, body=body)
    whole = json.dumps(body)
    assert await _heard(world, task) == [
        {
            "kind": "log",
            "event": {
                "truncated_from_bytes": len(whole),
                "head": whole[:LAB_EVENT_MAX_RAW_BYTES],
            },
        }
    ]


async def test_a_launch_needs_a_live_task_of_gaias_own(world: World) -> None:
    done, paused = await world.make(), await world.make()
    await world.change(done, is_done=True)
    await world.change(paused, is_paused=True)
    mine = await world.make(assignee="user")
    assert "not found" in await _refused("no-such-task")
    assert "is the user's own" in await _refused(mine)
    assert "finished or paused" in await _refused(done)
    assert "finished or paused" in await _refused(paused)
    assert await lab_runs.run_triggers(ME) == []


async def test_a_launch_needs_the_plan_and_the_flag(
    world: World, lab: dict[str, AsyncMock]
) -> None:
    """Regression: launch checked only the flag, so every report of the run got a 402 nobody saw."""
    task = await world.make()
    lab["flag"].return_value = False
    assert await _refused(task) == (
        "Error: agent lab is disabled for this user (task_id needs the AGENT_LAB flag)"
    )
    lab["paid"].return_value = False
    assert await _refused(task) == (
        "Error: sandbox agent runs need a paid plan (task_id), ran nothing"
    )
    assert await lab_runs.run_triggers(ME) == []


async def test_a_sandbox_that_cannot_be_prepared_leaves_nothing_listening(world: World) -> None:
    task = await world.make()
    fake = FakeAsyncSandbox()
    with patch.object(fake.commands, "run", AsyncMock(side_effect=RuntimeError("no disk"))):
        answer = await _setup_lab_run(user_id=ME, task_id=task, sbx=fake.as_sandbox())
    assert answer == "Error: lab seed failed (no disk), ran nothing"
    assert await lab_runs.run_triggers(ME) == []


async def _bash(task_id: str, started: str) -> tuple[str, AsyncMock]:
    """Launch an agent in the background through the tool itself; started is what the shell prints."""
    ran = AsyncMock(
        side_effect=[
            SimpleNamespace(exit_code=0, stdout=printed, stderr="") for printed in ("", started)
        ]
    )
    with (
        patch.object(bash_tool, "acquire_sandbox", acquire_yielding(fake_sandbox(ran))),
        patch.object(script_run, "sandbox_execute_enabled", return_value=False),
    ):
        said = await bash_tool.bash.ainvoke(
            {"command": "claude -p 'fix it'", "background": True, "task_id": task_id},
            RunnableConfig(configurable={"user_id": ME}),
        )
    return str(said), ran


async def test_the_answer_to_a_launch_names_its_run_and_the_task_that_listens(
    world: World,
) -> None:
    task = await world.make()

    said, ran = await _bash(task, "4242")

    [hears] = await lab_runs.run_triggers(ME)
    run_id = present(ran.await_args).kwargs["envs"]["GAIA_LAB_RUN_ID"]
    assert said.startswith("Started in background. pid=4242")
    assert said.endswith(
        f"\nsandbox_run_id: {run_id} (GAIA_LAB_* and OPENCODE_CONFIG_DIR injected; a later resume "
        f"sources {sandbox_setup.lab_env_path(run_id)}). Task {task} now listens to this run: every "
        "event the agent reports (finished, needs input, error) starts the task with that event.\n"
        "Record the pid and log path on the task's canvas so later runs can find the log."
    )
    assert hears.task_id == task


async def test_a_task_does_not_listen_to_an_agent_that_never_started(world: World) -> None:
    task = await world.make()

    said, _ = await _bash(task, "")

    assert said == "Error: failed to start background command (stderr: )"
    assert await lab_runs.run_triggers(ME) == []


async def test_an_agent_that_never_started_is_forgotten(world: World) -> None:
    """Regression: a run that never existed counted as live and kept the sandbox billing."""
    task = await world.make()
    run = await _launch(task)
    assert (await lab_runs.lab_run_status(ME)).live
    await remove_trigger(ME, task, run.trigger_id, TriggerSetter.GAIA)
    assert not (await lab_runs.lab_run_status(ME)).live


async def test_a_run_past_its_longest_stops_counting_and_stops_being_heard(world: World) -> None:
    task = await world.make()
    run = await _launch(task)
    [hears] = await lab_runs.run_triggers(ME)
    assert hears.set_by == "gaia"
    assert hears.expires_at is not None
    assert abs(
        hears.expires_at - datetime.now(UTC) - timedelta(seconds=SANDBOX_LAB_MAX_RUN_SECONDS)
    ) < timedelta(minutes=1)
    async with world.db.begin() as connection:
        await connection.execute(
            text(
                "UPDATE task_triggers SET created_at = created_at - interval '2 days',"
                " expires_at = now() - interval '1 minute' WHERE id = :id"
            ),
            {"id": run.trigger_id},
        )
    assert not (await lab_runs.lab_run_status(ME)).live
    await record_lab_event(run.run_id, user_id=ME, body=STOP)
    assert await _heard(world, task) == []


async def test_a_lost_sandbox_is_noted_everywhere_and_starts_each_task_once(world: World) -> None:
    two_agents, one_agent, unrelated = [await world.make() for _ in range(3)]
    for task in (two_agents, two_agents, one_agent):
        await _launch(task)
    lost_at = datetime.now(UTC).replace(microsecond=5)
    with time_machine.travel(lost_at, tick=False):
        assert await report_sandbox_event(ME, SandboxEventKind.REPLACED, "it died") == 2
    [told] = await _heard(world, one_agent)
    assert told == {"kind": "sandbox_replaced", "event": {"detail": "it died"}}
    # At once, not after the quiet minute other events wait out.
    starts = (await task_trigger_repository.for_tasks(ME, [one_agent]))[one_agent]
    assert [trigger.next_fire_at for trigger in starts] == [lost_at]
    assert [len(await _heard(world, t)) for t in (two_agents, one_agent, unrelated)] == [1, 1, 0]
    notes = await task_repository.notes_of(
        [two_agents, one_agent, unrelated], TaskDocumentKind.ACTIVITY
    )
    assert set(notes) == {two_agents, one_agent}
    line = f"- {lost_at:%Y-%m-%dT%H:%M:%S+00:00} The sandbox: sandbox_replaced. it died"
    assert line in notes[two_agents]


async def test_a_renewed_sandbox_is_noted_and_starts_nothing(world: World) -> None:
    task = await world.make()
    await _launch(task)
    assert await report_sandbox_event(ME, SandboxEventKind.RENEWED, "12 min left") == 1
    assert await _heard(world, task) == []


async def test_the_sandbox_is_really_prepared_and_its_token_names_the_run(world: World) -> None:
    fake = FakeAsyncSandbox()
    run = await _launch(await world.make(), fake)

    def local(sandbox_path: str) -> Path:
        home = sandbox_path.replace(SANDBOX_USER_HOME, str(fake.root / "home"))
        return Path(home.replace("/workspace", str(fake.root)))

    token = run.env[sandbox_setup.LAB_TOKEN_VAR]
    claims = execute_token.verify_sandbox_token(token, execute_token.SandboxExecuteClaims)
    assert (claims.run_id, claims.user_id, claims.scoped_tool_names) == (run.run_id, ME, [])
    claude = local(run.env["GAIA_LAB_CLAUDE_SETTINGS"])
    commands = {
        handler["command"]
        for groups in json.loads(claude.read_text())["hooks"].values()
        for group in groups
        for handler in group["hooks"]
    }
    assert commands == {agents_home.HOOK_SCRIPT}
    assert os.access(local(agents_home.HOOK_SCRIPT), os.X_OK)
    plugin = local(run.env["OPENCODE_CONFIG_DIR"]) / "plugins" / "gaia_notify.js"
    assert agents_home.HOOK_SCRIPT in plugin.read_text()
    # The token lives only in the run's private env file, never in shared config.
    assert token not in claude.read_text() + plugin.read_text()
    env_file = sandbox_setup.lab_env_path(run.run_id)
    assert oct(local(env_file).stat().st_mode & 0o777) == "0o600"
    sourced = await fake.commands.run(f"set -a; . {env_file}; set +a; echo $GAIA_LAB_RUN_ID")
    assert sourced.stdout.split() == [run.run_id]
