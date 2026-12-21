"""Checklist items added by parallel tool calls: every item reported added is stored.

Rule: after two add_checklist_item calls both succeed, the todo has both items. Fails: see repro_test.py.

Code (apps/api/app/agents/tools/todo_tool.py:1019 add_checklist_item), one atomic step per call:
  read   :1031 get_todo_service reads the todo's whole checklist
  write  :1035-1038 update_todo_service writes read-list + [new]; the repository replaces the checklist rows
LangGraph's ToolNode runs one assistant turn's tool calls concurrently (asyncio.gather).
"""

from typing import Literal

Call = Literal["a", "b"]

stored = 0
seen: dict[str, int] = {"a": 0, "b": 0}
phase: dict[str, str] = {"a": "read", "b": "read"}


def read(call: Call) -> None:
    if phase[call] != "read":
        return
    seen[call] = stored
    phase[call] = "write"


def write(call: Call) -> None:
    global stored
    if phase[call] != "write":
        return
    stored = seen[call] + 1
    phase[call] = "done"


def every_added_item_is_stored() -> bool:
    return not (phase["a"] == "done" and phase["b"] == "done") or stored == 2
