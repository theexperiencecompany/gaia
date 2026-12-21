"""Repro (scen-reminders-todos): parallel checklist-item tool calls overwrite each other.

The real add_checklist_item / update_checklist_item tools + real TodoService + real Postgres. LangGraph runs the tool calls of one
assistant turn concurrently, so 'add these four items' is four calls in flight at once. Only the stream-to-UI helper is stubbed.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.agents.tools.todo_tool import add_checklist_item, create_todo, update_checklist_item
from shared.py.ids import new_object_id


def _cfg(user_id: str) -> dict[str, Any]:
    return {"configurable": {"user_id": user_id, "user_timezone": "Asia/Kolkata"}}


async def _titles(engine: AsyncEngine, todo_id: str) -> list[str]:
    async with engine.connect() as c:
        rows = (
            await c.execute(
                text(
                    "SELECT title, completed FROM todo_subtasks WHERE todo_id=:t ORDER BY position"
                ),
                {"t": todo_id},
            )
        ).all()
    return [f"{r[0]}{' [x]' if r[1] else ''}" for r in rows]


async def test_four_parallel_add_checklist_item(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())
    with (
        patch(
            "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
            AsyncMock(return_value={}),
        ),
        patch("app.agents.tools.todo_tool._show", lambda *_a, **_k: None),
    ):
        created = await create_todo.ainvoke({"title": "Pack for the trip"}, config=_cfg(user_id))
        todo_id = created["todo"]["id"]
        items = ["Passport", "Charger", "Toothbrush", "Tickets"]
        results = await asyncio.gather(
            *(
                add_checklist_item.ainvoke({"todo_id": todo_id, "title": t}, config=_cfg(user_id))
                for t in items
            )
        )
    print("\ntool results:", ["ok" if r["error"] is None else r["error"] for r in results])
    stored = await _titles(pg_engine, todo_id)
    print("stored checklist:", stored)
    assert sorted(stored) == sorted(items), (
        f"{len(items)} calls reported success, {len(stored)} items saved"
    )


async def test_two_parallel_ticks(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    with (
        patch(
            "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
            AsyncMock(return_value={}),
        ),
        patch("app.agents.tools.todo_tool._show", lambda *_a, **_k: None),
    ):
        created = await create_todo.ainvoke({"title": "Pack"}, config=_cfg(user_id))
        todo_id = created["todo"]["id"]
        ids = []
        for t in ("Passport", "Charger"):
            r = await add_checklist_item.ainvoke(
                {"todo_id": todo_id, "title": t}, config=_cfg(user_id)
            )
            ids.append(next(s["id"] for s in r["todo"]["subtasks"] if s["title"] == t))
        await asyncio.gather(
            *(
                update_checklist_item.ainvoke(
                    {"todo_id": todo_id, "item_id": i, "completed": True}, config=_cfg(user_id)
                )
                for i in ids
            )
        )
    stored = await _titles(pg_engine, todo_id)
    print("\nafter ticking both in parallel:", stored)
    assert all("[x]" in s for s in stored), stored
