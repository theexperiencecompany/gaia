"""The memory and tracked-todo folders in a temporary chat with memories off: closed to every file tool and hidden from bash."""

import shlex
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
import pytest
from tests.helpers import acquire_yielding, fake_sandbox

from app.agents.tools.coding import bash_tool
from app.agents.tools.coding.bash_tool import bash
from app.agents.tools.coding.edit_tool import edit
from app.agents.tools.coding.grep_tool import grep
from app.agents.tools.coding.query_json_tool import query_json
from app.agents.tools.coding.read_tool import read
from app.agents.tools.coding.write_tool import write
from app.agents.workspace.paths import runs_log_dir, session_dir
from app.constants.chat import TemporaryChat
from app.services.remembered_files import REMEMBERED_FILES_REFUSAL
from app.services.sandbox import script_run
from app.services.sandbox.hidden_memories import hide_memories
from app.services.sandbox.local_sandbox import MemorylessDockerSandbox

REFUSED = f"Error: {REMEMBERED_FILES_REFUSAL}"
CLOSED = ["/workspace/memory/user.md", "/workspace/gaia-tasks/trip-1a2b/canvas.md"]


def _config(temporary: TemporaryChat | None) -> RunnableConfig:
    return {"configurable": {"user_id": "u1", "conversation_id": "c1", "temporary": temporary}}


@pytest.mark.parametrize("path", CLOSED)
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        (read, {}),
        (grep, {"pattern": "a"}),
        (query_json, {}),
        (write, {"content": "a"}),
        (edit, {"old_string": "a", "new_string": "b"}),
    ],
    ids=lambda value: value.name if isinstance(value, BaseTool) else "",
)
async def test_no_file_tool_opens_them_and_with_memories_on_the_path_is_not_refused(
    tool: BaseTool, args: dict[str, str], path: str
) -> None:
    call = {"path": path, **args}
    assert await tool.ainvoke(call, config=_config(TemporaryChat.WITHOUT_MEMORY)) == REFUSED
    with (
        patch("app.services.gaia_task_files.resolve", AsyncMock(return_value=None)),
        patch(
            "app.agents.tools.coding.read_tool.acquire_sandbox", acquire_yielding(fake_sandbox())
        ),
        patch(
            "app.agents.tools.coding.write_tool.acquire_sandbox", acquire_yielding(fake_sandbox())
        ),
        patch(
            "app.agents.tools.coding.edit_tool.acquire_sandbox", acquire_yielding(fake_sandbox())
        ),
    ):
        assert await tool.ainvoke(call, config=_config(TemporaryChat.WITH_MEMORY)) != REFUSED


async def _bash(sbx: object, temporary: TemporaryChat | None, **args: object):
    acquire = acquire_yielding(sbx)
    with (
        patch.object(bash_tool, "acquire_sandbox", acquire),
        patch.object(script_run, "sandbox_execute_enabled", return_value=False),
    ):
        text = await bash.ainvoke({"command": "ls memory", **args}, config=_config(temporary))
    return text, acquire


@pytest.mark.parametrize(
    ("temporary", "hidden", "logs"),
    [
        (None, False, runs_log_dir()),
        (TemporaryChat.WITH_MEMORY, False, f"{session_dir('c1')}/.gaia/runs"),
        (TemporaryChat.WITHOUT_MEMORY, True, f"{session_dir('c1')}/.gaia/runs"),
    ],
)
async def test_a_command_is_blind_to_them_and_its_log_stays_in_a_temporary_chats_own_folder(
    temporary: TemporaryChat | None, hidden: bool, logs: str
) -> None:
    sbx = fake_sandbox()
    _, acquire = await _bash(sbx, temporary)

    acquire.assert_called_once_with("u1", hide_memories=hidden)
    ran = sbx.commands.run.await_args_list[0]
    assert ran.args == ((hide_memories("ls memory") if hidden else "ls memory"),)
    assert ran.kwargs["user"] == ("root" if hidden else None)
    (log_path, _body) = sbx.files.write.await_args.args
    assert log_path.rpartition("/")[0] == logs


async def test_a_background_command_is_blind_too_and_logs_into_the_chats_own_folder() -> None:
    sbx = fake_sandbox()
    text, _ = await _bash(sbx, TemporaryChat.WITHOUT_MEMORY, background=True)

    (ran,) = sbx.commands.run.await_args_list
    script = shlex.split(shlex.split(ran.args[0])[-1])[-1]
    logs = f"{session_dir('c1')}/.gaia/runs"
    assert ran.kwargs["user"] == "root"
    assert ran.args == (hide_memories(script),)
    assert script.startswith(f"mkdir -p '{logs}' && {{ nohup bash -c 'ls memory' > '{logs}/")
    assert f"log_path={logs}/" in text


@pytest.mark.parametrize("background", [True, False])
async def test_on_self_host_the_command_runs_as_written_in_the_container_without_them(
    background: bool,
) -> None:
    sbx = MemorylessDockerSandbox("u1")
    run = AsyncMock(return_value=fake_sandbox().commands.run.return_value)
    with (
        patch.object(MemorylessDockerSandbox, "commands_run", run),
        patch.object(MemorylessDockerSandbox, "files", AsyncMock()),
    ):
        await _bash(sbx, TemporaryChat.WITHOUT_MEMORY, background=background)
    (script, request) = run.await_args_list[0].args
    assert request.user is None
    assert "unshare" not in script and "ls memory" in script


@pytest.mark.parametrize("cwd", ["/workspace/memory", "/workspace/gaia-tasks/trip-1a2b"])
async def test_a_command_cannot_start_inside_them(cwd: str) -> None:
    sbx = fake_sandbox()
    text, _ = await _bash(sbx, TemporaryChat.WITHOUT_MEMORY, cwd=cwd)
    assert text == REFUSED
    sbx.commands.run.assert_not_awaited()
    sbx.files.make_dir.assert_not_awaited()
