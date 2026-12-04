"""Unit tests for app.utils.canvas_vector_utils: the failure contracts around the Postgres store.

The SQL itself (revision guard, completed flag, scoping) is proved on a real database in
tests/integration/real/test_user_vectors_real.py.
"""

from unittest.mock import AsyncMock, patch

import pytest

from app.utils.canvas_vector_utils import (
    CanvasRow,
    delete_canvas_embedding,
    search_canvas_context,
    set_canvas_completed,
    update_canvas_embedding,
)

MODULE = "app.utils.canvas_vector_utils"
ROW = CanvasRow(todo_id="todo-1", user_id="user-1", title="Plan", text="canvas body")


@pytest.mark.unit
class TestUpdateCanvasEmbedding:
    async def test_embeds_the_text_and_upserts_the_row(self) -> None:
        with (
            patch(f"{MODULE}.embed_batch", AsyncMock(return_value=[[0.1, 0.2]])) as embed,
            patch(f"{MODULE}.upsert_canvas_embeddings", AsyncMock()) as upsert,
        ):
            assert await update_canvas_embedding(ROW) is True

        embed.assert_awaited_once_with(["canvas body"])
        upsert.assert_awaited_once_with([ROW], [[0.1, 0.2]])

    async def test_an_embed_failure_returns_false_and_writes_nothing(self) -> None:
        with (
            patch(f"{MODULE}.embed_batch", AsyncMock(side_effect=RuntimeError("embed down"))),
            patch(f"{MODULE}.upsert_canvas_embeddings", AsyncMock()) as upsert,
        ):
            assert await update_canvas_embedding(ROW) is False

        upsert.assert_not_awaited()


@pytest.mark.unit
class TestFailureContracts:
    async def test_a_failed_delete_returns_false(self) -> None:
        with patch(f"{MODULE}.get_db_session", side_effect=RuntimeError("pg down")):
            assert await delete_canvas_embedding("todo-1") is False

    async def test_a_failed_completion_stamp_does_not_raise(self) -> None:
        with patch(f"{MODULE}.get_db_session", side_effect=RuntimeError("pg down")):
            await set_canvas_completed("todo-1", completed=True)

    async def test_a_search_failure_raises_instead_of_returning_nothing(self) -> None:
        with (
            patch(f"{MODULE}.embed_query", AsyncMock(side_effect=RuntimeError("embed down"))),
            pytest.raises(RuntimeError, match="embed down"),
        ):
            await search_canvas_context("anything", "user-1")
