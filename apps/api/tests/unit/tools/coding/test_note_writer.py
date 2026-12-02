"""note_writer: a coding tool names who writes a tracked todo's notes from its run config."""

from __future__ import annotations

from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.tools.coding._context import note_writer
from app.services.gaia_task_files import NoteWriter

USER_ID = "user-1"


@pytest.mark.parametrize(
    ("execution_mode", "background"),
    [("background", True), ("interactive", False), (None, False)],
)
def test_only_a_background_run_writes_as_a_background_writer(
    execution_mode: str | None, background: bool
) -> None:
    configurable = {"user_id": USER_ID}
    if execution_mode is not None:
        configurable["execution_mode"] = execution_mode
    config: RunnableConfig = {"configurable": configurable}

    assert note_writer(config, USER_ID) == NoteWriter(user_id=USER_ID, background=background)
