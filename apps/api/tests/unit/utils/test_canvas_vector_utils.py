"""Unit tests for app.utils.canvas_vector_utils: the failure contracts around the Postgres store.

The SQL itself (revision guard, completed flag, scoping) is proved on a real database in
tests/integration/real/test_user_vectors_real.py.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import time_machine

from app.constants.memory import HOSTED_EMBEDDING_MODEL
from app.utils import canvas_vector_utils
from app.utils.canvas_vector_utils import (
    CanvasRow,
    delete_canvas_embedding,
    search_canvas_context,
    set_canvas_completed,
    update_canvas_embedding,
)
from tests._harness.pg_session import compiled, executed, new_session, patched_session, rows

MODULE = "app.utils.canvas_vector_utils"
MODEL = HOSTED_EMBEDDING_MODEL.name
_SESSION = f"{MODULE}.get_db_session"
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


@pytest.fixture(autouse=True)
def _hosted_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(canvas_vector_utils, "active_model", lambda: HOSTED_EMBEDDING_MODEL)


@pytest.mark.unit
class TestUpsertCanvasEmbeddings:
    async def test_nothing_to_store_opens_no_session(self) -> None:
        session = new_session()
        with patched_session(_SESSION, session) as factory:
            await canvas_vector_utils.upsert_canvas_embeddings([], [])

        factory.assert_not_called()

    async def test_a_row_is_stored_with_its_snippet_and_only_replaces_an_older_revision(
        self,
    ) -> None:
        done_at = datetime(2026, 12, 1, tzinfo=UTC)
        row = CanvasRow(
            todo_id="todo-1",
            user_id="user-1",
            title="Plan",
            text="x" * (canvas_vector_utils.SNIPPET_CHARS + 5),
            revision="2026-12-01T00:00:00+00:00",
            completed=True,
            completed_at=done_at,
        )
        session = new_session(MagicMock())

        with patched_session(_SESSION, session):
            await canvas_vector_utils.upsert_canvas_embeddings([row], [(0.5, 0.25)])

        (statement,) = executed(session)
        sql, params = compiled(statement)
        assert sql == (
            "INSERT INTO canvas_embeddings (todo_id, model, user_id, title, completed, "
            "completed_at, revision, snippet, embedding, updated_at) VALUES "
            "(%(todo_id_m0)s, %(model_m0)s, %(user_id_m0)s, %(title_m0)s, "
            "%(completed_m0)s, %(completed_at_m0)s, %(revision_m0)s, %(snippet_m0)s, "
            "%(embedding_m0)s, now()) "
            "ON CONFLICT (todo_id, model) DO UPDATE SET title = excluded.title, "
            "revision = excluded.revision, snippet = excluded.snippet, "
            "embedding = excluded.embedding, updated_at = now() "
            "WHERE canvas_embeddings.revision IS NULL OR excluded.revision IS NULL "
            "OR canvas_embeddings.revision < excluded.revision"
        )
        assert params == {
            "todo_id_m0": "todo-1",
            "model_m0": MODEL,
            "user_id_m0": "user-1",
            "title_m0": "Plan",
            "revision_m0": "2026-12-01T00:00:00+00:00",
            "completed_m0": True,
            "completed_at_m0": done_at,
            "snippet_m0": "x" * canvas_vector_utils.SNIPPET_CHARS,
            "embedding_m0": [0.5, 0.25],
        }
        session.commit.assert_awaited_once()

    async def test_a_vector_short_refuses_before_any_write(self) -> None:
        session = new_session()

        with patched_session(_SESSION, session), pytest.raises(ValueError, match="zip"):
            await canvas_vector_utils.upsert_canvas_embeddings([ROW, ROW], [[0.1]])

        session.commit.assert_not_awaited()


@pytest.mark.unit
class TestCanvasRowWrites:
    async def test_a_deleted_todos_canvas_rows_go_under_every_model(self) -> None:
        session = new_session(MagicMock())

        with patched_session(_SESSION, session):
            assert await delete_canvas_embedding("todo-1") is True

        sql, params = compiled(executed(session)[0])
        assert (
            sql == "DELETE FROM canvas_embeddings WHERE canvas_embeddings.todo_id = %(todo_id_1)s"
        )
        assert params == {"todo_id_1": "todo-1"}
        session.commit.assert_awaited_once()

    @time_machine.travel(datetime(2026, 12, 4, 9, 30, tzinfo=UTC), tick=False)
    async def test_completing_stamps_the_completion_time(self) -> None:
        session = new_session(MagicMock())

        with patched_session(_SESSION, session):
            await set_canvas_completed("todo-1", completed=True)

        sql, params = compiled(executed(session)[0])
        assert sql == (
            "UPDATE canvas_embeddings SET completed=%(completed)s, "
            "completed_at=%(completed_at)s, updated_at=now() "
            "WHERE canvas_embeddings.todo_id = %(todo_id_1)s"
        )
        assert params == {
            "completed": True,
            "completed_at": datetime(2026, 12, 4, 9, 30, tzinfo=UTC),
            "todo_id_1": "todo-1",
        }
        session.commit.assert_awaited_once()

    async def test_reopening_keeps_the_last_completion_time(self) -> None:
        session = new_session(MagicMock())

        with patched_session(_SESSION, session):
            await set_canvas_completed("todo-1", completed=False)

        sql, params = compiled(executed(session)[0])
        assert sql == (
            "UPDATE canvas_embeddings SET completed=%(completed)s, updated_at=now() "
            "WHERE canvas_embeddings.todo_id = %(todo_id_1)s"
        )
        assert params == {"completed": False, "todo_id_1": "todo-1"}


@pytest.mark.unit
class TestSearchCanvasContext:
    SEARCH = (
        "SELECT canvas_embeddings.todo_id, canvas_embeddings.title, canvas_embeddings.snippet, "
        "canvas_embeddings.completed, "
        "%(param_1)s - (canvas_embeddings.embedding <=> %(embedding_1)s) AS similarity "
        "FROM canvas_embeddings WHERE canvas_embeddings.user_id = %(user_id_1)s "
        "AND canvas_embeddings.model = %(model_1)s"
    )

    @pytest.fixture(autouse=True)
    def _embed(self, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
        embed = AsyncMock(return_value=[0.5])
        monkeypatch.setattr(canvas_vector_utils, "embed_query", embed)
        return embed

    async def test_the_query_is_embedded_and_ranked_among_the_users_rows_under_the_model(
        self, _embed: AsyncMock
    ) -> None:
        session = new_session(rows())

        with patched_session(_SESSION, session):
            await search_canvas_context("roadmap", "user-1", top_k=4)

        _embed.assert_awaited_once_with("roadmap")
        sql, params = compiled(executed(session)[0])
        assert sql == self.SEARCH + " ORDER BY similarity DESC LIMIT %(param_2)s"
        assert params == {
            "param_1": 1,
            "embedding_1": [0.5],
            "user_id_1": "user-1",
            "model_1": MODEL,
            "param_2": 4,
        }

    async def test_the_default_limit_is_ten_and_completed_canvases_are_included(self) -> None:
        session = new_session(rows())

        with patched_session(_SESSION, session):
            await search_canvas_context("roadmap", "user-1")

        sql, params = compiled(executed(session)[0])
        assert "completed IS false" not in sql
        assert params["param_2"] == 10

    async def test_an_active_only_search_filters_out_completed_canvases(self) -> None:
        session = new_session(rows())

        with patched_session(_SESSION, session):
            await search_canvas_context("roadmap", "user-1", top_k=4, include_completed=False)

        sql, _ = compiled(executed(session)[0])
        assert sql == (
            self.SEARCH
            + " AND canvas_embeddings.completed IS false ORDER BY similarity DESC LIMIT %(param_2)s"
        )

    async def test_rows_become_matches_with_a_score_rounded_to_three_places(self) -> None:
        session = new_session(
            rows(
                ("todo-1", "Plan", "body", True, 0.123456), ("todo-2", "Notes", "more", False, 0.5)
            )
        )

        with patched_session(_SESSION, session):
            matches = await search_canvas_context("roadmap", "user-1")

        assert matches == [
            {
                "todo_id": "todo-1",
                "title": "Plan",
                "score": 0.123,
                "snippet": "body",
                "completed": True,
            },
            {
                "todo_id": "todo-2",
                "title": "Notes",
                "score": 0.5,
                "snippet": "more",
                "completed": False,
            },
        ]
